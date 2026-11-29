# Design: claude.ai reader: robustness on unverified export shapes, writer-flow test asserts (#58)

## Problem
The claude.ai reader (#46) silently loses data on export shapes other than the verified one. A conversation without any `parent_message_uuid` key keeps only its last message. A message with only top-level `text` and no `content` key yields nothing. One upload that appears as both an `image`/`document` block and a `files[]` entry gets two placeholders. Passing the downloaded `.zip` says "invalid JSON". The writer-flow test only checks that the writers do not raise.

## Proposed approach
All changes are in `pensieve_traces/readers/claude_ai.py`; the safest option is picked where the issue offers alternatives.
- **No parent key anywhere in a conversation:** `_Reader.conversation` tracks whether any message carries the `parent_message_uuid` key; if none does, each message's parent is the previous message in file order. A conversation where some messages have the key (including `null` or the sentinel) is unchanged.
- **Missing `content` key:** in `derive`, only when the `content` key is absent (not `null`, not `[]`), a non-empty string top-level `text` becomes one `text` block. When `content` exists, `text` is still ignored. Chosen over raising, so no data is lost and no export is refused.
- **Duplicate placeholders:** `human()` collects `file_uuid` of `image` and `document` blocks; a `files[]` entry whose `file_uuid` is already seen (from a block or an earlier `files[]` entry) is skipped. The block's placeholder wins. Chosen over renaming the block placeholder, to keep placeholder text unchanged.
- **Zip input:** `load()` checks the bytes it has read for the zip magic (`PK\x03\x04`, or `PK\x05\x06` for an empty archive) and raises `ClaudeAiParseError(location "file")` with "this is a zip archive: unzip the export first, then pass the folder or its conversations.json". The check precedes UTF-8 decoding.
- **Tests:** strengthen `test_output_flows_through_writers` and add a ties test (see below).

## Alternatives rejected
- Order messages by `created_at` when the parent key is missing: timestamps may tie; file order is what the export gives and the tie rule already uses it.
- Opening the zip and reading `conversations.json` inside: new behaviour beyond the issue and a zip-slip surface; CLI input detection (#47) stays unchanged.

## Files & interfaces touched
- CHANGED `pensieve_traces/readers/claude_ai.py` (module docstring and behaviour; no signature changes).
- CHANGED `tests/test_claude_ai_reader.py` (new tests; the fixture's `conv-attach` expectation drops the duplicate `[attached: pic.png]`).
- CHANGED `docs/concepts/readers.md`, `docs/getting-started/claude-ai.md`, `CHANGELOG.md` (one bullet).

## Test plan
Offline, synthetic inline data via `write_export`. No parent key: three messages chain in file order, `dropped_branch_messages == 0`; a mixed conversation (some keys) is unchanged. Missing `content` with `text` falls back; `content: []` with `text` stays empty. Image block plus `files[]` with the same `file_uuid` gives one placeholder; a different uuid keeps both. A file starting with `PK\x03\x04` raises with "unzip" and location `file`. Writer flow: STS tool line has `toolCallId == "tu1"`, the `a1#0` meta message is absent from the ConvoMem text, `t2#0` is in the id map of `conv-tools`, and two leaves with equal `created_at` keep the later one in file order. Update the `conv-attach` expectation.

## Risks
- Privacy: the top-level `text` fallback reads text that is only used when `content` is absent; it passes through the same redaction pass as other text. Synthetic fixtures only; redaction default untouched.
- Spec conformance: no writer changes.
- Dependencies: none.

## Open questions
None.

## Size estimate
S
