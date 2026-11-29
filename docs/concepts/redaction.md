---
title: "Redaction and privacy"
description: "What redaction does, how it is applied, and the measured coverage on chat content."
---

# Redaction and privacy

!!! warning "Privacy"
    Traces can contain prompts, tool output, local paths, secrets, private code and personal data. Redaction is on by default, but review anything before you publish it, and keep datasets private when unsure.

Install the optional extra to enable redaction: `pip install "pensieve-traces[redact] @ git+https://github.com/rahmansunny071/pensieve-traces@v0.1.0"` (uses [teich](https://pypi.org/project/teich/)'s `TraceAnonymizer`; the base install has no dependencies).

```python
from pensieve_traces import prepare_for_output, redact_session

safe = prepare_for_output(session)  # redacts by default; raises if teich is missing
raw = prepare_for_output(session, redact=False)  # explicit opt-out, emits a UserWarning
copy = redact_session(session)  # scrubbed deep copy, input untouched
```

`build convomem` also redacts through `prepare_for_output`, once over all inputs, before any model call. Writers must obtain their session through `prepare_for_output`. It never falls back to unredacted output: without the extra it raises `RedactionUnavailableError`. Tool-call arguments are redacted as JSON when they parse; arguments that are not valid JSON, or are nested deeper than the interpreter's recursion limit, are redacted as plain text instead (no `RecursionError` escapes and no original text is returned; deep arguments get the text rules only, not the key-aware JSON rules). Session and message `metadata` is first normalized to JSON types, because teich only looks inside strings, lists and dicts: a tuple becomes a list, a set or frozenset becomes a sorted list (ordered by `repr` when the members cannot be compared), a dict key that is not a string, number, boolean or `None` becomes `str(key)`, and any other non-JSON value (`datetime`, `bytes`, custom objects) becomes `str(value)` so it is redacted as text. JSON-typed metadata comes out exactly as before, the input session is not mutated, and two keys that collide after conversion raise `ValueError` rather than dropping data. Readers only produce JSON types today, so this matters for programmatic callers. Ids, tool names, timestamps and usage are left as is. Redaction is pattern-based and best-effort, so review output before sharing.

## Usernames

teich replaces a username inside a home path (`/Users/jdoe/app` becomes `/Users/user1/app`) and in `user user 123` listings, and nowhere else. pensieve-traces finishes the job: it collects the usernames from every home path in a session (`/home/NAME`, `/Users/NAME`, `C:\Users\NAME`, and the `-Users-NAME-` form of Claude Code project folders, in any field, tool results and arguments included), asks teich to redact them, and then replaces each name that teich learned wherever it stands alone, with the same placeholder as in the path: `git_branch="jdoe/fix"` becomes `user1/fix`, and `whoami` output `jdoe` becomes `user1`. This covers `title`, `git_branch`, message text, reasoning, tool-call arguments and metadata.

- Whole words only, case-insensitive: `jdoes` and `jdoerr` stay as they are, `JDoe` is replaced.
- A name is replaced only if it appeared in a home path of the same session. A bare name that never shows up in a path cannot be learned, and a name seen in another session of the same dataset is not carried over.
- Names shorter than three characters, names with characters other than ASCII letters, digits, `.`, `_` and `-` (`josé`), names that look like a placeholder (`user2`) and generic account names (`root`, `ubuntu`, `app`, `dev`, `user` and a few more) are not replaced as bare words (generic names name a role, not a person, and replacing them would damage ordinary text). Their paths are still redacted by teich.

## What redaction covers on chat content

teich was tuned on coding sessions. Measured on `redact_session` (teich 0.3.8, the version `uv.lock` pins, plus small pre-passes that also replace card numbers, IBANs and SSN-style numbers (below) and an email address directly followed by a period, or next to a literal backslash-`n`, `r` or `t` escape) on a synthetic claude.ai-style chat (`tests/fixtures/redact/chat_pii_session.json`), pinned by `tests/test_redact_chat_coverage.py` so a teich upgrade that changes coverage shows up as a test change:

| Kind | Replaced |
|---|---|
| email address, also when followed by `.`, `.)`, `."`, a curly quote, `!`, `?`, `:` or `;`, and next to a literal `\n`, `\r` or `\t` (two characters, as in truncated JSON tool arguments) | yes |
| dashed SSN-style number (`987-65-4320`) | yes |
| street address after "I live at" | yes |
| 10-digit phone after a phrase like "Call me at" | yes |
| undashed SSN-style number after "SSN" or "social security number" (`My SSN is 987654320.`) | yes |
| street address after other phrasing ("Send it to 42 Maple Lane, Springfield.") | no |
| 7-digit phone after other phrasing ("My phone is 555-0143") | no |
| IBAN with a valid mod-97 check | yes |
| card number (13 to 19 digits, valid Luhn check) | yes |
| person name | no |
| health detail | no |
| money amount | no |

Card numbers, IBANs and undashed SSN-style numbers are replaced by pensieve-traces' own checks on teich's output (`redacted_card_1`, `redacted_iban_1`, `redacted_ssn_1`; the same number gets the same placeholder everywhere, also across sessions that share one anonymizer). A card number needs 13 to 19 digits (spaces or dashes between groups allowed), a leading 2 to 6 and a valid Luhn check, and an IBAN a valid mod-97 check, so a mistyped number or an ordinary long number such as a timestamp is kept. A nine-digit number counts as an SSN only right after "SSN" or "social security number". Names, health details and money amounts need a model or a human; no deterministic rule is shipped for them, so review claude.ai traces before sharing them.

Not covered: an address with `=` right before it and a literal escape next to it (`email=a@b.invalid\n`; teich's key=value rules apply instead); an address followed by a period and then a letter, digit, `-`, `_`, `%` or `+` with no space (`name@host.invalid.I will`, `.5`, `.2024`, `.-x`), which teich also misses. Phone and address matching depends on the surrounding phrasing (teich 0.3.8 replaces an address only after phrases like "I live at" or "address:"; "My address is …", "Send it to …" and "Deliver to …" are left as is). Redaction does not catch chat personal data in general: review claude.ai traces before sharing them.

## A local endpoint can still be remote

`build convomem` sends redacted text to the model endpoint you give with `--base-url`. It refuses a host that is not `localhost`, `127.0.0.1` or `[::1]` unless you pass `--allow-remote-model`, but that check only looks at the host name. An adapter on `localhost` (for example an OpenAI-compatible server in front of a hosted chat service) can forward the text to a remote service, and the command cannot tell. Treat such an endpoint as remote: redaction is best-effort, so know where the text ends up.
