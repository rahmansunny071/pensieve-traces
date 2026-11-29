# Design: check-convomem: shape keys, leading-zero folders, deep JSON, main-path test (#71)
## Problem
`pensieve-traces check-convomem` accepts hand-edited datasets that crash or silently degrade in convomem-arena: a conversation without `messages`, or a message without `speaker`/`text`, passes here but raises `KeyError` in arena's `parse_filler_file` / `parse_evidence_file`; a `01_evidence` folder is accepted here but never read by arena, so its items are skipped; a deeply nested JSON file ends in a `RecursionError` traceback instead of a reported problem. Nothing asserts that real `build convomem` output passes the check.
## Proposed approach
In `builders/convomem/check.py`:
- New `_check_conversations(rel, index, convs, problems)`: every conversation must be an object whose `messages` is a list of objects with string `speaker` and `text`. One problem per conversation (first bad message), naming conversation and message indexes, never text. Used for evidence items (from `_check_item`) and, item by item, for filler files (the filler loop is restructured; "not the filler layout" stays for a wrong top-level shape).
- Leading zero: digits are `[0-9]+`; a count folder with a leading zero (`01_evidence`) is reported as "leading zero: convomem-arena reads only <N>_evidence".
- `_load` and `summarize` also catch `RecursionError` ("nested too deeply").
- Mirror arena's `evidence_speaker_mismatch` (cheap, unambiguous in `data_check/checks.py`): if an evidence's text is found as a message and no such message has the evidence's speaker (compared stripped and case-insensitively, like arena's `normalize_speaker`), report "evidence speaker differs from the conversation's". Skipped when the evidence has no string speaker.
- Update the module docstring (the shape keys are now checked) and the docs guide list; one CHANGELOG bullet.
## Alternatives rejected
- Report every bad message: floods output on one broken file; one per conversation is enough to find it.
- Fuzzy/reworded matching and `wrong_evidence_speaker` from arena: content checks stay in arena's data check.
## Files & interfaces touched
- CHANGED: `pensieve_traces/builders/convomem/check.py` (no public interface change)
- CHANGED: `tests/test_convomem_check.py`, `tests/test_cli_build.py`
- CHANGED: `docs/guides/checking-convomem.md`, `CHANGELOG.md`
- NEW: this file
## Test plan
Synthetic fixtures from the existing `ds` fixture, edited in place: missing `messages` and missing `speaker` in an evidence conversation and in a filler file; non-object message; `01_evidence` folder; deeply nested JSON (`"[" * N`) in an evidence file, checked also through the CLI (summary path); speaker mismatch and its lenient case match. `test_full_run_layout_and_manifest` asserts `check_dataset(out) == []`. All offline.
## Risks
No privacy impact (problems carry indexes and reasons only, no message text), no spec or dependency impact. A stricter check could newly flag datasets that previously passed; that is the purpose.
## Open questions
None
## Size estimate
S
