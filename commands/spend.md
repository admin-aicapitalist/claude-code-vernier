---
description: What Claude Code spent on this machine per agent, per run and per model (today, 5h or 7d)
argument-hint: "[today|5h|7d]"
allowed-tools: Bash(python3:*)
---

The Vernier spend report, read from this machine's Claude Code transcripts:

!`python3 "${CLAUDE_PLUGIN_ROOT}/hooks/vernier_breakdown.py" $ARGUMENTS`

Show the report above exactly as it is, in one code block, with nothing changed or left out. Then,
in at most two short sentences, say which agent or run cost the most and, if there is a flag line,
what it means. Do not run any tool.
