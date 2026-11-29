# Design: Test one placeholder per value across sessions and sources (#49)

## Problem
`write_conversations` redacts all sessions with one shared anonymizer, so a value gets one placeholder across conversations. Memory questions that span conversations rely on it, and no test pinned it for two sources.

## Proposed approach
Test only, no code change. NEW `test_real_teich_one_placeholder_per_value_across_sessions_and_sources` in `tests/test_convomem_writer.py` (skipped without the `redact` extra, like the other teich tests) writes a `claude-code` and a `claude.ai` session that share an email and a home path, plus one different email and one different home path, through `write_conversations`. It asserts the shared email and the shared path get the same placeholder in both conversations, different values get different placeholders, and no original value remains. Checked by mutation: giving each session its own anonymizer makes it fail.

## Alternatives rejected
- A fake anonymizer only: would not prove teich's own numbering is shared.

## Files & interfaces touched
- CHANGED tests/test_convomem_writer.py, CHANGELOG.md

## Test plan
The test above, offline with synthetic values.

## Risks
None: test-only, no new dependency.

## Open questions
None. #41's item 3 is already ticked with a link to this issue.

## Size estimate
S
