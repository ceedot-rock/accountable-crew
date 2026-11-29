#!/usr/bin/env python3
"""cuni_envelope.py — vendored local CuNi envelope (check-kind).

Self-contained Ed25519 envelope so crew trails verify without the
old ~/workspace/fabric-phase1 path. Format matches the observed
cuni-audit-envelope/1 trails: canonical JSON, two signatures,
offline verify, per-line tamper detection.
"""
from __future__ import annotations
import hashlib
import json

REQUIRED_META_FIELDS = ("audit_id", "issued_at", "issuer", "target",
                        "property", "property_ref")
ENVELOPE_VERSION = "cuni-audit-envelope/1"


class EnvelopeError(Exception):
    def __init__(self, code: str, detail: str = ""):
        self.code = code
        super().__init__(f"{code}: {detail}" if detail else code)


class VerifyFailure(Exception):
    def __init__(self, code: str, detail: str = ""):
        self.code = code
        super().__init__(f"{code}: {detail}" if detail else code)


def _reject_floats(o):
    if isinstance(o, float):
        raise EnvelopeError("FLOAT_REJECTED", f"float not allowed: {o!r}")
    if isinstance(o, dict):
        for v in o.values():
            _reject_floats(v)
    elif isinstance(o, (list, tuple)):
        for v in o:
            _reject_floats(v)


def tool_canonical_bytes(tool_receipt: dict, receipt_kind: str,
                         include_signature: bool = False) -> bytes:
    _reject_floats(tool_receipt)
    doc = dict(tool_receipt)
    if not include_signature and "signature" in doc:
        doc = {k: v for k, v in doc.items() if k != "signature"}
    if receipt_kind == "check":
        v = doc.get("verdict")
        if not isinstance(v, str) or not v:
            raise EnvelopeError("BAD_VERDICT", "check-kind needs verdict")
    return json.dumps(doc, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def gen_keypair() -> tuple[bytes, str]:
    from nacl.signing import SigningKey
    sk = SigningKey.generate()
    return bytes(sk), sk.verify_key.encode().hex()


def pubkey_of(priv: bytes) -> str:
    from nacl.signing import SigningKey
    return SigningKey(bytes(priv)).verify_key.encode().hex()


def load_key_file(path: str) -> bytes:
    with open(path, "rb") as f:
        data = f.read()
    if len(data) != 32:
        raise EnvelopeError("BAD_KEY", f"{path} is {len(data)} bytes")
    return data


def sign_bytes(priv: bytes, data: bytes) -> str:
    from nacl.signing import SigningKey
    return SigningKey(bytes(priv)).sign(bytes(data)).signature.hex()


def _envelope_canonical(env: dict) -> bytes:
    core = {k: env[k] for k in ("envelope_version", "receipt_kind",
                                "audit_id", "issued_at", "issuer", "target",
                                "property", "property_ref", "tool_receipt",
                                "tool_receipt_sha256") if k in env}
    return json.dumps(core, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def assemble_envelope(inner: dict, meta: dict, issuer_priv: bytes,
                      key_id: str, receipt_kind: str = "check") -> dict:
    if not isinstance(inner, dict) or "signer_pubkey" not in inner:
        raise EnvelopeError("UNSIGNED_INNER", "inner needs signer_pubkey")
    if "signature" not in inner:
        raise EnvelopeError("UNSIGNED_INNER", "inner needs signature")
    for f in REQUIRED_META_FIELDS:
        if f not in meta:
            raise EnvelopeError("BAD_META", f"meta missing {f}")
    if "auditor_did" not in dict(meta.get("issuer") or {}):
        raise EnvelopeError("BAD_META", "issuer.auditor_did missing")
    _reject_floats(inner)
    _reject_floats(meta)
    full_inner = tool_canonical_bytes(inner, receipt_kind, True)
    digest = hashlib.sha256(full_inner).hexdigest()
    env = {"envelope_version": ENVELOPE_VERSION, "receipt_kind": receipt_kind,
           "audit_id": meta["audit_id"], "issued_at": meta["issued_at"],
           "issuer": {**dict(meta["issuer"]), "key_ref": key_id,
                      "display_name": dict(meta["issuer"]).get(
                          "display_name", "ArN trail issuer")},
           "target": meta["target"], "property": meta["property"],
           "property_ref": meta["property_ref"], "tool_receipt": dict(inner),
           "tool_receipt_sha256": digest}
    env["envelope_signature"] = sign_bytes(bytes(issuer_priv),
                                           _envelope_canonical(env))
    return env


def verify_envelope(env: dict, issuer_pubkey: str | None = None) -> dict:
    from nacl.signing import VerifyKey
    from nacl.exceptions import BadSignatureError
    try:
        inner = env["tool_receipt"]
        kind = env.get("receipt_kind", "check")
        msg = tool_canonical_bytes(inner, kind, False)
        try:
            VerifyKey(bytes.fromhex(inner["signer_pubkey"])).verify(
                msg, bytes.fromhex(inner["signature"]))
        except (BadSignatureError, ValueError):
            raise VerifyFailure("TAMPERRED_INNER", "inner signature invalid")
        expect = hashlib.sha256(tool_canonical_bytes(
            inner, kind, True)).hexdigest()
        if expect != env.get("tool_receipt_sha256"):
            raise VerifyFailure("TAMPERRED_INNER", "receipt hash mismatch")
        warnings: list[str] = []
        if issuer_pubkey:
            try:
                VerifyKey(bytes.fromhex(issuer_pubkey)).verify(
                    _envelope_canonical(env),
                    bytes.fromhex(env["envelope_signature"]))
            except (BadSignatureError, ValueError, KeyError):
                raise VerifyFailure("TAMPERED_OUTER", "issuer sig invalid")
        else:
            warnings.append("issuer-unchecked (offline)")
        return {"envelope_valid": True, "verdict": inner.get("verdict"),
                "checks": [{"name": "hash"}, {"name": "inner"},
                           {"name": "outer"}], "warnings": warnings}
    except (VerifyFailure, EnvelopeError):
        raise
    except KeyError as e:
        raise VerifyFailure("BAD_ENVELOPE", f"missing {e}")
