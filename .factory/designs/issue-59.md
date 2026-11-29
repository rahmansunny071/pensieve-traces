# Design: ConvoMem extraction: crafted failures and duplicate session ids (#59)

## Problem
`extract_candidates` can still be aborted by crafted input: a deeply nested model reply raises `RecursionError` from `json.loads`, and a directory sitting at a cache-entry path raises `IsADirectoryError` when the reply is written. Separately, the same session id passed twice (an API caller, or a claude.ai export that repeats a conversation uuid) gives two conversations with one id, `IndexError` or a wrong message-id map. This also covers #41 item 1 (`sessions_to_conversations_with_ids`).

## Proposed approach
- `_common.parse_reply` turns `RecursionError` into `ValueError`, so the existing `dropped_bad_json` path handles it (shared with `items.py`, no edit there). `cache_read` treats a `RecursionError` entry as a miss.
- `extract_candidates` wraps the cache write in `try/except (OSError, RecursionError)`: the window counts in `failed_windows`, a warning is logged, the loop continues. A directory at an entry path therefore fails only that window.
- New `DuplicateSessionIdError(ValueError)` and `check_unique_session_ids(sessions)` in `writers/convomem.py`. `sessions_to_conversations_with_ids` calls it first (this covers `sessions_to_conversations`, `write_conversations`, `items.py`). `extract_candidates` and `write_conversations` also call it at the top, before the cache directory is created or any redaction runs. The message lists up to three offending ids.
- CLI: `build convomem` keeps its loader dedupe (first input wins, counted in `duplicates_dropped`); it never reaches the guard. `convert --to convomem-conversations` has no dedupe, so `main()` catches `DuplicateSessionIdError` and prints `pensieve-traces: error: ...`, exit 1, no traceback.

## Alternatives rejected
- Make the guard silently keep the first session: hides data loss for API callers; the CLI already does this deliberately and counts it.
- Cache write failure keeps the reply and carries on: the issue asks for a failed window, and a broken cache directory should be visible (the CLI's "nothing usable" check still works).

## Files & interfaces touched
- CHANGED `pensieve_traces/builders/convomem/_common.py`, `extract.py` (docstrings too)
- CHANGED `pensieve_traces/writers/convomem.py` (NEW `DuplicateSessionIdError`, `check_unique_session_ids`)
- CHANGED `pensieve_traces/cli.py` (one `except` clause and import)
- CHANGED `tests/test_convomem_extract.py`, `test_convomem_writer.py`, `test_cli.py`
- CHANGED `docs/reference/python-api.md`, `docs/reference/limitations.md` if relevant; `CHANGELOG.md`

## Test plan
Offline, fake client, synthetic sessions. Deeply nested reply (`"[" * 100000`) counts one `dropped_bad_json` and later windows still run; directory at a cache entry path fails one window and the others succeed; a nested cache file is a miss. Duplicate ids raise `ValueError` from `extract_candidates` (client never called, cache dir not created), `sessions_to_conversations_with_ids`, `sessions_to_conversations` and `write_conversations` (nothing written). CLI: `convert` with duplicate ids exits 1 with the message and no traceback.

## Risks
Privacy: none (no new text leaves the machine; the error lists ids only). Spec conformance: no writer output change. Dependencies: none. A non-empty-id duplicate of an empty session now also raises; accepted as the stricter, simpler rule. `items.py` cache writes share the same weakness; left to the thread that owns that file.

## Open questions
None.

## Size estimate
S
