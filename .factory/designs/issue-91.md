# Design: Accept model replies that wrap the JSON in prose (#91)
## Problem
`parse_reply` only accepts a reply that is pure JSON after `<think>` is stripped, so a chat endpoint that adds prose around the list fails every JSON step.
## Proposed approach
Keep today's path: strip think, strip one whole-reply fence, `json.loads`, then list or single-list-object, else `TypeError`. Only when `json.loads` raises, scan the text with `raw_decode` at each `[` or `{`, skip each decoded value as a whole (no nested lists), and keep the last list or single-list object. No usable value re-raises the original `JSONDecodeError`, so `(ValueError, TypeError)` handling in `extract.py`/`items.py` and the CLI count are unchanged.
## Files & interfaces touched
- CHANGED: `pensieve_traces/builders/convomem/_common.py`, `CHANGELOG.md`, `tests/test_convomem_extract.py` (a prose-only reply with `[]` is no longer a drop)
- NEW: `tests/test_convomem_common.py`, this file
## Test plan
Inline-string unit tests for pure JSON, prose before/after, fenced block in prose, last-wins, nesting, multi-key objects, and error types.
## Risks
A prose citation such as `[1]` after the answer would win ("last list"); accepted per the issue.
## Open questions
None
## Size estimate
S
