# Design: Redact emails next to a literal backslash escape (#24)

## Problem
teich 0.3.8 skips an email when the previous or next character is a backslash, or when its whitespace-delimited segment contains one (`_looks_like_non_email_reference`). In text with literal (two-character) escapes, such as truncated JSON tool arguments (`{"command": "mail a@b.invalid\n`) or `notes\nsam@b.invalid`, the address survives. Valid JSON arguments are not affected: `json.loads` turns the escape into a real newline first.

## Proposed approach
Extend the existing `_EmailPeriodGuard` (the wrapper every field already goes through) with a pre-pass: NEW `_EMAIL_ESCAPE` matches an address directly after one or more `\n`, `\r` or `\t` escapes, or directly before one. The bare address (never the escape) goes to the wrapped anonymizer, so it gets the same placeholder as everywhere else, in a session and across sessions sharing the anonymizer. The escapes and all other text stay byte-identical. As for the period case, a candidate with `=` or that is not exactly one teich address is left to teich. A period after the address stays with `_EMAIL_DOT`. Plain-text fields (`text`, `reasoning`, `title`, `git_branch`, metadata values and keys) and the non-JSON arguments fallback all use the guard, so they get the fix together. `\r` is included because `\r\n` is the same miss.

## Alternatives rejected
- Split the text on escapes, call teich per piece: breaks teich's segment context and rewrites more text than needed.
- Swap escapes for sentinels and restore them: needs a character that cannot occur in the text.

## Files & interfaces touched
- CHANGED pensieve_traces/redact.py (`_EMAIL_ESCAPE`, `_replace_escape`; public API unchanged)
- CHANGED tests/test_redact.py (fake teich now skips backslash segments like teich; new tests, offline), tests/test_redact_chat_coverage.py and tests/fixtures/redact/chat_pii_session.json (two pinned rows, real teich, importorskip)
- CHANGED docs/concepts/redaction.md, CHANGELOG.md

## Test plan
Fake-teich tests: address after, before and between escapes (`\n`, `\t`, `\r\n`, an escaped backslash then `n`), with a period, same placeholder with and without the escape, every field and arguments (truncated JSON and valid JSON holding a literal escape), input not mutated, and text without such an email unchanged byte for byte (Windows paths `C:\new\tools`, `\temp\jdoe@host`, secrets). Real-teich tests: the same shapes, plus the pinned chat coverage rows.

## Risks
Privacy: only widens redaction. Over-matching turns an address-like token after an escape into a placeholder (e.g. `C:\njdoe@x.invalid`). Known gap, documented: `key=a@b.invalid\n` stays with teich's key=value rules. No new dependency; teich untouched.

## Open questions
None. Upstream: the backslash skip is a teich false negative for literal escapes; worth reporting to teich, not done here. Once teich fixes it, drop the pre-pass and note the version in the docs.

## Size estimate
S

## Implementation notes

- Built as `_EMAIL_ESCAPE` / `_replace_escape` in the `_EmailPeriodGuard` of `pensieve_traces/redact.py` (PR #107): an address directly before or after a literal `\n`, `\r` or `\t` goes to the anonymizer bare, escapes kept. teich skips any address whose neighbour is a backslash or whose whitespace segment contains one, so "address before `\n`" (the issue's example) leaks as well as "after".
- Code review: no blockers. One improvement fixed cheaply in the PR because it made redaction weaker than teich alone: an address followed by `=` (`\njdoe@corp.io.password=secret`, the key reads as part of the domain) is left to teich. Docstrings updated.
- Not fixed (over-redaction only, no leak): an address-like token after an escape can be redacted in part (`\nx@a.bb.com_x`), and `C:\Users\tom@host.invalid` reads `\t` as an escape. Upstream: report the backslash skip to teich.
