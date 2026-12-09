# Security

Report vulnerabilities privately to corey@slidphilabs.com. Do not open a
public issue for a suspected vulnerability, and never include secrets,
keys, tokens, or personal data in a report.

Scope notes:
- Seat keys live under `.keys/` locally (gitignored) or in the owner-only
  vault - never in this repo, issues, or chat.
- Fail-closed is the house rule: when a check cannot run, the expected
  behavior is refusal with a plain-words reason, not a guessed pass.
