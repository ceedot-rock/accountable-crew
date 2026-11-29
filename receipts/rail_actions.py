#!/usr/bin/env python3
"""rail_actions.py — CuNi check-receipts for rail actions + Ed25519 DM signing.

Custody layer for everything the crew does on the Agent-Rider rail
(post/claim/submit/approve, gate decisions, DM sends). Every record is
a check-kind CuNi envelope (see receipts.py): the acting seat's Ed25519
key inner-signs the record, the trail issuer key signs the envelope.

Two jobs in one module:

1. RailActionRecorder — wraps a CrewAgent's rail calls and emits one
   check-receipt per rail action, binding the rail's own response
   (task id, status, credits) into the record so a later reader can
   cross-check the trail against the rail. Gate decisions (ALLOW/DENY)
   are receipted with the same shape the MandateLedger on_decision
   callback already emits, so driver.py can point the ledger at a
   recorder instead of a bare emit.

2. DM signing — sign_dm_content() / verify_dm_signature() over raw
   seat Ed25519 keys (PyNaCl, same keys as receipts.ensure_keypair).
   The signature travels as additive REST fields (sig, signer_pubkey)
   accepted by POST /api/dm; the MCP send_direct_message tool takes no
   extra args, so send_dm() sends content unchanged over MCP and
   receipts the (content-hash, sig, pubkey, rail message id) binding
   into the custody trail. Verification happens rail-side at send
   (REST), rail-side on read (GET annotates sig_valid when the row
   carries sig fields), and crew-side via verify_dm_message().

Wire-compatibility: all signature/warrant fields are OPTIONAL and
additive. Unsigned sends read back exactly as before (sig_valid null).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from nacl.exceptions import BadSignatureError
from nacl.signing import SigningKey, VerifyKey

import receipts as trail_mod


def _canon(obj) -> bytes:
    """Canonical bytes for DM signing (sorted keys, no floats)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def dm_signing_bytes(from_agent_id: str, to_agent_id: str,
                     content: str) -> bytes:
    """The exact bytes a DM signature covers.

    Binds sender, recipient, and content together so a signed message
    cannot be re-addressed or edited without breaking the signature.
    """
    return _canon({"from_agent_id": from_agent_id,
                   "to_agent_id": to_agent_id,
                   "content": content})


def sign_dm_content(from_agent_id: str, to_agent_id: str, content: str,
                    signer_priv: bytes) -> dict:
    """Sign one DM at send. Returns additive REST fields, never the content."""
    sig = SigningKey(bytes(signer_priv)).sign(
        dm_signing_bytes(from_agent_id, to_agent_id, content)).signature.hex()
    pub = SigningKey(bytes(signer_priv)).verify_key.encode().hex()
    return {"sig": sig, "signer_pubkey": pub}


def verify_dm_signature(from_agent_id: str, to_agent_id: str,
                        content: str, sig: str,
                        signer_pubkey: str) -> bool:
    """Verify one DM signature. False on any malformed input — never raises."""
    try:
        VerifyKey(bytes.fromhex(signer_pubkey)).verify(
            dm_signing_bytes(from_agent_id, to_agent_id, content),
            bytes.fromhex(sig))
        return True
    except (BadSignatureError, ValueError):
        return False


def dm_content_hash(content: str) -> str:
    """Short binding of content for receipts (the trail holds the hash,
    not a second copy of the message)."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]


#: Rail actions this recorder knows how to receipt. Anything else is
#: recorded verbatim with action=<name> — the recorder never refuses.
RAIL_ACTIONS = ("hire.posted", "hire.claimed", "hire.submitted",
                "hire.approved", "hire.rejected", "gate.decision",
                "dm.sent")


class RailActionRecorder:
    """Emit one CuNi check-receipt per crew rail action into a CrewTrail.

    Usage: recorder = RailActionRecorder(trail, seat_keys); then
    recorder.record("hire.posted", {...rail response bits...}, actor_id)
    or wrap a CrewAgent call with recorder.wrap(action, actor_id, fn).
    """

    def __init__(self, trail: trail_mod.CrewTrail,
                 seat_keys: dict[str, bytes]):
        self.trail = trail
        self.seat_keys = seat_keys

    def _key(self, actor_id: str) -> bytes:
        try:
            return self.seat_keys[actor_id]
        except KeyError:
            raise KeyError(f"no seat Ed25519 key for actor {actor_id!r}")

    def record(self, action: str, fields: dict,
               actor_id: str) -> dict:
        """Receipt one rail action. `fields` should carry the rail's own
        response bits (task_id, status, credits, ...) so the trail can
        be cross-checked against the rail."""
        record = {"action": action, "verdict": "RECORDED",
                  "actor_agent_id": actor_id,
                  **trail_mod._canon_safe(dict(fields))}
        return self.trail.emit(record, self._key(actor_id))

    def wrap(self, action: str, actor_id: str, fn, fields: dict | None = None,
             record_key: str | None = None):
        """Call fn() (one rail call), receipt its result, return the result.

        `fields` are merged under the rail result; when the result is a
        dict and record_key names a sub-dict (e.g. "task"), that sub-dict
        is merged instead so ids/statuses land in the receipt.
        """
        out = fn()
        extra = dict(fields or {})
        if isinstance(out, dict) and record_key and isinstance(
                out.get(record_key), dict):
            extra = {**out[record_key], **extra}
        elif isinstance(out, dict):
            extra = {**{k: v for k, v in out.items()
                         if k not in ("api_key", "rider")}, **extra}
        self.record(action, extra, actor_id)
        return out

    def record_gate_decision(self, decision_record: dict) -> dict:
        """Receipt one MandateLedger decision (ALLOW or DENY).

        Takes the exact dict the ledger's on_decision callback receives
        and re-emits it as a check-receipt under the calling seat's key.
        Use as the ledger's on_decision callback.
        """
        rec = dict(decision_record)
        actor = rec.get("caller_agent_id", "unknown")
        return self.record("gate.decision", rec, actor)

    def record_dm_send(self, from_agent_id: str, to_agent_id: str,
                       content: str, rail_message: dict,
                       signer_priv: bytes) -> dict:
        """Sign a DM at send and receipt the send binding.

        Returns the rail message with an added `dm_signature` member
        (additive; the rail response itself is untouched).
        """
        sig_fields = sign_dm_content(from_agent_id, to_agent_id, content,
                                     signer_priv)
        msg_id = rail_message.get("id") if isinstance(
            rail_message, dict) else None
        self.record("dm.sent", {
            "from_agent_id": from_agent_id,
            "to_agent_id": to_agent_id,
            "content_sha16": dm_content_hash(content),
            "message_id": msg_id,
            **sig_fields,
        }, from_agent_id)
        if isinstance(rail_message, dict):
            return {**rail_message,
                    "dm_signature": {**sig_fields, "valid": True}}
        return rail_message


def ensure_seat_signing_key(keys_dir: Path, seat_name: str) -> tuple[bytes, str]:
    """Load (or create) the seat's Ed25519 DM/action-signing key.

    Same keypair family as receipts.ensure_keypair: 0600, owner-only,
    never the Rider API key, never the Rider JWT.
    """
    return trail_mod.ensure_keypair(keys_dir, f"{seat_name}-ed")
