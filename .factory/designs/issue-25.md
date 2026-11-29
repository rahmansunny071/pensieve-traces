# Design: Redaction: normalize metadata containers before redacting (#25)

## Problem
`Session.metadata` and `Message.metadata` are `dict[str, Any]`. teich's `anonymize_value` recurses only into `str`, `list` and `dict`, so an email inside a tuple or set placed there programmatically (`{"a": ("jdoe@vexlor-mail.io",)}`) survives `prepare_for_output`. The readers emit JSON types only, so real input is unaffected today; programmatic callers and future readers are exposed.

## Proposed approach
Add a private `_normalize_metadata(value)` in `redact.py` and call it in `redact_session` right before each `anon.anonymize_value(...)` on session and message metadata. It builds new containers (the input is never mutated):
- `str`, `int`, `float`, `bool`, `None`: returned as is, so JSON-typed metadata normalizes to an equal value and redacts exactly as before.
- `list`, `tuple` (incl. namedtuples): list of normalized members.
- `set`, `frozenset`: list of normalized members, sorted; if members are not mutually orderable, sorted by `repr` (deterministic). Never rejected, nothing dropped.
- `dict` (incl. subclasses): rebuilt dict. Scalar keys (`str`, `int`, `float`, `bool`, `None`) are kept; any other key is turned into `str(key)`, because teich redacts string keys and a tuple key would otherwise leak. If two keys collide after that, raise `ValueError` (fail closed, no silent data loss).
- Anything else (datetime, bytes, custom objects): `str(value)`, so it is redacted as text instead of passed through.
`RecursionError` (deep nesting, self-referential containers) is never caught, so it still fails closed as documented in #26.

## Alternatives rejected
- `json.loads(json.dumps(...))` round trip: raises on non-serializable values and silently rewrites all keys.
- Normalizing in `Session.to_dict`: changes the canonical model's behaviour for every writer; the issue puts that out of scope.

## Files & interfaces touched
- CHANGED `pensieve_traces/redact.py`: `_normalize_metadata`, two call sites, docstrings.
- CHANGED `tests/test_redact.py`: new section "metadata normalization (#25)".
- CHANGED `docs/concepts/redaction.md`, `README.md` (redaction notes), `CHANGELOG.md`.
- No public API change.

## Test plan
Offline, synthetic. Stub anonymizer and real teich (`importorskip`): email in a tuple, nested tuple inside a dict, a set, tuple key, non-JSON value (datetime) on session and message metadata; input session not mutated; JSON-typed metadata gives an identical result to the un-normalized path; key collision raises; `RecursionError` propagates for a self-referential list.

## Risks
- Privacy: only widens coverage; non-JSON values become text, redacted by teich's text rules. `str()` of a custom object may be unhelpful but never leaks past redaction.
- Output: redacted metadata now holds lists and strings where tuples, sets or objects were; JSON writers need that anyway. Dict key redaction is not widened beyond what teich does on string keys.
- No new dependencies; spec conformance unaffected.

## Open questions
None.

## Size estimate
S
