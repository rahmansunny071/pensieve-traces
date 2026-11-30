# Design: Make the rubric check opt-in, loosen it, add a stale check (#136)
## Problem
The #134 measurement (synthetic personas, Sonnet and Haiku as the model) showed that the respond-style rubric check from #92 drops more good items than bad ones with a weaker model. The judge requires every rubric clause and never sees the evidence, so it can't tell a weak reply from a rubric that asks for things the evidence doesn't support. The one truly bad item it dropped was stale (a later conversation lifted the restriction it relied on), which the check can't see by design.
## Proposed approach
- `build_items(..., verify_rubric=False)`. With `verify` on and `verify_rubric` off, rubric-graded items skip the rubric check and are counted in `Stats.unverified_rubric`. The answer check of exact-graded items is unchanged. CLI: `build convomem --verify-rubric`.
- Rubric check (`_verified_rubric`): up to 3 tries, each with its own `{style}` line in `verify_respond.txt` (empty, "short and concrete", "fit everything the conversations say"). The local client runs at temperature 0, so repeating one prompt would repeat one reply, and a distinct style also gives each try its own cache key. Stop at 2 RIGHT (keep) or 2 WRONG (drop). A failed call or an unreadable verdict counts as WRONG.
- New judge `judge_rubric_evidence.txt` (MIT): gets the question, the evidence messages (speaker and text), the rubric and the reply, and answers RIGHT, WRONG or UNSUPPORTED. UNSUPPORTED means the item is at fault, so the item is dropped at once (`dropped_rubric_unsupported`, also in `dropped_verification`). `judge_rubric.txt` (ConvoMem's copy) has no user left and is removed.
- Stale check (`_stale`, with `verify`, for `user_facts`, `preferences` and `implicit_connections`): candidates from other conversations whose first timestamp is after the item's latest evidence timestamp, sharing at least one content word with the item, most shared first, deduplicated, at most 40. One call with `check_stale.txt` (MIT). STALE drops (`dropped_stale`). No related statement means no call. A missing timestamp, a failed call or an unreadable reply keep the item (the check is a filter, not a gate). It runs before the answer and rubric checks, so a stale item costs no verify calls.
## Files & interfaces touched
- CHANGED: `builders/convomem/items.py`, `cli.py`, `prompts/verify_respond.txt`, `tests/test_convomem_items.py`, `docs/getting-started/convomem-dataset.md`, `docs/reference/cli.md`, `NOTICE`, `README.md`, `docs/index.md`, `CHANGELOG.md`
- NEW: `prompts/judge_rubric_evidence.txt`, `prompts/check_stale.txt`, this file
- REMOVED: `prompts/judge_rubric.txt`
## Test plan
Fake clients: the rubric check is off by default and makes no respond or judge calls; the 2-of-3 table (including UNSUPPORTED and labelled verdicts); the judge sees the evidence; each try has its own prompt and the tries are cached one by one; the stale check drops on STALE, keeps on CURRENT, unreadable or failed replies, sends only related statements from later conversations, and is skipped without `verify` and for other categories.
## Risks
Not measured on a real build: the stale check's precision with a local model, and the cost of up to 6 extra calls per rubric item with `--verify-rubric`. The `user_facts` judge still sees only the evidence snippets (one wrong drop in #134), which is out of scope here.
## Open questions
None
## Size estimate
M
