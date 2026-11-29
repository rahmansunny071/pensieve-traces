# Design: Close chat PII redaction gaps measured in #48 (#66)

## Problem
teich 0.3.8 misses person names, health details, money amounts, card and bank account numbers, undashed SSN-style numbers, and addresses and phone numbers outside a few trigger phrases. claude.ai traces and ConvoMem datasets built from chats carry this data, and `upload` only warns.

## Proposed approach
Design choice (the issue left it open; made on the maintainer's behalf, to be revisited): ship the option that is deterministic, offline, needs no model and no dependency, and is on by default: extra pattern rules applied to teich's output, with a checksum or a trigger word so ordinary text and code are kept. NEW `_ChatPiiGuard` in `redact.py`, wrapping the anonymizer like `_EmailPeriodGuard`:
- card numbers: 13 to 19 digits (space or dash groups), leading digit 2 to 6, valid Luhn check -> `redacted_card_N`;
- IBANs: country code, check digits, valid mod-97 -> `redacted_iban_N`;
- undashed SSN-style: nine digits right after "SSN" or "social security number" -> `redacted_ssn_N`.
One placeholder per number (spaces, dashes and case ignored), kept in a `WeakKeyDictionary` keyed by the injected or default anonymizer, so it holds across sessions of one write, like teich's own maps. The rules run after teich, on its output, so teich's own secret and token rules see the original text first (a pre-pass broke them: `password=<card>-suffix` leaked its tail; found in review). The `upload` warning text and the docs say what is and isn't covered now.

## Alternatives rejected
- LLM-based PII pass over chat text (names, health, money): the right tool for those, but it sends redaction input to a model, needs its own pinned coverage test and a decision on local-only vs remote; larger than one issue. Filed as follow-up.
- `pensieve-traces review <dir>` (manual confirm step): needs a UI flow and a decision on what blocks `upload`; filed as follow-up.
- Money amounts by pattern (`$4,200`): would damage prices and numbers in code and docs for little privacy gain.
- Undashed nine-digit numbers without a trigger word: phone numbers, ids and timestamps would be hit.

## Files & interfaces touched
- CHANGED pensieve_traces/redact.py (`_ChatPiiGuard`, `_PiiNumbers`, `_luhn_ok`, `_iban_ok`; public API unchanged), pensieve_traces/cli.py (upload warning text)
- CHANGED tests/test_redact.py, tests/test_redact_chat_coverage.py (three rows flip to covered), tests/test_upload.py
- CHANGED docs/concepts/redaction.md, docs/reference/limitations.md, docs/guides/uploading.md, docs/getting-started/claude-ai.md, CHANGELOG.md

## Test plan
Offline with the fake anonymizer: cards (spaces, dashes, contiguous, Amex), IBAN (spaced), SSN after trigger words; non-matches (fails Luhn, 19-digit timestamp, part of a word, decimal, fails mod 97, no trigger word, UUID); same placeholder across fields, formats, truncated-JSON arguments and sessions; the wrapped anonymizer never sees the number. Real teich (importorskip): end to end plus the pinned chat coverage rows.

## Risks
Privacy: only widens redaction (numbers already replaced by teich are not matched again). Over-redaction: a random digit string of 13 to 19 digits passes Luhn with about 10% chance; the leading-digit rule and word boundaries limit this. Not a hard guarantee for names, health and money.

## Open questions
None. Follow-ups (improvement issues): optional LLM-based PII pass; `review` command.

## Size estimate
M
