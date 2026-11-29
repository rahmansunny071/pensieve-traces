# Design: Per-item grading and per-persona evidence files (#95)
## Problem
Grading (`rubric` vs gold answer) is derived from the category in two places (the verification and judge prompts here, and convomem-arena's judges), so a dataset can't say otherwise. The writer also fixes the evidence file name to `me.json`, so a dataset can hold one person only. `build_items` always builds all six categories.
## Proposed approach
Pensieve side only; the arena reads the key once convomem-arena#33 lands, and until then ignores it (extra keys are ignored, as for `topics`).
- `EvidenceItem` gets `grading: str = ""` (`"rubric"` | `"exact"`), resolved in `__post_init__` to the category default (`preferences`, `implicit_connections` -> `rubric`; the other four -> `exact`); any other value raises `ValueError`. `_judge_file` and `_verify_file` read `item.grading` instead of the category, in the order convomem-arena#33 specifies: `rubric` -> `judge_rubric.txt` / `verify_respond.txt` whatever the category; otherwise `user_facts` -> the single/multi user-facts judge, `abstention` -> the abstention judge, else `judge_default.txt`. Every default item resolves to the same files as before. An unknown category or a grading outside `rubric`/`exact` raises `ValueError`.
- `write_dataset` writes `"grading"` into every item, right after `answer`. It takes `persona: str = "me"`: the evidence and filler files are `<persona>.json`. A persona must `re.fullmatch` `[A-Za-z0-9][A-Za-z0-9_-]{0,63}` (no dot, so `me.json` can't become `me.json.json`; no separators), else `ValueError`, checked with every item's `grading` before anything is written. `manifest` may be `None` to write no manifest, so a second persona can be added to the same root (the writer never overwrites: an existing file raises as before). `PERSONA_FILE` stays as the default name.
- `build_items(..., categories=None)`: an iterable of category names to build; `None` is all six. An unknown name raises `ValueError` before any model call. Stats keep all six keys (zeros for skipped ones). The changing-value merge and the replaced-fact exclusion still run. Questions are deduplicated only among the chosen categories, so a subset can keep a question the full build drops as a duplicate of a skipped category's (tested).
- `check_dataset` accepts items with a `grading` key and reports a value other than `rubric`/`exact` as a problem; it already reads every `*.json` in a count folder and pairs filler by file name, so extra personas pass.
- No CLI flag: the command builds the single persona `me`. Exposing `--persona` and `--categories` is a follow-up.
## Alternatives rejected
- Writing `grading` only for non-default items: the arena would still need the category fallback forever, and an explicit key per item is what the issue asks for.
- Multi-persona manifest: out of scope; the manifest stays one file per root.
## Files & interfaces touched
- CHANGED: `builders/convomem/items.py`, `builders/convomem/dataset.py` (also its module docstring), `builders/convomem/check.py` (also its docstring), tests (`test_convomem_items.py`, `test_convomem_dataset.py`, `test_convomem_check.py`), `docs/concepts/output-formats.md`, `docs/guides/checking-convomem.md`, `docs/reference/python-api.md`, `CHANGELOG.md`
- NEW: this file
## Test plan
Default grading per category; explicit override and invalid value; `grading` in written items; persona files for evidence and filler; two personas in one root; bad persona names; `categories` subset and unknown name; `check_dataset` with a valid, an invalid and an absent `grading`; existing tests unchanged (key order aside).
## Risks
Data contract: the extra key is read by tools we don't control. convomem-arena ignores unknown item keys today (checked in `parse_evidence_file`: it reads named fields only), and Salesforce's own loader is not ours; if some third-party reader is strict about extra keys, `grading` would break it. Mitigation: documented in the output-formats page.
## Open questions
None
## Size estimate
M
