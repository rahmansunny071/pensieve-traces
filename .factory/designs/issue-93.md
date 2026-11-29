# Design: Changing facts: compare canonical values; never keep replaced facts as exact evidence (#93)
## Problem
`changing_facts` groups merge neighbouring values only when they are equal as normalized text, so a rewording looks like a change. And a message holding a value that a later conversation replaced can still become evidence for a current exact-answer item (`user_facts`).
## Proposed approach
- Guard 1 in code: `_same_value(x, y)`: equal after `norm`, or equal number sets and one side's non-number words contained in the other's, with a reversal word (no, not, n't contractions with apostrophes removed, sold, quit, stopped, left, ended, cancelled, gave) on one side only counting as a change (review blocker: contractions were missed). The extraction prompt is NOT changed: that would invalidate every extraction cache and the issue says to drop guard 1 if rewordings are not seen in a real build, which cannot be checked from the cloud session. A code-side comparison gives the same effect on existing caches.
- Guard 2: `_changing_runs` returns, per changed subject, runs of candidates that say the same thing; the value of a run is its latest candidate (the one the group uses); `_replaced_messages` collects the (conversation, message) of every candidate of every run but the last, so a value stated again before it changed is covered too (review blocker); any non-changing candidate that cites such a message is excluded from every model-grouped pool and counted once in `dropped_replaced_fact`. Message-level overlap only: no semantic matching of statements.
## Files & interfaces touched
- CHANGED: `builders/convomem/items.py` (`_changing_groups` split into `_changing_runs` + truncation in `build_items`), `tests/test_convomem_items.py`, `CHANGELOG.md`
- NEW: this file
## Test plan
Parametrized same-meaning vs change values; replaced vs current vs never-replaced messages; existing changing tests unchanged.
## Risks
The containment rule can merge a genuine refinement ("Portugal" then "Lisbon, Portugal") into no change; negation guard covers the common reversal. A user_fact that restates the old value in a different message is not caught.
## Open questions
None
## Size estimate
S
