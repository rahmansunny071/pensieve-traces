# Design: Verify rubric-graded items with a respond-style prompt (#92)

Since #136, the rubric check is opt-in, takes up to three tries and uses an evidence-aware judge; see `issue-136.md`.
## Problem
`_verified` always asks the model to answer a question about the person. For `preferences` and `implicit_connections` the "question" is a request to the assistant, so good items can fail verification.
## Proposed approach
New `prompts/verify_respond.txt` (written for this repo, MIT, listed in `ITEM_PROMPT_FILES` so `item_prompt_hashes()` and the cache key change with it). `_verify_file(item)` picks it for `_RUBRIC_CATEGORIES` and `verify_answer.txt` otherwise; judge selection is untouched. Same placeholders (`{conversations}`, `{question}`), same evidence-conversations-only input.
## Files & interfaces touched
- CHANGED: `builders/convomem/items.py`, `tests/test_convomem_items.py`, `NOTICE`, `README.md`, `docs/index.md`, `CHANGELOG.md`
- NEW: `prompts/verify_respond.txt`, this file
## Test plan
Fake chat client shows which prompt each category gets; rubric judge still used and sees the reply; prompt-file test allows one MIT header.
## Risks
Real-model drop counts before/after are not measured here (no model reachable from the cloud session); reported as open in the PR.
## Open questions
None
## Size estimate
S
