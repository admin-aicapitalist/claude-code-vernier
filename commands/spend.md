---
description: What your agents spent per harness, agent, run and model (today, 5h or 7d): every machine on your account with a key, this machine without
argument-hint: "[today|5h|7d]"
allowed-tools: Bash(python3:*)
---

The Vernier spend report (every harness on the account with a key and sharing on; else this
machine's Claude Code transcripts):

!`python3 "${CLAUDE_PLUGIN_ROOT}/hooks/vernier_breakdown.py" $ARGUMENTS`

Show the report above exactly as it is, in one code block, with nothing changed or left out. Then,
in at most two short sentences, say which agent or run cost the most and, if there is a flag line,
what it means. Do not run any tool.
