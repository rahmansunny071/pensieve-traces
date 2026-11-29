# Design: Claude Code reader: reject negative usage counts (#19)

## Problem
`message.usage` with a negative token count (e.g. `output_tokens: -5`) is accepted by the Claude Code reader and flows into `Usage`, so summed totals and downstream writers are silently wrong. A negative count is corrupt input and should fail like other malformed usage, naming the file and line.

## Proposed approach
In `_FileParser._usage` (`pensieve_traces/readers/claude_code.py`), after the integer check, raise `self.fail(f"usage.{src} is negative")` when `n < 0`. Zero, missing and null counts still map to 0. Update the "Errors" section of the module docstring to say malformed `usage` includes negative counts.

Decision on `Usage` in `model.py`: it does NOT validate non-negative counts. Reason: that would change the shared model and the error type (`ValueError` instead of `ClaudeCodeParseError`) for every reader and for `from_dict`, which is out of scope for this issue, and the reader check already gives a path and line. It can be filed as a separate improvement if a second reader or writer needs the invariant.

## Alternatives rejected
- Validate in `Usage.__post_init__` / `from_dict`: changes the shared model's error type for all readers; no path or line there.
- Clamp negatives to 0: hides corrupt input.

## Files & interfaces touched
- CHANGED `pensieve_traces/readers/claude_code.py` (`_usage`, module docstring)
- CHANGED `tests/test_claude_code_reader.py` (next to the existing usage tests)
- CHANGED `docs/concepts/readers.md`, `CHANGELOG.md`
- No public API change.

## Test plan
Offline, inline JSONL: a negative value in each of the four keys raises `ClaudeCodeParseError` with the right `path`, `line` and key name in the reason; a zero count and a null/missing count still give 0.

## Risks
- Privacy: error text carries the key name only, not the value. No redaction or spec impact. No dependencies.
- Behaviour change: a file with negative usage now fails instead of loading.

## Open questions
None.

## Size estimate
S
