# Design: Redaction: deeply nested tool-call arguments raise RecursionError (#26)

## Problem
`redact_session` and `prepare_for_output` raise `RecursionError` when a tool call's `arguments` string is nested very deeply (hundreds of levels or more), because `json.loads`, `copy.deepcopy`, the guard's walk, teich's recursive `anonymize_value`, the `==` check and `json.dumps` all recurse. The session cannot be exported at all, and any hand-rolled `except RecursionError` that returned the original string would leak.

## Proposed approach
Fall back to plain-text redaction, the issue's first option and the same path malformed JSON already takes. `_redact_arguments` becomes a thin wrapper around the existing logic (moved unchanged into `_redact_arguments_structured`) that catches `RecursionError` and returns `anonymizer.anonymize_text(arguments)` on the raw string. The original string is never returned on that path. Rejecting the session with a new error type was not chosen: it would make one odd tool call block the whole export, and the fallback is safe because `anonymize_text` is regex-based and not recursive. The fallback is chosen over a depth pre-scan because it needs no depth constant that varies by interpreter and stack depth.

`metadata` (session and message) is left as is: it is not a string, so there is no safe text fallback, and a `RecursionError` there fails closed (nothing is returned). The docstring says so.

## Alternatives rejected
- New `RedactionError` for deep arguments: blocks the whole export for one call, adds public API.
- Pre-scan for nesting depth: needs a magic limit that depends on the interpreter and the caller's stack depth.

## Files & interfaces touched
- CHANGED `pensieve_traces/redact.py`: `_redact_arguments` wrapper, new private `_redact_arguments_structured`, `redact_session` docstring.
- CHANGED `tests/test_redact.py`: deep-nesting tests (stub and real teich).
- CHANGED `docs/concepts/redaction.md`, `CHANGELOG.md`.
- No public API change; README does not describe argument handling, so it is unchanged.

## Test plan
Offline, synthetic: arguments nested 5x `sys.getrecursionlimit()` with a runtime-assembled fake token at the innermost level, through `redact_session` and `prepare_for_output` with the stub anonymizer; a duplicate-key variant (shadowed secret plus deep value); a shallow (20 levels) case proving normal structural redaction is unchanged; the same deep case with real teich (skipped without the `redact` extra). Existing malformed/duplicate-key tests stay as they are.

## Risks
- Privacy: the fallback goes through `anonymize_text`, so what it catches is what teich's text rules catch; a secret that only key-aware JSON rules would catch (for example a value under a `password` key) may be missed in deeply nested arguments. Accepted: such input is not produced by the Claude Code reader (it rejects deep nesting) and the docs already say redaction is best-effort.
- Spec conformance: arguments are an opaque string in STS; the fallback output may not be valid JSON, as with malformed input today.
- No new dependencies.

## Open questions
None.

## Size estimate
S
