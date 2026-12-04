---
description: Show your plan's five-hour and weekly usage in the Claude Code status line (Vernier spend check)
---

Set up the Vernier status line for this person. It shows their plan's five-hour and weekly window
usage and the session's list-price spend, and it is how the Vernier spend check learns where the
plan's windows stand (Claude Code gives these numbers only to the status line).

1. Find the script: run
   `ls "${VERNIER_STATE_DIR:-$HOME/.vernier/claude-code}/bin/vernier_statusline.py"`.
   If it is missing, tell the person to start a new Claude Code session once (the plugin's start
   hook installs it) and stop. Use the absolute path that `ls` printed below.
2. The settings file is `$CLAUDE_CONFIG_DIR/settings.json` if `CLAUDE_CONFIG_DIR` is set, else
   `~/.claude/settings.json`. Read it (treat a missing file as `{}`).
3. If it already has a `statusLine` entry that is not Vernier's, show it to the person and ask
   whether to replace it. Do not replace it without a yes.
4. Set `"statusLine": {"type": "command", "command": "python3 <absolute path from step 1>"}`,
   keeping every other setting in the file as it is.
5. Tell the person it is done and that the status line appears after the next answer, for example
   `Opus 5.5 | 5h 42% (resets 14:30) | 7d 18% | USD 0.80 list`.
