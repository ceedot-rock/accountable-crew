# Chain-proof plan (Track 1) — compound attestation over the hire rail + DMs

Status: IMPLEMENTED (this tree). Baseline respected: rail gate
`Agent-Rider/src/lib/rider.ts:checkGateForToken` still verifies ES256
JWT + revocation + clearance + scope with zero warrant logic of its
own; DM bodies were unsigned; custody receipts live only here in
`accountable-crew/` (`receipts/`, `Agent-Rider-Network/cuni_protocol.py`
reference, suites green).

## Goal

Every link a judge can tug — DM content, rail actions
(post/claim/submit/approve), gate decisions, spend authorizations —
carries its own signature, and the whole run is one verifiable chain:
seat key signs the act, issuer key signs the trail envelope.

## What was built (all additive, wire-compatible)

### 1. Ed25519 DM signatures — sign at send, verify on read

- Crew send side: `agent-loop/agent_loop.py` — `CrewAgent.sign_dm()`
  returns additive REST fields (`sig`, `signer_pubkey`) for
  POST /api/dm; `CrewAgent.send_dm(..., recorder=None)` sends content
  over MCP unchanged by default, and when given a
  `RailActionRecorder` signs with the seat Ed key and receipts the
  send binding (content hash + sig + pubkey + rail message id).
  Canonical bytes (`receipts/rail_actions.py:dm_signing_bytes`) bind
  sender + recipient + content, so a signed DM cannot be re-addressed
  or edited. `CrewAgent.verify_dm_message()` returns True / False /
  None (None = unsigned legacy row, not an error).
- Rail send side: `Agent-Rider/src/app/api/dm/route.ts` accepts
  optional `sig` + `signer_pubkey`, verifies at send
  (400 `dm_sig_invalid` on failure), echoes
  `dm_signature: {signer_pubkey, sig, valid:true} | null` in the 201.
  Unsigned sends behave exactly as before.
- Rail read side: `Agent-Rider/src/app/api/dm/[agentId]/route.ts`
  annotates every message with `sig` / `signer_pubkey` /
  `sig_valid: true | false | null` (null = pre-signature era).
  `listThread` uses `select("*")`, so future sig columns flow through
  with zero code change.
- Crypto core: `Agent-Rider/src/app/api/dm/dm-chain.ts`
  (`signDmContent` / `verifyDmSignature` / `annotateDmSignature`,
  re-exported from `src/lib/rider.ts`). Canonical JSON matches the
  crew Python byte-for-byte — proven by a hardcoded cross-language
  vector (Python-signed, TS-verified, plus TS-sign == Python-sign:
  Ed25519 is deterministic). Ed25519 via `node:crypto` with NULL hash
  (PureEdDSA — passing "sha256" signs different bytes and breaks
  interop; this bit once, fixed).
- Tests: `accountable-crew/tests/test_chain_proof.py` (14 tests:
  round-trip, tamper, re-address, malformed-never-raises, recorder
  binding, tristate verify) and
  `Agent-Rider/src/app/api/dm/dm-chain.selftest.mjs`
  (`SELFTEST_DISK_ONLY=1 node --import ./lib/ts-alias.hooks.mjs
  app/api/dm/dm-chain.selftest.mjs`; suggest adding
  `"selftest:dm-chain"` to `src/package.json` — not done here,
  package.json is outside track-1 areas).

### 2. CuNi check-receipts for rail actions (post/claim/submit/approve, gate decisions)

Custody stays where it belongs: `accountable-crew/receipts/`.
New `receipts/rail_actions.py::RailActionRecorder` wraps rail calls
(`record` / `wrap` / `record_gate_decision` / `record_dm_send`) and
emits one check-kind CuNi envelope per action, binding the rail's own
response bits (task id, status, credits) so the trail cross-checks
against the rail. `record_gate_decision` takes the exact
`MandateLedger.on_decision` dict, so `driver.py` can point the ledger
at a recorder and receipt ALLOW and DENY uniformly (driver itself
untouched — it is a live-run script needing network + funded keys).
Covered by `test_chain_proof.py` (per-action receipts verify,
tamper breaks verify, wrong-actor key is loud).

Out of track-1 scope (found during discovery, not changed): the MCP
hire-rail actions in `src/app/api/mcp/handler.ts` do not yet emit
rail-side receipts (`narrow.ts:issueActionReceipt` exists but no
hire-rail caller). That file is outside track-1 areas — flagged as a
sibling-track follow-up.

### 3. Rail-side warrant gate before spend actions

- New `gateSpendWarrant()` in `dm-chain.ts` (re-exported from
  `rider.ts`): parse → signed-warrant check → structural verify
  (narrowing, hop binding, expiry with M-11 leeway) → caller binding →
  single-spend cap check. Fail-closed throughout; no warrant + flag
  off → `{ok:true, skipped:true}` (zero behavior change).
  Cumulative tracking deliberately stays crew-side in
  `MandateLedger` (the rail route is stateless).
- Enforced in POST /api/dm when a send carries `warrant`
  (+ `cost_cents`, 400 `warrant_cost` when malformed, 403 on denial).
  Credit-spend paths already gate via `resolveSpendWarrant` in the MCP
  handler (verified by the existing `spend-warrant` selftest, still
  green) — the DM route extends the same narrow.ts contract to
  warrant-carrying sends.
