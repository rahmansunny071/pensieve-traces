# Changelog

## Unreleased

- Claude Code reader rejects negative `message.usage` token counts with a `ClaudeCodeParseError` carrying the file path and line; `Usage` itself is unchanged (#19).
- Claude Code reader: a message-id collision between files of one session (crafted input such as a record uuid `x#0` next to a multi-part record `x`) raises `ClaudeCodeParseError` naming both files and lines, instead of a bare `ValueError` from `Session` (#18).
- Redaction: tool-call arguments nested deeper than the recursion limit are redacted as plain text instead of raising `RecursionError` (#26).
- `check-convomem` also checks each conversation's `messages` and each message's `speaker` and `text` (evidence and filler files), mirrors convomem-arena's `evidence_speaker_mismatch`, rejects `01_evidence` folders, and reports deeply nested JSON as a problem instead of a traceback; the main-path test asserts real `build convomem` output passes (#71).
- `convert --to sts` is all or nothing: a failure leaves no new files (only this run's temporary files are removed, existing files are never touched), and session ids that differ only in case are refused; the writer-level redaction test uses an anonymizer that changes values, and the entry-point test reads the installed metadata. `is_error` stays dropped (STS has no field for it) (#36).
- CI runs `mkdocs build --strict` on every pull request (new job "Docs build" in `ci.yml`), so a broken docs link fails before merge instead of at deploy; `CLAUDE.md`'s checks list gains the matching step (#83).
- Claude Code reader: a last line that is not valid JSON (a session still being written, or a truncated file) is skipped with one warning naming the file and line instead of stopping `convert` and `build convomem` for the whole folder; invalid JSON on any earlier line still raises (#98).
- `build convomem` no longer sends requests to a local model endpoint (`localhost`, `127.0.0.1`, `[::1]`) through `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`: `OpenAICompatibleClient` uses a proxy-free opener for local hosts, so the redacted text stays on the machine; remote endpoints keep following the proxy settings. `LOCAL_HOSTS` moved to `builders/llm.py` (#68).
- Project descriptions match what the tool does today: the `pyproject.toml` description names claude.ai chat exports and drops OpenRouter Broadcast (planned, #7); the GitHub About text and repository topics are set to the same wording (#50).
- `pensieve-traces --version` prints `pensieve-traces <installed version>` and exits 0 (#100).
- Licensed under MIT (new `LICENSE`); the ConvoMem prompt files adapted from Salesforce ConvoMem stay under Apache-2.0 with their headers. `NOTICE` states the split, `pyproject.toml` declares `license = "MIT AND Apache-2.0"` and ships `LICENSE`, `NOTICE` and the Apache-2.0 text as license files, and the README and docs home page have a License section.
- Factory skills synced to amplifactory v0.17.0: the `factory` skill runs in GitHub Copilot as well as Claude Code (new "Models" section in `CLAUDE.md`), merge gates watch the PR head commit's run and retarget stacked PRs first, an opt-in Copilot merge hook (`merge_hook.py`), and the new opt-in `factory-ci` skill for a local CI runner pool.
- claude.ai reader robustness: conversations without `parent_message_uuid` chain in file order, a message without `content` falls back to its top-level `text`, a file covered by an image/document block gets no second placeholder, a `.zip` input says to unzip the export first; writer-flow test asserts the writers' output (#58).
- Claude Code reader re-parents a message whose `parentUuid` names a record that yields no message (dropped `attachment`/`progress`, redacted-thinking-only assistant) to the nearest ancestor that is a message, or `None`; cycles end in `None` (#17).

## 0.1.0 (2026-11-25)

- Installs come from GitHub, pinned to the release tag; the package is not on PyPI; `__version__` reads the installed version; install hints point at GitHub (#86).
- Repository scaffold and agent factory (CLAUDE.md, factory commands, workflows, CI).
- Canonical session model (`Session`, `Message`, `ToolCall`, `Usage`, `Role`) with lossless JSON round-trip (#1).
- Claude Code reader (`read_session`, `read_project`) from raw session JSONL to the canonical `Session` (#2).
- Redaction pass on by default (`redact_session`, `prepare_for_output`, optional `pensieve-traces[redact]` extra using teich) (#3).
- STS writer (`write_session`, `session_to_sts_lines`) and `pensieve-traces convert --to sts` CLI (#4).
- `pensieve-traces upload` to a private Hugging Face dataset (optional `pensieve-traces[hub]` extra); STS writer adds the `pensieveRedacted` header key (#6).
- `convert` refuses an `--out` directory that would overwrite the input session files (#36).
- ConvoMem conversations export (`convert --to convomem-conversations`, `write_conversations`, `sessions_to_conversations`) with a message-ID map (#5).
- README states that uploading is always intentional: only `pensieve-traces upload` contacts the Hub.
- Factory skill updated to agent-factory v0.6.0 (docs-with-code rule and Documentation tech-debt tracker; ready-to-merge hand-off when a merge is refused, agent-factory#32); new `factory:ready-to-merge` label.
- Factory skill synced to agent-factory v0.8.0 with its new `sync-root-factory` skill (version marker `.claude/skills/factory/VERSION`), plus the `factory-lesson` skill; the Reality check now reads a `Real data:` line from `CLAUDE.md` (missing means `never`).
- claude.ai export reader (`pensieve_traces.readers.claude_ai.read_export`, `ClaudeAiParseError`) from `conversations.json` to canonical `Session`s; README intro, readers diagram and STS status row updated (#46, #44).
- ConvoMem builder 1/3: `OpenAICompatibleClient` (stdlib, local Ollama by default) and `extract_candidates` find candidate memory facts in conversations, with a per-window cache; prompts adapted from Salesforce ConvoMem (Apache-2.0, `NOTICE`) (#8).
- `convert` accepts a claude.ai export (directory or `conversations.json`) for `sts` and `convomem-conversations`; input is auto-detected, `--from {claude-code,claude-ai}` overrides, `load_sessions` is the reusable loader; `--out` inside an export directory is refused (#47).
- ConvoMem builder 2/3: `build_items` turns candidate facts into evidence items (question, answer, verbatim evidence) for the six ConvoMem categories, with code checks (one conversation per evidence message, verbatim evidence, chronology, duplicate questions, convomem-arena's filler check) and model verification with ConvoMem's judge prompts; every model call is cached; shared reply parsing and cache moved to `builders/convomem/_common.py` (#54).
- Redaction coverage on chat personal data is measured and pinned (`tests/test_redact_chat_coverage.py`, README "Redaction" table, teich 0.3.8); `upload` warns before the confirmation prompt, also with `--yes`, how many files are claude.ai chats and what redaction does not catch; new `upload.count_harness` (#48).
- ConvoMem builder 3/3: `pensieve-traces build convomem INPUT... --out DIR --model M` builds a ConvoMem dataset (evidence items for six categories, filler without evidence conversations, `build_manifest.json`) from Claude Code sessions and claude.ai exports in any mix; one redaction pass before any model call, local-only endpoint unless `--allow-remote-model`, optional `--topics`, cache beside the dataset, no-clobber output (`builders/convomem/dataset.py`, `topics.py`) (#55).
- `pensieve-traces check-convomem DIR` and `builders.convomem.check_dataset(path) -> list[Problem]` check the structure of a generated ConvoMem dataset (category and count folders, verbatim evidence from distinct conversations, changing-evidence order, filler without evidence conversations); README documents running convomem-arena's full check once convomem-arena#18 lands (#9).
- Redaction replaces an email address directly followed by a period (teich 0.3.8 left `mail a@b.invalid.` unredacted) with the same placeholder as the bare address, in text, metadata keys and values and tool arguments (`_EmailPeriodGuard` in `redact.py`); README "Redaction" table and pinned coverage rows updated (#67).
- README: the ConvoMem dataset row says local-folder runs need convomem-arena#18, and the factory intro matches opt-in merges by the `factory` skill (#74).
- README: ConvoMem conversations no longer claim convomem-arena loads them from a local folder today (needs convomem-arena#18) (#77).
- README: new "Letting the factory merge for you" subsection (the heading the `factory` skill points to) holds the opt-in merge permission rule (#79).
- Documentation site at https://rahmansunny071.github.io/pensieve-traces/ (MkDocs Material: `mkdocs.yml`, `docs/`, `overrides/`), published to `gh-pages` by the new `.github/workflows/docs.yml`; new optional `docs` extra (`mkdocs-material`); the README is now a landing page with a quick start, and the sections that moved are on the site (#81).
- package metadata links the docs site (`Documentation`, `Changelog` in `[project.urls]`); the repo's About box links it too (#84).
