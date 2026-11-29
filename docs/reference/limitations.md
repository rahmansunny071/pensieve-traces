---
title: "Limitations"
description: "What pensieve-traces does not do or cannot verify."
---

# Limitations

- **Redaction is best-effort.** It is pattern-based and misses names, health details, money amounts, card numbers, IBANs and undashed SSN-style numbers in chats, and some addresses and phone numbers. See the [measured coverage](../concepts/redaction.md#what-redaction-covers-on-chat-content).
- **Open privacy gaps.** These are known and not fixed yet; do not share output assuming they are covered. Each entry goes away when its issue is fixed.
    - **A username learned from a home path stays elsewhere** ([#23](https://github.com/rahmansunny071/pensieve-traces/issues/23)). Redaction replaces the path (`/home/jdoe/app`), but the bare word `jdoe` survives in other fields, such as a branch name (`jdoe/fix-login`) or the output of `whoami`.
    - **An email right after a literal `\n` is kept** ([#24](https://github.com/rahmansunny071/pensieve-traces/issues/24)): in malformed (non-JSON) tool-call arguments or plain text where a backslash and an `n` (two characters, not a line break) precede the address, as in `ok\njordan@example.invalid`.
- **Email followed by a period and then text** with no space (`name@host.invalid.I will`) is not covered.
- **The Hub's rendering of the `claude.ai` harness id is unverified** (STS only lists `llama.app`).
- **OpenRouter Broadcast** output is planned, not available. Other agent readers (codex, pi) are later.
- **ConvoMem conversations and datasets** are not loadable by convomem-arena from a local folder yet: that needs [convomem-arena#18](https://github.com/rahmansunny071/convomem-arena/issues/18). `check-convomem` checks structure only; content checks belong to convomem-arena's data check.
- **Fields STS has no place for are dropped** (parent ids, usage, request ids, flags, metadata, `cwd`, `project`, branch, session times).
- **The `pensieveRedacted` marker is an attestation, not proof.**
- **Branches in claude.ai chats:** only the path to the latest message is kept.
