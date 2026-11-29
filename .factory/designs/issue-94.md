# Design: Docs: building with a chat-model endpoint (#94)
## Problem
People building against a hosted or adapter chat endpoint hit avoidable costs and a privacy surprise: `--allow-remote-model` checks only the host, so a localhost adapter can forward text to a remote service.
## Proposed approach
Docs and help text only. New section "Building with a chat-model endpoint" in `docs/getting-started/convomem-dataset.md` (cost estimate on a slice, keep `--cache-dir`, read drop counters in `build_manifest.json`, over-generate, localhost is not always local); a matching section in `docs/concepts/redaction.md`, a bullet in `docs/reference/limitations.md`; the `--allow-remote-model` help in `cli.py` and its copy in `docs/reference/cli.md`; CHANGELOG. No behaviour change: the endpoint check is untouched.
## Files & interfaces touched
- CHANGED: `pensieve_traces/cli.py` (help string), `docs/getting-started/convomem-dataset.md`, `docs/concepts/redaction.md`, `docs/reference/limitations.md`, `docs/reference/cli.md`, `CHANGELOG.md`
- NEW: this file
## Test plan
All checks incl. `mkdocs build --strict` (anchor link). `--help` output matches the CLI reference block.
## Risks
The "twice the estimate" and "about half" figures are the issue's own numbers from a private build, stated as one real build's result.
## Open questions
None
## Size estimate
S
