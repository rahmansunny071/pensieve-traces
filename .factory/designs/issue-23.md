# Design: Replace bare usernames learned from home paths in every field (#23)

## Problem
teich 0.3.8 replaces a username only inside home paths and `user user <digit>` listings. After `cwd="/Users/jdoe/app"` is redacted, `git_branch="jdoe/fix"` and a tool result `jdoe` (from `whoami`) keep the real name, although teich already mapped `jdoe` to `user1`.

## Proposed approach
Decision: the fix lives in pensieve (a wrapper, like `_EmailPeriodGuard`), not upstream-only, because the leak ships today; an upstream report is recommended but not part of this PR. It reads no private teich state (`_username_map` is private and teich is pinned `<0.4`).
NEW `_BareUsernameGuard` wraps the anonymizer in `redact_session`. Before the field pass, `learn(strings)` scans every string `redact_session` redacts (NEW `_session_strings`: cwd, project, title, git_branch, metadata keys and values, message text, reasoning, raw tool-call arguments, message metadata, in that order) for home paths with a pattern copied from teich (`_HOME_PATH`, also the `-Users-NAME-` encoding). For each new name it asks the wrapped anonymizer to redact the matching path and takes the placeholder from the result. It counts only when the result is the same path with `userN` in place of the name, so names teich skips (`Public`, `Shared`) and anonymizers without username mapping learn nothing. Every string that then goes through the wrapper (`anonymize_text`, and values including dict keys) has each learned name replaced, whole word (`(?<![A-Za-z0-9_])name(?![A-Za-z0-9_])`), case-insensitive, by that placeholder, so a path and a bare mention share one placeholder. The replacement runs on the already redacted string and adds no characters that need JSON escaping, so JSON arguments stay valid, and the unchanged-JSON shortcut in `_redact_arguments` still holds.
Skipped: names under three characters (teich's own owner/group rule) and a small set of generic account names (`root`, `ubuntu`, `app`, `dev`, `user`, ...): they name no person and replacing them would damage ordinary text. Their paths are still redacted by teich. Numbering: the pre-scan teaches teich the home usernames before the field pass, so a username can get a lower `userN` than an email-derived one that appears earlier.

## Alternatives rejected
- Read teich's private `_username_map`: breaks on a teich upgrade.
- Only document the limit / report upstream: the leak stays until teich ships a fix.

## Files & interfaces touched
- CHANGED pensieve_traces/redact.py (`_BareUsernameGuard`, `_session_strings`, `_value_strings`; public API unchanged)
- CHANGED tests/test_redact.py (a fake that maps home-path usernames like teich; stub and real-teich tests, offline)
- CHANGED docs/concepts/redaction.md (new "Usernames" section), docs/reference/limitations.md (entry removed), CHANGELOG.md

## Test plan
Fake-teich: `jdoe/fix` and `whoami: jdoe` replaced with the path's placeholder; `jdoes`, `jdoerr`, `xjdoe`, `jdoe_` kept; every field, JSON, truncated-JSON and non-JSON arguments, metadata keys; usernames from any field (tool arguments, Windows and encoded paths); generic, short, skipped and never-seen names untouched; an anonymizer without username mapping changes nothing; one placeholder with a shared anonymizer. Real teich (importorskip): same shapes end to end.

## Risks
Privacy: only widens redaction. A common first name used as a username (`sam`) also replaces the word in ordinary text of that session; over-redaction, not a leak. A username only ever bare (never in a path) cannot be learned, and a name learned in session A is not applied to session B of the same write (per-session scan); documented.

## Open questions
None.

## Size estimate
M
