---
title: "Worked example: claude.ai chats to a ConvoMem dataset"
description: "Build a small ConvoMem dataset from four synthetic claude.ai chats, check it, then evaluate a model on it with convomem-arena."
---

# Worked example: claude.ai chats to a ConvoMem dataset

This page builds a small ConvoMem dataset from four synthetic claude.ai conversations that ship with the repo. It takes about 10 minutes and is small enough to read every item. The second half, evaluating a model on the dataset, is the [convomem-arena worked example](https://rahmansunny071.github.io/convomem-arena/guides/worked-example/).

## 1. The input chats

[`examples/claude-ai-sanity/conversations.json`](https://github.com/rahmansunny071/pensieve-traces/blob/main/examples/claude-ai-sanity/conversations.json) has four conversations in the claude.ai export format (the `conversations.json` of Settings, Privacy, Export data). They borrow the facts and preferences of the public [ConvoMem](https://huggingface.co/datasets/Salesforce/ConvoMem) persona `Small_Business_Owner`: Alex, who runs Aether Pets, a maker of sustainable pet products. The conversations themselves were written for this example. There is no real data in them.

| Conversation | Date | What it holds |
|---|---|---|
| `c1` Canvas supplier and CRM budget | 2026-08-04 | the new supplier Sustainable Textiles Co.; a CRM budget of at most $150 a month |
| `c2` Shipping policy for bulk orders | 2026-08-20 | orders over 15 lbs ship with FedEx; a preference for simple, reliable tools over a flashy UI |
| `c3` Newsletter A/B test | 2026-09-10 | the assistant recommends a story-based versus a discount-based subject line; sustainable materials |
| `c4` Shipping carrier change | 2026-10-02 | orders over 15 lbs now ship with UPS Ground, replacing FedEx |

They are written to reach all six ConvoMem categories: user facts, an assistant recommendation, a value that changes (FedEx to UPS), preferences, facts that matter to a later request, and questions the chats can't answer.

## 2. Install

```bash
git clone https://github.com/rahmansunny071/pensieve-traces.git
cd pensieve-traces
uv sync --locked --extra dev --extra redact
```

## 3. Start a model endpoint

The build needs a chat model behind an OpenAI-compatible endpoint. It makes about 70 calls for these four chats. Pick one:

**Claude, through the Claude Code CLI (fast, uses your Claude subscription).** [`examples/claude-ai-sanity/claude_cli_adapter.py`](https://github.com/rahmansunny071/pensieve-traces/blob/main/examples/claude-ai-sanity/claude_cli_adapter.py) is a small, stdlib-only server on `127.0.0.1` that answers each request by running `claude -p --model sonnet` with no tools. It needs the `claude` command installed and signed in. Leave it running in its own terminal:

```bash
python3 examples/claude-ai-sanity/claude_cli_adapter.py --log build-calls.jsonl
# claude -p adapter on http://127.0.0.1:18765/v1 (Ctrl-C to stop)
```

Everything sent to it goes to Claude. That is fine for these synthetic chats. For your own chats, read [Building with a chat-model endpoint](../getting-started/convomem-dataset.md#building-with-a-chat-model-endpoint) first. `--log` keeps every prompt and reply, so you can see what the builder asked.

**A local model with Ollama (free, slower).** Use Ollama's endpoint, `http://localhost:11434/v1` (the default), with a model that writes reliable JSON, such as `qwen3:30b-a3b`. On a laptop this can take much longer than the Claude route, and a small model yields fewer items.

## 4. Build the dataset

With the Claude adapter:

```bash
uv run --no-sync pensieve-traces build convomem \
  --out ~/convomem-sanity/dataset \
  --model claude-sonnet --base-url http://127.0.0.1:18765/v1 \
  examples/claude-ai-sanity/conversations.json
```

With Ollama, leave out `--base-url` and pass `--model qwen3:30b-a3b`. The adapter ignores the model name, so `claude-sonnet` is only a label, but it is recorded in `build_manifest.json` and keys the reply cache.

It takes about 5 minutes with the adapter. Expected output:

```text
pensieve-traces: sending redacted text to the model endpoint 127.0.0.1:18765
pensieve-traces: 21 items (user_facts=6, assistant_facts=4, changing_facts=1, abstention=4, preferences=1, implicit_connections=5)
/Users/you/convomem-sanity/dataset
```

The counts change from run to run, because the model is not deterministic, but every category should get at least one item. The reply cache sits beside the dataset in `~/convomem-sanity/dataset.cache/`, so a rerun into a new `--out` with `--cache-dir ~/convomem-sanity/dataset.cache` takes under a minute.

## 5. Check and read it

```bash
uv run --no-sync pensieve-traces check-convomem ~/convomem-sanity/dataset
```

```text
abstention_evidence: 2 files, 4 items
assistant_facts_evidence: 1 files, 4 items
changing_evidence: 1 files, 1 items
implicit_connection_evidence: 2 files, 5 items
preference_evidence: 1 files, 1 items
user_evidence: 2 files, 6 items
ok
```

The dataset has the [ConvoMem layout](../concepts/output-formats.md#convomem-dataset-layout):

```text
dataset/
├── build_manifest.json                 # counts, drop reasons, prompt hashes
└── core_benchmark/
    ├── evidence_questions/
    │   ├── user_evidence/1_evidence/me.json
    │   ├── user_evidence/2_evidence/me.json
    │   ├── assistant_facts_evidence/1_evidence/me.json
    │   ├── changing_evidence/2_evidence/me.json
    │   ├── abstention_evidence/{1,2}_evidence/me.json
    │   ├── preference_evidence/1_evidence/me.json
    │   └── implicit_connection_evidence/{1,2}_evidence/me.json
    └── filler_conversations/me.json
```

Each `me.json` holds `evidence_items`. Here is the changing fact, trimmed (the item also carries its two full `conversations`, `c2` and `c4`):

```json
{
  "question": "Which shipping carrier and service do I use for bulk orders over 15 lbs?",
  "answer": "UPS Ground.",
  "grading": "exact",
  "message_evidences": [
    {"speaker": "User", "text": "Can you draft a reply to the Paws & Claws Pet Boutique? ... for all orders over 15 lbs we ship with FedEx, that's our standard bulk policy."},
    {"speaker": "User", "text": "Logistics update I need to remember: ... all bulk orders, anything over 15 lbs, ship with UPS Ground. This replaces our old FedEx arrangement."}
  ]
}
```

To list every question and answer:

```bash
python3 - ~/convomem-sanity/dataset <<'EOF'
import json, pathlib, sys
root = pathlib.Path(sys.argv[1]) / "core_benchmark/evidence_questions"
for f in sorted(root.glob("*/*/me.json")):
    for item in json.loads(f.read_text())["evidence_items"]:
        print(f"{f.parts[-3]}: {item['question']}\n    -> {item['answer'][:120]}")
EOF
```

`build_manifest.json` shows why candidates were dropped (`item_stats`, for example `dropped_shared_conversation` or `dropped_stale`). In this example `filler_conversations/me.json` is empty, because all four chats are evidence for some item. So each evaluation task sees only its own evidence chats: an easy setting. A real export with more chats gives real distractors.

## 6. Evaluate a model on it

Continue with the [convomem-arena worked example](https://rahmansunny071.github.io/convomem-arena/guides/worked-example/). It runs qwen3:4b on this dataset in `context` mode and shows what the results look like. Keep the adapter running if you want Claude as the judge there too. Stop it with Ctrl-C when you're done.