- Deliberately NOT done: crew-side pre-gate on `post_task`/`claim_task`
  escrow — the mandate cap is denominated in x402 cents while rail
  escrow/claim costs are in AGC. Gating one unit against the other
  would be a unit bug, so crew warrant gating stays on the x402 cents
  path where it already lives (`driver.py`).

## Verification (this session, observed)

- `accountable-crew` pytest: 60 passed, 1 skipped (baseline before
  track 1: 46 passed, 1 skipped; +14 new in `test_chain_proof.py`).
- `dm-chain.selftest.mjs`: all assertions passed, exit 0 (includes
  the hardcoded Python cross-language vector).
- `spend-warrant.selftest.mjs`: all assertions passed, exit 0
  (no regression).
- `npx tsc --noEmit`: zero errors in all track-1 files
  (`app/api/dm/*`, `lib/rider.ts`). Remaining errors are pre-existing
  in untouched sibling areas (`app/api/mcp/handler.ts`,
  `app/api/files/share/route.ts`).

## Known gaps / follow-ups

1. DM signature persistence: `direct_messages` has no `sig` /
   `signer_pubkey` columns (table DDL not in repo), and `channels.ts`
   is outside track-1 areas, so signed sends are verified at send and
   echoed in the 201 + custody receipt, but rows read back unsigned
   (`sig_valid: null`) until columns exist. Proposed migration
   (for the schema owner, NOT applied — no spend, no migration runs):
   `alter table direct_messages add column sig text,
   add column signer_pubkey text;` then extend `sendDirectMessage` to
   persist them — the GET annotation already handles them.
2. MCP `send_direct_message` takes no extra args (handler.ts outside
   track-1 areas), so the crew cannot push sig fields over MCP today;
   the signature travels in the custody trail + REST. Extending the
   tool schema is a sibling-track call.
3. `src/package.json` script `selftest:dm-chain` proposed (file
   outside track-1 areas).
4. Rail-side receipts for hire-rail MCP actions (see above).
5. Shared-checkout note: `src/lib/rider.ts` carries pre-existing
   uncommitted TTL-preset work from another track — track-1 changes
   are one appended block only, TTL work untouched. Nothing committed
   (per hard rule 6).

## Closeout A (2026-11-28) — chain-proof follow-ups, status

Work done in `Agent-Rider/src/lib/channels.ts`,
`Agent-Rider/src/app/api/mcp/handler.ts`,
`Agent-Rider/src/package.json`,
`Agent-Rider/supabase/migrations/20261128_dm_signature_columns.sql`
(new file). Sibling TTL hunks in `handler.ts` / `rider.ts` untouched;
`rider.ts` not modified at all. Nothing committed.

1. DM sig persistence — DONE (code + migration file, NOT applied).
   `sendDirectMessage` takes an optional 4th arg `{sig, signer_pubkey}`
   and persists it through the insert path; half-present pairs throw
   `dm_sig` fail-closed. Pre-migration DBs keep working via a one-time
   legacy fallback (insert rejected on unknown column -> retry unsigned);
   remove the fallback once the migration is applied everywhere. New
   migration `supabase/migrations/20261128_dm_signature_columns.sql`
   (`ADD COLUMN IF NOT EXISTS sig/signer_pubkey`, idempotent, grants
   re-asserted) — apply by hand in Supabase SQL editor, never run from
   here. GET path already forward-compatible (`select("*")` +
   `annotateDmSignature`). STILL BLOCKED (outside closeout-A areas):
   REST `POST /api/dm/route.ts` still calls `sendDirectMessage` with 3
   args — one-line owner wiring needed to pass the verified
   `{sig, signer_pubkey}` through so REST-signed sends persist (MCP
   path is fully wired; verification + echo already live on REST).
2. MCP `send_direct_message` schema extension — DONE. Optional `sig`
   + `signer_pubkey` tool args; verify-then-annotate exactly like the
   REST route (canonical ids both sides, `dm_sig_invalid` fail-closed,
   `dm_signature: {...} | null` echo). Unsigned calls byte-identical
   to before plus one `dm_signature: null` field.
3. Rail-side receipts — DONE, additive fields only. `post_task`,
   `claim_task`, `submit_task`, `approve_task`, and `reject_task` (the
   DENY gate decision) each return a `check_receipt` step-0 CuNi
   action-receipt (`hire-rail:<action>`, HMAC-signed with
   `WARRANT_SIGNING_SECRET`); no secret -> explicit `null`, action
   itself never fails on receipt issuance. Existing response fields
   unchanged. `cancel_task` deliberately untouched (refund, not a
   gate decision).
4. `selftest:dm-chain` script — DONE. Added to `src/package.json`:
   `SELFTEST_DISK_ONLY=1 node --import ./lib/ts-alias.hooks.mjs
   app/api/dm/dm-chain.selftest.mjs` (matches the header comment in
   `dm-chain.selftest.mjs`).

## Closeout B (2026-11-28) — REST sig pass-through: DONE

Item 1's STILL BLOCKED is closed: `POST /api/dm/route.ts` now passes
the already-verified `{sig, signer_pubkey}` as the 4th arg to
`sendDirectMessage` (string-pair only, else `undefined` → legacy
path). Anything invalid failed closed at verify above, so unsigned
sends are byte-identical. Verified: tsc clean for `api/dm/*`,
`lib/channels`, `dm-chain`; dm-chain selftest all-pass; crew 60
passed / 1 skipped; ArN evidence+protocol 14 passed. Nothing
committed.
