# Vernier for Claude Code

The `vernier` plugin: Vernier's checks in Claude Code, calling the hosted Vernier API.

## What agent runs cost

30 days of the maintainers' own agent fleet (2026-11-09 to 2026-12-09, API list prices):

| 30-day bill | Agent runs | Typical run | Worst single run |
| ---: | ---: | ---: | ---: |
| **$2,758** | 592 | $0.68 | **$652** |

1 run in 10 costs 10x the typical run or more, and those runs are 74% of the bill. The spend
check forecasts a subagent's cost before it starts:

![Cost forecast, tested on 119 held-out subagent runs it never saw: 96% never under-forecast by more than 2x, 65% within 2x of the real cost, 74% inside the range it gave, Spearman 0.47](docs/img/cost-forecast.png)

Where the money goes, per agent type: [aicapitalist.net/cost](https://www.aicapitalist.net/cost?s=github-readme). Data as of 2026-12-09.

## Install (Claude Code)

Get a free key at the [sign-up page](https://api.aicapitalist.net/signup), then in a Claude Code session:

```
/plugin marketplace add admin-aicapitalist/claude-code-vernier
/plugin install vernier@vernier      (paste your key when it asks)
/vernier:setup
```

That is all: it works in the same session. On the first tool call the plugin turns on its status
line (your plan's five-hour and weekly usage) if you have none; if you already have your own, it
leaves it alone and `/vernier:setup` switches it. Change the key or settings later with
`/plugin configure vernier@vernier`.

**From npm instead.** The same plugin is on npm as
[`@aicapitalist/claude-code-vernier`](https://www.npmjs.com/package/@aicapitalist/claude-code-vernier).
If you have npm, install `vernier-npm@vernier` in place of `vernier@vernier`: install one of the
two, not both, or every check runs twice. On npm 12, Claude Code's npm install fails with
`EALLOWREMOTE` ([anthropics/claude-code#98362](https://github.com/anthropics/claude-code/issues/98362));
until that is fixed, install and update from a terminal with the setting for that one command:

```
npm_config_allow_remote=all claude plugin install vernier-npm@vernier
npm_config_allow_remote=all claude plugin update vernier-npm@vernier
```

## Spend per agent and per run

`/vernier:spend` (or `/vernier:spend 5h`, `/vernier:spend 7d`) shows what Claude Code spent on this
machine, split three ways: **by agent** (the main thread and each subagent type), **by run** (a
session, interactive or `claude -p`, with the subagents it waited for; a background subagent is a
run of its own) and **by model**. Each table adds up to the same total. When an agent type or a
run costs twice its own usual or more today, the report flags it, and so does the next session's
start message, so the expensive one shows up the same day.

From the e2e run below (two `claude -p` runs on Haiku, each with a subagent that Claude Code ran
in the background):

```
Spend today (since 2026-12-10 00:00), from this machine's Claude Code transcripts
Total $0.0063 at list price; 11 model responses; prices: Vernier API.
Tokens: 24.6k in, 145.9k cache reads, 1.3k out.

By agent                           runs       in   cached     out        USD  share
main                                  2    15.4k   106.7k     548    $0.0044    70%
Explore                               1     4.1k    21.9k     500    $0.0010    16%
general-purpose                       1     5.0k    17.4k     219    $0.0009    14%

By run (session or background task) runs       in   cached     out        USD  share
f9cb8053 claude -p, project           1     9.1k    51.9k     293    $0.0025    39%
12db4300 claude -p, project           1     6.3k    54.7k     255    $0.0019    31%
f9cb8053/afc6c9 Explore (bg)          1     4.1k    21.9k     500    $0.0010    16%
12db4300/a07664 general-purpose (     1     5.0k    17.4k     219    $0.0009    14%

By model                           runs       in   cached     out        USD  share
claude-haiku-5-5                      4    24.6k   145.9k    1.3k    $0.0063   100%

Flag: nothing today at 2x its usual or more.
USD is list price (on a plan, what the same usage would cost on the API).
```

For each run, the report matched Claude Code's own cost for it to four decimal places
([e2e report](e2e/results/2026-12-10-spend_breakdown-0.9.0.md)).

- It is read from Claude Code's own transcripts on this machine (every model response logs its
  tokens), each response once. Nothing about your usage is sent anywhere: only the price list is
  fetched from the Vernier API, once a day, with your key. Without a key it shows tokens only.
- USD is list price; a one-hour cache write is priced at twice the input price. On a plan (Pro,
  Max, Team) it is what the same usage would cost on the API, and with the plugin's learned rate
  the report gives the share of a five-hour window it equals. On the maintainers' own sessions the
  report's total for a session came within 10% of the session cost Claude Code reports (a little
  under it: some calls, such as compaction, do not log their usage).
- The flag compares an agent type's day with its median day over the last 14 days it ran, and
  the day's top run with the median earlier run of its kind (a background run with runs of its own
  agent type); each needs 3 earlier days or runs.
- Ask Claude in plain words too ("which subagent cost the most this week?"): the MCP tool
  `vernier_spend_breakdown` answers.

## Spend check

Before a subagent starts, what it will use:
- **on a fixed plan** (Pro, Max, Team, ...): the share of your five-hour window, with the window
  where it stands and the cheaper model's share; it asks before the window would pass
  `VERNIER_LIMIT_ASK_AT` (default 80%), counting subagents started just before it (a fan-out);
- **on pay per token**: USD against `VERNIER_SPEND_CAP_USD`.

It also asks before every subagent while the weekly window is past the mark, and when one prompt
has started more than `VERNIER_LIMIT_SUBAGENTS_PER_PROMPT` subagents (default 5; again after each
further 5). Inside a subagent it counts tool calls: past `VERNIER_LIMIT_SUBAGENT_CALLS` (default
100) the subagent stays stopped until you let it go on. In default mode each call past the limit
asks: a yes lets the next 100 through, a no keeps it stopped (asked again at its next call). Where no
question can be shown (auto, bypass) every call past the limit is refused, with word to stop and
return what it has. Background subagents included. On the maintainers' 101 recorded subagent runs,
none went past 100 steps.

Past 100% of a window, a plan with extra usage bills every request to it (Claude Code does not
say whether yours has it): it says so once, and asks about every subagent in USD at list price.

During a session it asks once when a window passes the mark, and again at 95% and 100%, and says whether
what is running will finish: the running subagents' estimate, what was spent since they started,
the share of the window still to go against what is left, the reset time and the current pace
(a stopped subagent is seen by the SubagentStop hook).

How it knows: the status line script saves the plan's window percentages and the session's
list-price USD (Claude Code gives them to the status line, not to hooks). A session with no status
line reading yet (a new one, or the Desktop app, which has no status line) uses the last reading
saved by a session on the same account, never another's. Without one it asks in USD. The subagent's USD comes
from `POST /v1/spend/estimate`, and so does what 1% of your window costs: with each estimate the
plugin sends, per session on this machine, how many points the window moved and what the session
spent over the same readings (two numbers each; or the rate you set with `VERNIER_USD_PER_PCT`).
Until the API has learned the rate, it shows USD only.

How many steps a subagent will take, and so what it costs, is forecast by the Vernier API. The
plugin sends what is known before the subagent starts: its type and model, the length of its task
prompt in characters (never the text), the thoroughness the prompt states ("quick", "medium",
"very thorough"), and a summary of this machine's earlier runs of the same kind (how many, their
median steps, first request size and output per step, read once from Claude Code's transcripts
and kept in `history.json`, numbers only). How well the forecast does is measured and published
with the API, not here.
Enforce is the default. In default mode Claude Code shows the question. In auto
mode it may settle a hook's question without showing it (seen on a Mac, Dec 4), and
bypassPermissions and dontAsk show no prompts, so in those the call is held instead: Claude gets the
question, asks you in the chat, and the same call made again within 10 minutes, after your answer,
goes through. Made again before anyone answered (an unattended run), it stays held, and so does
a turn nobody typed: a `/loop` or scheduled firing, or a background task ending.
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
| `VERNIER_SUBAGENT_STEPS`, `VERNIER_SUBAGENT_MAX_STEPS` | forecast | fix a subagent's expected steps and its long run |
| `VERNIER_SUBAGENT_BASE_TOKENS`, `VERNIER_SUBAGENT_OUTPUT_TOKENS` | forecast | a subagent's first request (system prompt and tools) before its task, and its output per step |
| `VERNIER_HISTORY_DIR` | `~/.claude/projects` | where Claude Code keeps the transcripts the run summary is read from |
| `VERNIER_USD_PER_PCT` | from the API | list-price USD per 1% of the five-hour window |
| `VERNIER_API_TIMEOUT_S` | `6` | how long the estimate call may take before the check gives up |
| `VERNIER_USAGE_PAGE` | `on` | the status line reads Claude Code's `/usage` page in the background (every 30 minutes, every 2 once a window is used up) to show extra usage; `off` stops it |
| `VERNIER_SPEND_FLAG` | `on` | the spend flag in the session start message; `off` stops it |
| `VERNIER_SPEND_FLAG_X` | `2` | how many times its usual an agent type or run costs before it is flagged |
| `VERNIER_LOOP_MODEL` | the session's | the model a review loop's forecast prices, when the session has not said yet (a new `claude -p` run) |
| `VERNIER_STATE_DIR` | `~/.vernier/claude-code` | the gauge, samples, `history.json` and `log.jsonl` of every decision |

Settings chosen at install (`api_key`, `api_url`, `mode`, `ask_at`, `subagents_per_prompt`,
`subagent_calls`) reach the hooks as
`CLAUDE_PLUGIN_OPTION_*`; a `VERNIER_*` env var of the same meaning wins (for local tries).

The status line: a plugin cannot set it, so the start hook keeps a copy of the script at
`~/.vernier/claude-code/bin/` and points `statusLine` at it when none is set (at session start, or
on the first tool call after a mid-session install); `/vernier:setup` replaces someone else's
status line, after asking.

It reads, for example, `Opus | 5h 1% (resets 16:30) | 7d 3% | session cost USD 37.81 | 1% ~ USD
1.85`. The session cost is what Claude Code reports for the whole session so far (it carries on
across a resumed or compacted session), at API list prices: on a plan it is a measure of use, not a
bill, except on extra usage, which is billed at those prices.

Once any limit is used up (the five-hour window, the week, or a per-model week such as Fable's),
Claude Code goes on with extra usage (when it is turned on), billed at API prices, while the line
can read 0% for the five-hour window. The line then says so: `extra usage (in use; this session
~USD 2.40)`, with what this session has added since (its list-price USD, which is what extra usage
bills). Claude Code does not give extra usage to the status line; the script reads its `/usage` page
in the background (`claude -p /usage`: no model call, no plugin loaded) for the per-model weeks
(Fable's), and would add the month's total (`USD 389.11 of 900`) if that page printed it. As of
Dec 2026 only the interactive `/usage` screen shows the total, so the line does not. Behind a gateway with a spend
limit, Claude Code passes that limit (`rate_limits.spend_limit`) and the line shows it instead:
`spend USD 40.00 of 100`.

## Review loops (Ponytail task-to-pr)

Some tools run a loop no one watches: write the code, then a fresh agent reviews it and the main
agent fixes what it found, round after round, until a reviewer finds nothing. Ponytail's
`/ponytail-task-to-pr` does this for up to 10 rounds per task. The spend check forecasts the
**whole loop**, not one reviewer at a time:

- **Before the loop starts** (the prompt runs `/ponytail-task-to-pr`): the write turn, plus the rounds
  times one review agent and one fix turn, as a share of your five-hour window and in USD at list
  price: the expected cost, one number. The rounds are learned from this machine's finished loops
  (the median); until 3 have finished it says the rounds are a guess.
- **At every round from the second**: what the loop has spent so far, what the rest should cost, and
  the findings per round. It asks when the loop has spent more than its expected forecast, or when
  the findings did not drop for two rounds.
- Several loops open at once count together. Any other loop is found too: the second review agent on
  the same PR or branch in one session starts the forecast for the rest.

A real run is in [ponytail-vernier-example](https://github.com/admin-aicapitalist/ponytail-vernier-example):
a todo app built by Ponytail, with the forecast against what each task and each round cost.

## Several accounts on one machine

A terminal on a team plan, the Desktop app on a personal plan, `claude -p` scripts on an API key,
a second login under `CLAUDE_CONFIG_DIR`, Bedrock, Vertex or a gateway: each session is counted
under its own account and billing type, and what one account's sessions learn (window readings,
what 1% costs, the `/usage` page) is never shown for another. The status line names it
(`plan team`, `API key`, `cloud`, `gateway`), and on a key, cloud or gateway the session's USD is
marked `(billed)`: real money, not a measure of plan use. How it works, and how to check which
account a session was counted under: [docs/accounts.md](docs/accounts.md).

## Tested end to end

What this plugin says it does on public Claude Code issues is checked with real Claude Code and a
real model in [`e2e/`](e2e/README.md), with the reports, including the runs that failed before a fix.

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
| `vernier_spend_breakdown` | what was spent per agent, per run and per model on this machine (from the transcripts; only the price list is fetched) |

## Try it locally

`dev/try-local.sh` runs the Vernier API from a local checkout (`VERNIER_API_REPO`) on this machine
with today's prices and opens a fresh Claude Code session with the plugin and the status line, without touching
your settings. The API stops when Claude Code exits.

```
dev/try-local.sh                        # asks (enforce)
VERNIER_MODE=shadow dev/try-local.sh    # notes only
```

Tests: `uv run --no-project python -m unittest discover tests`.

## Releases

Each version is on npm as [`@aicapitalist/claude-code-vernier`](https://www.npmjs.com/package/@aicapitalist/claude-code-vernier),
published from a tag by `dev/release.py`: it checks the tag out clean, runs `dev/check.py` on the
newest Python and on 3.9, packs exactly the plugin's files (no install scripts), publishes, and
then checks a copy installed from npm the way Claude Code runs it. The publishing token is
stage-only: the script stages the version, and it goes public only when a maintainer approves it
with their own 2FA (`npm stage approve`).

```
uv run --no-project python dev/release.py v0.11.0 --dry-run     # everything but the publish
NPM_TOKEN=... NPM=/path/to/npm-11-or-newer uv run --no-project python dev/release.py v0.11.0
```

## License

MIT, see [LICENSE](LICENSE).
