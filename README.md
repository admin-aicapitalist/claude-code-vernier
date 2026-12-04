# Vernier for Claude Code

Private for now. The `vernier` plugin: Vernier's checks in Claude Code, calling the hosted Vernier API.

## Spend check

Before a subagent starts, what it will use:
- **on a fixed plan** (Pro, Max, Team, ...): the share of your five-hour window, with the window
  where it stands and the cheaper model's share; it asks before the window would pass
  `VERNIER_LIMIT_ASK_AT` (default 80%), counting subagents started just before it (a fan-out);
- **on pay per token**: USD against `VERNIER_SPEND_CAP_USD`.

During a session it asks once when a window passes the mark, and again at 95%, and says whether
what is running will finish: the running subagents' estimate, what was spent since they started,
the share of the window still to go against what is left, the reset time and the current pace
(a stopped subagent is seen by the SubagentStop hook).

How it knows: the status line script saves the plan's window percentages and the session's
list-price USD (Claude Code gives them to the status line, not to hooks); the subagent's USD comes
from `POST /v1/spend/estimate`; what 1% of your window costs is learned on this machine from how
the window moved against the session's spend (or set with `VERNIER_USD_PER_PCT`). Until it has
learned, it shows USD only.

Shadow mode is the default: it shows what it would ask as a note and never stops a tool. A broken
check never stops a tool.

| Setting | Default | |
|---|---|---|
| `VERNIER_API_URL`, `VERNIER_API_KEY` | | the Vernier API and your key |
| `VERNIER_MODE` | `shadow` | `enforce` to ask |
| `VERNIER_LIMIT_ASK_AT` | `80` | % of a window |
| `VERNIER_SPEND_CAP_USD` | | pay per token: the session's cap |
| `VERNIER_SUBAGENT_STEPS`, `VERNIER_SUBAGENT_MAX_STEPS` | `25`, `100` | a subagent's expected steps and its long run (not yet fitted) |
| `VERNIER_USD_PER_PCT` | learned | list-price USD per 1% of the five-hour window |
| `VERNIER_STATE_DIR` | `~/.vernier/claude-code` | the gauge, samples and `log.jsonl` of every decision |

The status line, in `~/.claude/settings.json` (a plugin cannot set it):

```json
"statusLine": {"type": "command", "command": "python3 <plugin dir>/statusline/vernier_statusline.py"}
```

## Try it locally

`dev/try-local.sh` runs the Vernier API from the spend check's branch on this machine with today's
prices and opens a fresh Claude Code session with the plugin and the status line, without touching
your settings. The API stops when Claude Code exits.

```
dev/try-local.sh                        # shadow
VERNIER_MODE=enforce dev/try-local.sh   # asks
```

Tests: `python3 -m unittest discover tests`.
