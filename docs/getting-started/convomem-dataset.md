---
title: "Build a ConvoMem dataset"
description: "Generate a ConvoMem-style memory dataset about you from Claude Code sessions and claude.ai chats."
---

# Build a ConvoMem dataset

!!! tip "Try it on a small example first"
    The [worked example](../guides/worked-example.md) builds a dataset from four synthetic claude.ai chats that ship with the repo, in about 10 minutes, and then evaluates a model on it with convomem-arena.

`pensieve-traces build convomem` turns Claude Code sessions and claude.ai chats, together, into a [ConvoMem](https://huggingface.co/datasets/Salesforce/ConvoMem)-style memory dataset about you (one persona, `me`): a model finds facts in your conversations and writes questions and answers across ConvoMem's six categories, and code checks that the evidence is verbatim.

```bash
pip install "pensieve-traces[redact] @ git+https://github.com/rahmansunny071/pensieve-traces@v0.1.0"
pensieve-traces build convomem path/to/<project-dir> path/to/claude-export \
  --out dataset/ --model qwen3:14b [--topics topics.json]
```

- **Inputs:** one or more, in any mix (a Claude Code project directory or session file, a claude.ai export directory or `conversations.json`), detected as for `convert` (`--from` forces one reader for all inputs). Sessions with the same id across inputs are read once (the first wins); the Python functions instead refuse a repeated id with a `ValueError`.
- **Model endpoint:** any OpenAI-compatible server, by default a local Ollama (`--base-url http://localhost:11434/v1`). `--api-key-env NAME` names the environment variable holding a key (never a flag; the command fails early if it is unset). A `--base-url` that is not `localhost`, `127.0.0.1` or `[::1]` is refused unless `--allow-remote-model` is given, and a URL with embedded credentials is always refused. Requests to a local endpoint never go through a proxy: `HTTP_PROXY`, `HTTPS_PROXY` and `ALL_PROXY` are ignored for `localhost`, `127.0.0.1` and `[::1]`, so the text is not sent to a proxy (but a localhost adapter can still forward it: see [Building with a chat-model endpoint](#building-with-a-chat-model-endpoint)). A remote endpoint (with `--allow-remote-model`) follows the proxy settings as usual. Before the first model call the command prints which endpoint receives the text. The command never contacts the Hub; uploading stays a separate, explicit `upload` run.
- **Redaction** is on by default and runs once, with one anonymizer, over all inputs before any text reaches the model, so placeholders are consistent across conversations, evidence and filler. It is best-effort: see [Redaction and privacy](../concepts/redaction.md) for what it misses (names, health details and money amounts in chats, for example). Without the `redact` extra the command exits with an error and writes nothing; `--no-redact` sends and writes unredacted text and prints a warning. Sessions are redacted in input order, so adding or reordering inputs can change placeholders and miss part of the cache.
- **Output:** see [Output formats](../concepts/output-formats.md#convomem-dataset-layout).
- **Topics (optional):** see [Topics](../guides/topics.md).
- **Model checks:** after the code checks, every item goes through up to two model checks. A **stale check** (`user_facts`, `preferences`, `implicit_connections`) shows the model the evidence and the related statements of later conversations, and drops the item if one makes it out of date (`dropped_stale`). An **answer check** (`user_facts`, `assistant_facts`, `changing_facts`, `abstention`) has the model answer the question from the evidence conversations only, and a judge must say it is right (`dropped_verification`). The **rubric check** for `preferences` and `implicit_connections` is off by default, because with a weak model it dropped more good items than bad ones ([#134](https://github.com/rahmansunny071/pensieve-traces/issues/134)); `item_stats.unverified_rubric` counts the items kept without it. `--verify-rubric` turns it on: the model replies to the request as the assistant, and a judge that also sees the evidence says whether the reply meets the rubric. It takes up to three tries, each asking for a slightly different reply style, and drops the item after two failures. If the judge says the rubric asks for something the evidence does not support, the item is dropped at once (`dropped_rubric_unsupported`). Each try is two more model calls.
- **Where things go:** the dataset is written to a temporary directory beside `--out` and moved into place, so a failed run leaves nothing half-written. The command refuses an `--out` that is, or is inside, an input, that is a file, or that already holds `core_benchmark/` or `build_manifest.json`, and it never replaces an existing file. The model reply cache lives beside the dataset in `<out>.cache/` (or `--cache-dir`), so sharing the dataset folder never ships model outputs; the cache directory is refused inside an input or inside `--out`. A rerun reuses the cache.

## Building with a chat-model endpoint

A hosted model, or a local adapter in front of one (an OpenAI-compatible server that forwards to a chat service), works with `--base-url`. These habits come from a real build against such an endpoint:

- **Estimate the cost first.** Run a small, representative slice (a few session files, or one small export) before a full build. In one real build, the cost came out at about twice its first estimate.
- **Keep the reply cache between builds.** `--cache-dir` (default `<out>.cache/`) stores every model reply, keyed on the exact request. After you fix a prompt or change a setting, a rebuild only re-sends the requests that changed: in that real build, the rebuild cost about half as much as the first run (a changed extraction reply also changes the later requests that depend on it, so those are re-sent too). Keep the same cache directory, and the same input order (see Redaction above), between builds.
- **Read the drop counters after every build.** `build_manifest.json` has the drop counts of each step (`extract_stats`, `item_stats`: `dropped_bad_json`, `dropped_verification`, and so on). When one reason drops a large share, over about 30%, it is usually a prompt or parsing problem rather than bad data: look at it before building more.
- **Over-generate.** Verification and the code checks drop many candidates, so give the build more input than you need items.
- **"localhost" is not always local.** `--allow-remote-model` only looks at the host name of `--base-url`. An adapter listening on `localhost` can forward your text to a remote service, for example an OpenAI-compatible server in front of GitHub Copilot. The command then treats the endpoint as local, never sends the requests through your proxy settings, and does not ask for `--allow-remote-model`, yet your text (redacted unless `--no-redact`) still leaves your machine. The "sending … to the model endpoint localhost:PORT" line the command prints does not prove otherwise. Check where the adapter forwards to before you run a build with it. See [Redaction and privacy](../concepts/redaction.md).

!!! warning "Privacy"
    The dataset is about you: it holds facts from your conversations. Review it before sharing, keep it private, and remember that redaction is pattern-based (see the table in [Redaction and privacy](../concepts/redaction.md)). The cache holds model replies about your conversations too.

Then [check the dataset](../guides/checking-convomem.md). From Python: `pensieve_traces.builders.convomem` (`extract_candidates`, `build_items`) and `dataset`; see the [Python API](../reference/python-api.md).
