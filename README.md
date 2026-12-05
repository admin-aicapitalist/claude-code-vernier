# Vernier for Claude Code

The `vernier` plugin: Vernier's checks in Claude Code, calling the hosted Vernier API.

## Install (Claude Code)

Get a free key at the [sign-up page](https://vernier-api-4sut5e5a6q-ez.a.run.app/signup), then in a Claude Code session:

```
/plugin marketplace add admin-aicapitalist/claude-code-vernier
/plugin install vernier@vernier      (paste your key when it asks)
```

That is all: it works in the same session. On the first tool call the plugin turns on its status
line (your plan's five-hour and weekly usage) if you have none; if you already have your own, it
leaves it alone and `/vernier:setup` switches it. Change the key or settings later with
`/plugin configure vernier@vernier`.

## Spend check

Before a subagent starts, what it will use:
- **on a fixed plan** (Pro, Max, Team, ...): the share of your five-hour window, with the window
  where it stands and the cheaper model's share; it asks before the window would pass
  `VERNIER_LIMIT_ASK_AT` (default 80%), counting subagents started just before it (a fan-out);
- **on pay per token**: USD against `VERNIER_SPEND_CAP_USD`.

It also asks before every subagent while the weekly window is past the mark, and when one prompt
has started more than `VERNIER_LIMIT_SUBAGENTS_PER_PROMPT` subagents (default 5; again after each
further 5). Inside a subagent it counts tool calls: past `VERNIER_LIMIT_SUBAGENT_CALLS` (default
100) it asks whether the subagent may go on; where no question can be shown (auto, bypass) the
subagent is told to stop and return what it has. On the maintainers' 101 recorded subagent runs,
none went past 100 steps.

Past 100% of a window, a plan with extra usage bills every request to it (Claude Code does not
say whether yours has it): it says so once, and asks about every subagent in USD at list price.

During a session it asks once when a window passes the mark, and again at 95% and 100%, and says whether
what is running will finish: the running subagents' estimate, what was spent since they started,
the share of the window still to go against what is left, the reset time and the current pace
(a stopped subagent is seen by the SubagentStop hook).

How it knows: the status line script saves the plan's window percentages and the session's
list-price USD (Claude Code gives them to the status line, not to hooks); the subagent's USD comes
from `POST /v1/spend/estimate`; what 1% of your window costs is learned on this machine from how
the window moved against the session's spend (or set with `VERNIER_USD_PER_PCT`). Until it has
learned, it shows USD only.

How many steps a subagent will take is forecast from its task: longer task prompts take more
steps, and an Explore task's thoroughness ("quick", "medium", "very thorough") decides which earlier
runs it is compared with. The fit comes from this machine's own earlier subagent runs of the same
type and thoroughness (read once from Claude Code's transcripts and kept in `history.json`, numbers
only), and until there are five of them from a built-in fit. On 98 recorded subagent runs from 18
of the maintainers' sessions, each forecast only from what was known before it started, 63% of
forecasts were within 2 times of what the run cost (plugin 0.5.0, with a fixed 25 steps: 27%).
The window rate is taken from the session that measured it best: other machines on the same account
move the window too, so a session's own spend per point can only understate it.

Enforce is the default. In default mode Claude Code shows the question. In auto
mode it may settle a hook's question without showing it (seen on a Mac, Dec 4), and
bypassPermissions and dontAsk show no prompts, so in those the call is held instead: Claude gets the
question, asks you in the chat, and the same call made again within 10 minutes, after your answer,
goes through. Made again before anyone answered (an unattended run), it stays held.
`mode: shadow` shows what it would ask as a note and never stops a tool. A broken check never stops
a tool.

| Setting | Default | |
|---|---|---|
| `VERNIER_API_URL`, `VERNIER_API_KEY` | | the Vernier API and your key |
| `VERNIER_MODE` | `enforce` | `shadow` for notes only |
| `VERNIER_LIMIT_ASK_AT` | `80` | % of a window |
| `VERNIER_SPEND_CAP_USD` | | pay per token: the session's cap |
| `VERNIER_LIMIT_SUBAGENTS_PER_PROMPT` | `5` | subagents one prompt may start before it asks; `0`: never |
| `VERNIER_LIMIT_SUBAGENT_CALLS` | `100` | tool calls one subagent may make before it asks; `0`: never |
| `VERNIER_SUBAGENT_STEPS`, `VERNIER_SUBAGENT_MAX_STEPS` | learned | fix a subagent's expected steps and its long run |
| `VERNIER_SUBAGENT_BASE_TOKENS`, `VERNIER_SUBAGENT_OUTPUT_TOKENS` | learned | a subagent's first request (system prompt and tools) before its task, and its output per step |
| `VERNIER_HISTORY_DIR` | `~/.claude/projects` | where Claude Code keeps the transcripts the forecast learns from |
| `VERNIER_USD_PER_PCT` | learned | list-price USD per 1% of the five-hour window |
| `VERNIER_API_TIMEOUT_S` | `6` | how long the estimate call may take before the check gives up |
| `VERNIER_STATE_DIR` | `~/.vernier/claude-code` | the gauge, samples, `history.json` and `log.jsonl` of every decision |

Settings chosen at install (`api_key`, `api_url`, `mode`, `ask_at`, `subagents_per_prompt`,
`subagent_calls`) reach the hooks as
`CLAUDE_PLUGIN_OPTION_*`; a `VERNIER_*` env var of the same meaning wins (for local tries).

The status line: a plugin cannot set it, so the start hook keeps a copy of the script at
`~/.vernier/claude-code/bin/` and points `statusLine` at it when none is set (at session start, or
on the first tool call after a mid-session install); `/vernier:setup` replaces someone else's
status line, after asking.

## Your numbers, in Claude Code

Ask Claude in plain words, for example "how many Vernier checks have I used this month?", "what
did Vernier block this week?" or "what did the spend check estimate today?". The plugin's MCP
server (`mcp/vernier_mcp.py`, standard library only) answers with your key:

| Tool | What it reads |
|---|---|
| `vernier_account` | plan, checks and model checks used this month against the plan's limits, reset date, upgrade link |
| `vernier_verdicts` | verdicts per agent and per check over a period (default the last 7 days) |
| `vernier_recent_verdicts` | the latest verdicts: when, agent, tool, verdict, why |
| `vernier_spend_history` | what the spend check estimated and asked on this machine (its local log) |

## Try it locally

`dev/try-local.sh` runs the Vernier API from a local checkout (`VERNIER_API_REPO`) on this machine
with today's prices and opens a fresh Claude Code session with the plugin and the status line, without touching
your settings. The API stops when Claude Code exits.

```
dev/try-local.sh                        # asks (enforce)
VERNIER_MODE=shadow dev/try-local.sh    # notes only
```

Tests: `python3 -m unittest discover tests`.

## License

MIT, see [LICENSE](LICENSE).
