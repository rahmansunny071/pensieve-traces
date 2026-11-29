# Design: Claude Code reader re-parents messages over message-less records (#17)

## Problem
A Claude Code record's `parentUuid` can name a record that yields no message: a dropped type with a uuid (`attachment`, `progress`, ...) or an assistant record whose only block is `redacted_thinking`. The reader copies that id into `Message.parent_id`, so it points at nothing, `Session.parent_of` returns `None`, and writers that walk the parent chain (#4, #5) silently stop early.

## Proposed approach
Resolve parents where files are merged, in `_build_session`, so parents that sit in another file of the same session also work.

- `_FileParser` records a `links: dict[str, str | None]` of `uuid -> parentUuid` for (a) every dropped record that has a string `uuid` and a string-or-null `parentUuid`, read in `_record` before the type is discarded, and (b) every kept record that yields no message. Only the two ids are kept, never any other content (nothing in `metadata`). A non-string `parentUuid` on a dropped record is ignored, not an error (dropped records are not validated). The first sighting of a uuid wins.
- `_ParsedFile` gains `links`. `_build_session` merges them (earlier file wins) and, after the final message order is known, builds `ids = {m.id}`. For each message whose `parent_id` is not `None` and not in `ids`, `_resolve_parent` walks `links` from that id until it reaches an id in `ids` (result) or `None`, an unknown uuid, or an already visited uuid (cycle). All of those last cases give `None`, with a debug log; a cycle does not raise.
- Only first parts of a record carry an external parent; later parts chain to `uuid#i`, which is in `ids`, so multi-part chaining is untouched. A parent that is a kept message is in `ids` and is left as is.
- Update the "Id and parent contract" section of the module docstring and `docs/concepts/readers.md`.

## Alternatives rejected
- Resolve inside `_FileParser._kept`: fails when the parent lives in another file.
- Raise `ClaudeCodeParseError` on a cycle: a corrupt link in a record we do not keep should not make the whole session unreadable.

## Files & interfaces touched
- CHANGED `pensieve_traces/readers/claude_code.py` (`_FileParser`, `_ParsedFile`, new `_resolve_parent`, `_build_session`, docstring)
- CHANGED `tests/test_claude_code_reader.py`
- CHANGED `docs/concepts/readers.md`, `CHANGELOG.md`
- No public API change.

## Test plan
Synthetic, offline, in `tests/test_claude_code_reader.py`: one dropped `attachment` and one `progress` parent; assistant with only `redacted_thinking` as parent; chain through two consecutive message-less records; message-less record at the root (child gets `None`); kept-message parent unchanged; multi-part record whose first part is re-parented and others chain `uuid#0 -> uuid`; a `parentUuid` cycle among message-less records yields `None` and terminates; unknown parent gives `None`; parent resolved across two files in `read_project`; no sentinel text from dropped records in `to_json()`.

## Risks
- Privacy: only uuids are captured from dropped records, no content. Tests assert a sentinel in a dropped record never appears.
- Spec conformance: none; the STS writer only sees a more consistent parent chain.
- Dependencies: none.
- Behaviour change: a truly unknown parent now becomes `None` instead of a dangling id.

## Open questions
None. Cycle handling picks `None` (the issue allows either).

## Size estimate
S
