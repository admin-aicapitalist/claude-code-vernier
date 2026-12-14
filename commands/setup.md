---
description: Switch the Claude Code status line to Vernier's (your plan's five-hour and weekly usage); only needed when you already had your own
---

Set up the Vernier status line for this person. It shows their plan's five-hour and weekly window
usage and the session's list-price spend, and it is how the Vernier cost forecast learns where the
plan's windows stand (Claude Code gives these numbers only to the status line).

1. Install the script (this works right after installing the plugin, before any new session): run
   `python3 "${CLAUDE_PLUGIN_ROOT}/hooks/vernier_spend.py" install-statusline`.
   If that path does not exist, find the plugin's copy and run the same with it:
   `find "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins" -path "*vernier*" -name vernier_spend.py`
   (take the newest if there are several). The command prints the script's absolute path; use it
   below.
2. The settings file is `$CLAUDE_CONFIG_DIR/settings.json` if `CLAUDE_CONFIG_DIR` is set, else
   `~/.claude/settings.json`. Read it (treat a missing file as `{}`).
3. If it already has a `statusLine` entry that is not Vernier's, show it to the person and ask
   whether to replace it. Do not replace it without a yes.
4. Set `"statusLine": {"type": "command", "command": "python3 <absolute path from step 1>"}`,
   keeping every other setting in the file as it is.
5. Tell the person it is done and that the status line appears after the next answer, for example
   `Opus 5.5 | 5h 42% (resets 14:30) | 7d 18% | USD 0.80 list`.
