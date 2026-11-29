# Design: Claude Code reader: report cross-file message-id collisions as ClaudeCodeParseError (#18)

## Problem
Two records of one session can derive the same message id (crafted input: a record uuid `x#0` in file B next to a multi-part record `x` in file A). In-file collisions already raise `ClaudeCodeParseError`, but across files the merge in `_build_session` only dedups by record uuid, so the clash reaches `Session.__post_init__` and surfaces as a bare `ValueError` with no file or line.

## Proposed approach
Option (a) from the issue: raise `ClaudeCodeParseError` naming both files.

- `_FileParser` records the source line of each message in a new `_ParsedFile.record_lines`, parallel to `messages` and `record_uuids`.
- `_build_session` keeps `origin: dict[str, tuple[Path, int]]` (message id -> file, line) for every message it keeps. A message whose id is already in `origin` raises `ClaudeCodeParseError(path=<later file>, line=<later line>, reason)`, where the reason names the earlier file and line. Messages skipped as repeated uuids are not registered, so existing dedup is unchanged.
- Update the "Errors" section of the module docstring, `docs/concepts/readers.md` and `CHANGELOG.md`.

## Alternatives rejected
- (b) Skip the later message with a debug log: the records differ, so this silently drops corrupt or crafted input and disagrees with the in-file behaviour.
- Add collision validation to `Session`: out of scope, and it cannot know files.

## Files & interfaces touched
- CHANGED `pensieve_traces/readers/claude_code.py` (`_ParsedFile`, `_FileParser`, `_build_session`, docstring)
- CHANGED `tests/test_claude_code_reader.py`, `docs/concepts/readers.md`, `CHANGELOG.md`
- No public API change; the exception type already exists.

## Test plan
One offline test with two small synthetic JSONL files in `tmp_path` (`a.jsonl`: multi-part record `x`; `b.jsonl`: record `x#0`), same `sessionId`, via `read_project`: asserts `ClaudeCodeParseError`, `path` is `b.jsonl`, the line, and both file names in the text. Existing repeated-uuid and in-file collision tests remain unchanged.

## Risks
- Privacy: only ids, file names and line numbers appear in the message; no content. Synthetic fixtures only.
- Spec conformance: none (readers only). Dependencies: none.
- A file pair that previously raised `ValueError` now raises its subclass `ClaudeCodeParseError`, so existing `except ValueError` still works.

## Open questions
None.

## Size estimate
S
