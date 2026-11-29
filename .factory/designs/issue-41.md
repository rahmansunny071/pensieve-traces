# Design: Keep the ConvoMem output pair all-or-nothing (#41)

## Problem
`write_conversations` writes `conversations.json`, then opens `conversations.message_ids.json`.
If the second step fails (disk full, permission, a file that appeared meanwhile), the first file
stays behind and the pair is inconsistent. Items 1 and 3 of #41 are covered by #59 and #49. Item 4
asks for a `--force` flag.

## Proposed approach
- `writers/convomem.py`: new `_write_pair` writes each file to a `.<name>.<n>.part` temp name
  (`_part_path`, never an existing file), and only after both were written publishes them with
  `_publish` (`os.link` then unlink, which fails with `FileExistsError` instead of replacing; falls
  back to an existence check plus `os.replace` where hard links are unavailable).
- On any failure (`BaseException`), remove the finals this run published and every temp file. A
  file that was already in the directory is never removed or replaced.
- `--force`: decided not to add. The refusal to overwrite is a safety guard, and the design review
  on PR #40 put it out of scope. Ticked off as "decided: not adding" so #41 can close.
- Same style as `convert --to sts` (`_write_sts_all`, #36). `cli.py` is unchanged.

## Alternatives rejected
- Delete only `conversations.json` in an `except` after the second open fails: needs the same
  "only what this run created" reasoning and still leaves a window where the first file is visible.
- Add `--force`: irreversible overwrite of user files; out of scope per the review.

## Files & interfaces touched
- CHANGED `pensieve_traces/writers/convomem.py` (private helpers, `write_conversations` docstring)
- CHANGED `tests/test_convomem_writer.py`
- CHANGED `docs/concepts/output-formats.md`, `CHANGELOG.md`
- NEW `.factory/designs/issue-41.md`

## Test plan
Offline, synthetic sessions. Failure injected on the second file leaves neither file and keeps an
unrelated pre-existing file; a final that appears mid-run is kept and the other file removed; a
success leaves no `.part` files. Existing refusal tests stay.

## Risks
Privacy: unchanged, redaction stays on by default and runs before any file is opened. No spec
change (output bytes are identical). No new dependencies. Temp files briefly hold the same content
as the final files, in the user's chosen `--out`.

## Open questions
None.

## Size estimate
S
