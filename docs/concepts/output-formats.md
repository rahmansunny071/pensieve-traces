---
title: "Output formats"
description: "STS, ConvoMem conversations and the ConvoMem dataset layout."
---

# Output formats

## STS

[STS](https://huggingface.co/docs/hub/main/en/session-traces-format) is the Hugging Face Session Trace Simple Format: one JSONL file per session, named `<session id>.jsonl`, viewable on the Hub as an [agent trace](https://huggingface.co/docs/hub/main/en/agent-traces). Write it with `pensieve-traces convert --to sts` ([Claude Code](../getting-started/claude-code.md), [claude.ai](../getting-started/claude-ai.md)); the options and the fields STS has no place for (including `is_error`, so a failed tool result looks like any other) are listed there. `convert` writes all sessions or none: if one fails, no new file is left behind and files already in `--out` are not touched; session ids that differ only in case are refused. A conversation with no messages (an empty claude.ai chat, or a Claude Code session with only subagent messages when `--include-sidechains` is off) is skipped, with one stderr note giving the count and ids, because its file would hold only a header and `upload` would push it; nothing is deleted. `convert` writes the header key `pensieveRedacted` (`true` when redaction ran, `false` with `--no-redact`), which [`upload`](../guides/uploading.md) checks. Exports from claude.ai carry `harness: "claude.ai"` in the header.

## ConvoMem conversations

`pensieve-traces convert --to convomem-conversations` exports a project's sessions as [ConvoMem](https://huggingface.co/datasets/Salesforce/ConvoMem)-style conversations (one session per conversation, ordered by start time), in the filler-file layout [convomem-arena](https://github.com/rahmansunny071/convomem-arena) reads (loading them from a local folder needs [convomem-arena#18](https://github.com/rahmansunny071/convomem-arena/issues/18)):

```bash
pensieve-traces convert path/to/<project-dir> --to convomem-conversations --out convomem/
pensieve-traces convert path/to/claude-export --to convomem-conversations --out convomem/
```

Input is detected as for STS (a claude.ai export gives one conversation per chat; `--from` overrides).

`--out` is a directory and receives two files:

- `conversations.json`: `{"evidence_items": [{"conversations": [{"id", "containsEvidence", "messages": [{"speaker", "text"}]}]}]}` (the filler-file layout; `id` is the session id, speakers are `User` / `Assistant`).
- `conversations.message_ids.json`: `{conversation id: [canonical message id, ...]}`, index-aligned with each conversation's `messages`, so Q/A generation can point evidence at exact messages.

Only user prompts and assistant prose are kept; meta, sidechain, system and tool-result messages and empty turns are dropped. Assistant tool calls become one-line `[ran Bash: git status]` summaries (from Python, `tool_activity="drop"` omits them). Redaction is on by default, as for STS, and one anonymizer covers all sessions. The command refuses (writing nothing) if either output file already exists or `--out` would overwrite the input sessions; there is no `--force`, remove the old files or pick another `--out`. The two files are written all or nothing: if the second fails, the first is not left behind, and a file that was already there is never removed or replaced. From Python: see the [Python API](../reference/python-api.md).

## ConvoMem dataset layout

[`build convomem`](../getting-started/convomem-dataset.md) writes, in `--out`:

- `core_benchmark/evidence_questions/<category folder>/<N>_evidence/<persona>.json` (`me.json` from the command line), with folders `user_evidence`, `assistant_facts_evidence`, `changing_evidence`, `abstention_evidence`, `preference_evidence`, `implicit_connection_evidence` (folders without items are not created). Each item has `question`, `answer`, `grading`, `message_evidences` and `conversations` (all `containsEvidence: true`). `grading` is `"rubric"` (the answer is a rubric the reply is judged against: `preferences` and `implicit_connections`) or `"exact"` (a gold answer: the other four categories); `build convomem` writes it for every item. It is an extra key that readers which don't know it ignore. convomem-arena reads it once [convomem-arena#33](https://github.com/rahmansunny071/convomem-arena/issues/33) is done and until then derives grading from the category, so the key changes nothing there yet. From Python, `write_dataset(..., persona="alex")` writes `alex.json` instead of `me.json` (and a filler file of the same name), so one dataset can hold several people; the command line always builds the single persona `me`.
- `core_benchmark/filler_conversations/<persona>.json`: the conversations that are evidence for no item. convomem-arena's mixer leaves an item's own evidence out of its filler, but its data check does not, so keeping evidence conversations in the filler file would make most items flag there. The cost is a smaller filler pool.
- `build_manifest.json`: input and conversation counts (no paths), model name, prompt hashes, whether redaction was on, per-category item counts and the drop counts of each step. No base URL, key or timestamp.

[Check the structure](../guides/checking-convomem.md) with `check-convomem`.
