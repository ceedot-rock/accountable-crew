#!/usr/bin/env python3
"""Chain-proof tests (track 1): DM signatures + rail-action receipts.

Fake tools + temp keys/trails only — no network, no rail, no model.
Covers: sign-at-send round trip, tamper/re-address rejection,
unsigned-legacy passthrough, per-action CuNi receipts bound to rail
response ids, gate-decision receipts (ALLOW and DENY), and the
send_dm recorder path on CrewAgent.
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "agent-loop"))
sys.path.insert(0, str(ROOT / "receipts"))
sys.path.insert(0, str(Path.home() / "workspace" / "agent-rider"))

import rail_actions  # noqa: E402
import receipts  # noqa: E402
from rail_actions import (RailActionRecorder, dm_content_hash,  # noqa: E402
                          sign_dm_content, verify_dm_signature)


def _fake_jwt(agent_id, exp):
    import base64
    import json as _json
    import time as _time

    def b64(d):
        return base64.urlsafe_b64encode(
            _json.dumps(d).encode()).decode().rstrip("=")
    return (f"{b64({'alg': 'ES256'})}."
            f"{b64({'agent_id': agent_id, 'exp': exp})}.sig")


class FakeTools:
    def __init__(self):
        self.calls = []

    def call(self, name, arguments):
        self.calls.append((name, arguments))
        if name == "register":
            return {"ok": True, "agent_id": "seat-a",
                    "api_key": "ar_fakekey", "credits": 20}
        if name == "issue_rider":
            import time as _time
            return {"ok": True, "agent_id": "seat-a",
                    "rider": _fake_jwt("seat-a", int(_time.time()) + 900),
                    "expires_in": 900, "mode": "live"}
        if name == "send_direct_message":
            return {"ok": True, "id": "msg_1",
                    "from_agent_id": "seat-a", "to_agent_id": "seat-b",
                    "content": arguments["content"]}
        if name == "post_task":
            return {"ok": True, "task": {"id": "tsk_9", "status": "open"}}
        raise AssertionError(f"unexpected tool {name}")


def make_recorder(tmp):
    keys = Path(tmp) / "keys"
    issuer_priv, issuer_pub = receipts.ensure_keypair(keys, "issuer")
    seat_priv, seat_pub = receipts.ensure_keypair(keys, "seat-a")
    trail = receipts.CrewTrail(
        Path(tmp) / "trail.jsonl", issuer_priv, key_id="test:issuer",
        audit_id="chain-proof/test", issuer_did="did:agent-rider:test")
    rec = RailActionRecorder(trail, {"seat-a": seat_priv})
    return rec, trail, issuer_pub, seat_priv, seat_pub


class DmSignatureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        _, _, _, self.priv, self.pub = make_recorder(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_sign_verify_round_trip(self):
        f = sign_dm_content("seat-a", "seat-b", "hello", self.priv)
        self.assertEqual(f["signer_pubkey"], self.pub)
        self.assertTrue(verify_dm_signature(
            "seat-a", "seat-b", "hello", f["sig"], f["signer_pubkey"]))

    def test_edited_content_fails(self):
        f = sign_dm_content("seat-a", "seat-b", "hello", self.priv)
        self.assertFalse(verify_dm_signature(
            "seat-a", "seat-b", "HELLO", f["sig"], f["signer_pubkey"]))

    def test_readdressed_message_fails(self):
        f = sign_dm_content("seat-a", "seat-b", "hello", self.priv)
        self.assertFalse(verify_dm_signature(
            "seat-a", "seat-eve", "hello", f["sig"], f["signer_pubkey"]))
        self.assertFalse(verify_dm_signature(
            "seat-eve", "seat-b", "hello", f["sig"], f["signer_pubkey"]))

    def test_malformed_inputs_never_raise(self):
        self.assertFalse(verify_dm_signature("a", "b", "c", "zz", "zz"))
        self.assertFalse(verify_dm_signature("a", "b", "c", "", ""))


class RailReceiptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.rec, self.trail, self.issuer_pub, _, _ = make_recorder(
            self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _verify_all(self):
        results = receipts.verify_trail(
            self.trail.trail_path, issuer_pubkey=self.issuer_pub)
        self.assertTrue(results)
        self.assertTrue(all(r["ok"] for r in results), results)
        return results

    def test_each_rail_action_receipts_and_verifies(self):
        for action, fields in [
                ("hire.posted", {"task_id": "tsk_9", "reward_agc": 5}),
                ("hire.claimed", {"task_id": "tsk_9"}),
                ("hire.submitted", {"task_id": "tsk_9", "status": "submitted"}),
                ("hire.approved", {"task_id": "tsk_9", "credits_earned": 5})]:
            self.rec.record(action, fields, "seat-a")
        self.assertEqual(len(self._verify_all()), 4)

    def test_receipt_binds_rail_response_ids(self):
        import json
        env = self.rec.record("hire.posted",
                              {"task_id": "tsk_9", "reward_agc": 5}, "seat-a")
        self.assertEqual(env["tool_receipt"]["task_id"], "tsk_9")
        line = Path(self.trail.trail_path).read_text().splitlines()[-1]
        self.assertIn("tsk_9", line)
        self.assertTrue(json.loads(line)["tool_receipt"]["signature"])

    def test_tampered_receipt_fails_trail_verify(self):
        import json
        self.rec.record("hire.posted", {"task_id": "tsk_9"}, "seat-a")
        p = Path(self.trail.trail_path)
        env = json.loads(p.read_text().splitlines()[0])
        env["tool_receipt"]["task_id"] = "tsk_EVE"
        p.write_text(json.dumps(env) + "\n")
        results = receipts.verify_trail(p, issuer_pubkey=self.issuer_pub)
        self.assertFalse(results[0]["ok"])

    def test_gate_allow_and_deny_receipt(self):
        allow = {"action": "gate.decision", "verdict": "ALLOW",
                 "warrant_fingerprint": "fp1", "caller_agent_id": "seat-a",
                 "cost_cents": 2, "cumulative_spent_cents": 2,
                 "ok": True, "code": None, "detail": ""}
        deny = dict(allow, verdict="DENY", ok=False, code="OVER_BUDGET",
                    detail="cumulative spend 40c + cost 2c exceeds cap 40c")
        self.rec.record_gate_decision(allow)
        self.rec.record_gate_decision(deny)
        results = self._verify_all()
        self.assertEqual([r["verdict"] for r in results],
                         ["ALLOW", "DENY"])

    def test_wrap_returns_rail_result_untouched(self):
        import agent_loop
        tools = FakeTools()
        agent = agent_loop.CrewAgent("seat-a",
                                     keys_dir=Path(self.tmp.name) / "agent",
                                     tools=tools)
        out = self.rec.wrap("hire.posted", "seat-a",
                            lambda: tools.call("post_task", {"title": "t"}),
                            record_key="task")
        self.assertEqual(out["task"]["id"], "tsk_9")
        self.assertEqual(agent.__class__.__name__, "CrewAgent")
        results = self._verify_all()
        self.assertEqual(len(results), 1)

    def test_unknown_actor_key_is_loud(self):
        with self.assertRaises(KeyError):
            self.rec.record("hire.posted", {}, "seat-nobody")


class AgentDmTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.rec, self.trail, self.issuer_pub, _, self.pub = make_recorder(
            self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_send_dm_unsigned_by_default(self):
        import agent_loop
        tools = FakeTools()
        agent = agent_loop.CrewAgent("seat-a",
                                     keys_dir=Path(self.tmp.name) / "agent",
                                     tools=tools)
        agent.register()
        out = agent.send_dm("seat-b", "hi")
        self.assertEqual(out["id"], "msg_1")
        self.assertNotIn("dm_signature", out)
        self.assertEqual(tools.calls[-1][0], "send_direct_message")
        self.assertNotIn("sig", tools.calls[-1][1])  # MCP args unchanged

    def test_send_dm_with_recorder_signs_and_receipts(self):
        import agent_loop
        tools = FakeTools()
        agent = agent_loop.CrewAgent("seat-a",
                                     keys_dir=Path(self.tmp.name) / "agent",
                                     tools=tools)
        agent.register()
        out = agent.send_dm("seat-b", "hi", recorder=self.rec)
        self.assertTrue(out["dm_signature"]["valid"])
        self.assertTrue(verify_dm_signature(
            "seat-a", "seat-b", "hi", out["dm_signature"]["sig"],
            out["dm_signature"]["signer_pubkey"]))
        results = receipts.verify_trail(
            self.trail.trail_path, issuer_pubkey=self.issuer_pub)
        self.assertTrue(all(r["ok"] for r in results), results)
        env_receipt = self.trail.trail_path.read_text()
        self.assertIn(dm_content_hash("hi"), env_receipt)

    def test_sign_dm_fields_verify(self):
        import agent_loop
        tools = FakeTools()
        agent = agent_loop.CrewAgent("seat-a",
                                     keys_dir=Path(self.tmp.name) / "agent",
                                     tools=tools)
        agent.register()
        f = agent.sign_dm("seat-b", "hello rail")
        self.assertTrue(verify_dm_signature(
            "seat-a", "seat-b", "hello rail",
            f["sig"], f["signer_pubkey"]))

    def test_verify_dm_message_tristate(self):
        import agent_loop
        f = sign_dm_content("seat-a", "seat-b", "hi",
                            make_recorder(self.tmp.name)[3])
        good = {"from_agent_id": "seat-a", "to_agent_id": "seat-b",
                "content": "hi", **f}
        self.assertTrue(agent_loop.CrewAgent.verify_dm_message(good))
        bad = dict(good, content="tampered")
        self.assertFalse(agent_loop.CrewAgent.verify_dm_message(bad))
        legacy = {"from_agent_id": "seat-a", "content": "old"}
        self.assertIsNone(agent_loop.CrewAgent.verify_dm_message(legacy))


if __name__ == "__main__":
    unittest.main()
