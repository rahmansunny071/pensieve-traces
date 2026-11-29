# Design: STS writer and `convert` follow-ups from the #35 review (#36)

## Problem
`convert --to sts` writes one file per session as it goes, so a failure on session N leaves sessions 1..N-1 in `--out`. Session ids that differ only in case map to one file on case-insensitive filesystems, so one silently replaces the other. Two test gaps remain: the writer-level redaction test uses a no-op `anonymize_value`, and the entry-point test reads `pyproject.toml` instead of the installed metadata. The `is_error` item asks whether failed tool results can be marked.

## Proposed approach
1. `cli._convert` (STS branch): refuse, before writing anything, a run whose session ids collide after `str.casefold()` (one-line `CliError` naming the ids). Write every session to a private temporary file in `--out` (a hidden `.<id>.jsonl.<n>.part` name, picked with an `exists()` probe by `_part_path` so a user's file is never reused), then, only when all sessions succeeded, `os.replace` each onto `<id>.jsonl`. On any failure, unlink only the temporary files this run created and remove `--out` only if this run created it and it is empty. Files the user already had are never deleted, and an existing `<id>.jsonl` is only replaced after every session was written successfully.
2. Writer-level redaction test: a stub anonymizer whose `anonymize_text` and `anonymize_value` really change values; assert `reasoningContent` and tool `arguments` in the written STS output differ from the input and contain the marker.
3. Entry-point test: `importlib.metadata.entry_points(group="console_scripts")` finds `pensieve-traces` -> `pensieve_traces.cli:main`; drop the `tomllib` read.
4. `is_error`: skipped. STS has no field for it (the writer docstring already lists it as dropped), and the spec lists no field for it. A content prefix would change the message content that is the training and viewing data, and it cannot be told apart from real tool output. The docs keep stating that `is_error` is dropped.

## Alternatives rejected
- Writing straight into `--out` and deleting on failure: risks deleting a pre-existing file of the same name.
- Case-insensitive collision detection by probing the filesystem: not deterministic across machines; `casefold` on ids is.

## Files & interfaces touched
- CHANGED `pensieve_traces/cli.py` (`_convert`; small helper functions)
- CHANGED `tests/test_cli.py`, `tests/test_sts_writer.py`
- CHANGED `docs/reference/cli.md` or `docs/concepts/output-formats.md` (all-or-nothing behaviour), `CHANGELOG.md`
- No change to the writer's output, public API or dependencies.

## Test plan
Offline, synthetic fixtures only. CLI: second session fails (injected writer that raises) leaves no new files and keeps a pre-existing unrelated file and a pre-existing same-named `<id>.jsonl` unchanged; successful run leaves no `.part` files; case-colliding ids refused with nothing written; a newly created `--out` is removed on failure. Writer: changing stub anonymizer. Entry point via `importlib.metadata`.

## Risks
Privacy: temporary files hold redacted output only (same as final files) and are removed on failure; with `--no-redact` they hold raw data in `--out` briefly, as the final file would. Spec conformance: output bytes unchanged. No dependencies. A crash (kill -9) mid-run can leave a `.part` file; it starts with a dot and is not `*.jsonl`, so `upload` ignores it.

## Open questions
None.

## Size estimate
S
