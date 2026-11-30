# Design: ConvoMem evidence items: yield and speaker checks (#64)
## Problem
Four non-blocking findings from the review of PR #61, all about yield or checks on real model output: a bare `{"question","answer"}` wording reply is dropped as bad JSON; a judge reply "Answer: RIGHT" counts as WRONG; the `group_*.txt` prompts promise each fact's source message but only a statement is sent; `user_facts`/`assistant_facts` evidence speaker is not checked, so convomem-arena raises `wrong_evidence_speaker`.
## Proposed approach
- `_Run.ask` takes an optional `parse` callable (default the shared `parse_reply`). `_wording` passes `_parse_wording`: `parse_reply` first, then `parse_object_reply(raw, {"question","answer"})` (new in `_common.py`: the whole reply or the last object in it holding both keys). `parse_reply` is untouched.
- `_VERDICT` accepts one optional label (answer, verdict, judgment, result, response, evaluation, grade, "final ..." ) plus a colon before RIGHT/WRONG. A verdict later in a sentence still does not count.
- Group prompts: fix the text, not the payload. "shows who said it (User or Assistant) and its statement" is what `_model_groups` sends; sending messages would add tokens to every grouping call for no gain, since the statement and speaker are what the grouping needs. This changes prompt hashes and cache keys.
- Speaker: `_EXPECTED_SPEAKER = {user_facts: User, assistant_facts: Assistant}` (convomem-arena's `EXPECTED_SPEAKER`); a group with any other speaker is dropped before wording, counter `dropped_wrong_speaker`. (Since #138, a candidate that also cites the other speaker's messages keeps only the expected speaker's messages as evidence; only a candidate with none by the expected speaker is dropped.)
## Files & interfaces touched
- CHANGED: `builders/convomem/items.py`, `builders/convomem/_common.py`, `prompts/group_*.txt` (5), `tests/test_convomem_items.py`, `CHANGELOG.md`
- NEW: this file
## Test plan
Offline fake-client tests for each finding, including negatives (object without both keys, verdict mid-sentence, correct speaker kept).
## Risks
The prompt edits invalidate caches of grouping calls (expected). Yield effect on real output is not measured here.
## Open questions
None
## Size estimate
S
