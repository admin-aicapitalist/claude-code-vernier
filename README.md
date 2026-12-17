# Vernier for Claude Code

The `vernier` plugin: Vernier's cost forecast and live evals in Claude Code, calling the hosted
Vernier API. Before a subagent starts, it says what the run will cost (a share of your plan's
five-hour window, or USD on an API key), and puts a HOLD on it when the run would take you past 80%.

![The cost forecast asking before a subagent that would take the five-hour window from 77% to about 82%](docs/img/spend-check-ask.png)

The plugin's own output, with the window set to 77% for the picture.

## What agent runs cost

30 days of the maintainers' own agent fleet (2026-11-09 to 2026-12-09, API list prices):

| 30-day bill | Agent runs | Typical run | Worst single run |
| ---: | ---: | ---: | ---: |
| **$2,758** | 592 | $0.68 | **$652** |

1 run in 10 costs 10x the typical run or more, and those runs are 74% of the bill. The spend
forecast tells a subagent's cost before it starts:

![Cost forecast, tested on 119 held-out subagent runs it never saw: 96% never under-forecast by more than 2x, 65% within 2x of the real cost, 74% inside the range it gave, Spearman 0.47](docs/img/cost-forecast.png)

Where the money goes, per agent type: [aicapitalist.net/cost](https://www.aicapitalist.net/cost?s=github-readme). Data as of 2026-12-09.

## Install (Claude Code)

In a Claude Code session:

```
/plugin marketplace add admin-aicapitalist/claude-code-vernier
/plugin install vernier@vernier      (paste your key when it asks, or leave it empty)
/vernier:setup
```

The key is optional. Without it you get the status line, the window warnings, the call limits and
the spend breakdown in tokens. A free key from the [sign-up page](https://api.aicapitalist.net/signup)
adds the cost forecast before each subagent starts, learns what 1% of your window costs, and
prices the spend breakdown in USD. Add it any time with `/plugin configure vernier@vernier`.

That is all: it works in the same session. On the first tool call the plugin turns on its status
line (your plan's five-hour and weekly usage) if you have none; if you already have your own, it
leaves it alone and `/vernier:setup` switches it. Change the key or settings later with
`/plugin configure vernier@vernier`.

**From npm instead.** The same plugin is on npm as
[`@aicapitalist/claude-code-vernier`](https://www.npmjs.com/package/@aicapitalist/claude-code-vernier).
If you have npm, install `vernier-npm@vernier` in place of `vernier@vernier`: install one of the
two, not both, or every forecast runs twice. On npm 12, Claude Code's npm install fails with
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

- It is read from Claude Code's own transcripts (every model response logs its tokens), each
  response once. Without a key it stays on this machine and shows tokens only.
- **With a key, sharing is on** (`share_spend`, default `on`): so the report adds up every
  machine and agent on your account (Claude Code here, an agent such as NanoClaw elsewhere), the
  plugin sends the Vernier API one row per model response: its message id, time, model, token
  counts, the agent type (`main` or the subagent type), the run (a session's first 8 characters,
  or a background task's) and its kind. It also sends your plan's five-hour and weekly window %
  and reset time. **Never a prompt, an answer, a tool input, a file path or a project name.** Then
  `/vernier:spend` shows the account's report with a harness column, and each prompt gives Claude
  one line about the plan when it changed (the windows, when they are full at this pace, and what
  this window's work cost so far per harness). Set `share_spend` to `off` with
  `/plugin configure vernier@vernier` and nothing is sent: the report is this machine's again.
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

## Cost forecast

Before a subagent starts, Vernier forecasts what it will cost and asks you first (a HOLD until you
say go) when it would use up your window or your burn plan:

- **On a plan** (Pro, Max, Team): when it would push your five-hour window past 80%, and before
  every subagent while your week is past 80%.
- **Pay per token:** when the session would pass your burn plan in USD.
- **Many subagents:** when one prompt starts more than 5.
- **A long subagent:** it holds at 100 tool calls until you let it go on.
- **Extra usage:** past 100% of a window it says so, and asks about each subagent in USD.

During a session it tells you when a window passes 80%, 95% and 100%, and whether what is running
will finish before the reset.

The estimate comes from the Vernier API. The plugin sends the subagent's type and model, the length
of its prompt (never the text) and a summary of your earlier runs on this machine (numbers only).

**Modes.** `live` (default; `enforce` also works) asks; `dry-run` (or `shadow`) only notes what it
would ask. Where Claude Code shows no question (auto, bypassPermissions, dontAsk), the call is held
and Claude asks you in the chat; after your answer the same call goes through. An unattended run
stays held. A broken forecast never holds a tool.

| Setting | Default | |
|---|---|---|
| `VERNIER_API_URL`, `VERNIER_API_KEY` | `https://api.aicapitalist.net`, none | the Vernier API and your key |
| `VERNIER_MODE` | `live` | `dry-run` for notes only (`enforce` and `shadow` still work) |
| `VERNIER_LIMIT_ASK_AT` | `80` | % of a window |
| `VERNIER_SPEND_CAP_USD` | | pay per token: the session's burn plan in USD |
| `VERNIER_LIMIT_SUBAGENTS_PER_PROMPT` | `5` | subagents one prompt may start before it asks; `0`: never |
| `VERNIER_LIMIT_SUBAGENT_CALLS` | `100` | tool calls one subagent may make before it asks; `0`: never |
| `VERNIER_SUBAGENT_STEPS`, `VERNIER_SUBAGENT_MAX_STEPS` | forecast | fix a subagent's expected steps and its long run |
| `VERNIER_SUBAGENT_BASE_TOKENS`, `VERNIER_SUBAGENT_OUTPUT_TOKENS` | forecast | a subagent's first request (system prompt and tools) before its task, and its output per step |
| `VERNIER_HISTORY_DIR` | `~/.claude/projects` | where Claude Code keeps the transcripts the run summary is read from |
| `VERNIER_USD_PER_PCT` | from the API | list-price USD per 1% of the five-hour window |
| `VERNIER_API_TIMEOUT_S` | `6` | how long the estimate call may take before the forecast gives up |
| `VERNIER_SHARE_SPEND` | `on` | with a key, share token counts and window % with your account's report; `off`: nothing is sent |
| `VERNIER_USAGE_PAGE` | `on` | the status line reads Claude Code's `/usage` page in the background (every 30 minutes, every 2 once a window is used up) to show extra usage; `off` stops it |
| `VERNIER_SPEND_FLAG` | `on` | the spend flag in the session start message; `off` stops it |
| `VERNIER_SPEND_FLAG_X` | `2` | how many times its usual an agent type or run costs before it is flagged |
| `VERNIER_SEND_RUNS` | `on` | run records (below); `off`: none are kept or sent |
| `VERNIER_LOOP_MODEL` | the session's | the model a review loop's forecast prices, when the session has not said yet (a new `claude -p` run) |
| `VERNIER_STATE_DIR` | `~/.vernier/claude-code` | the gauge, samples, `history.json` and `log.jsonl` of every decision |

Settings chosen at install reach the plugin as `CLAUDE_PLUGIN_OPTION_*`; a `VERNIER_*` variable of
the same meaning wins.

### Run records

To measure how close its forecasts come, the plugin keeps numbers about each finished subagent and
review loop and sends them to the Vernier API in batches, with your key: the agent type (a built-in
type, else `custom`), the model, how deep it ran and from where (the call tree), tokens per kind,
the context size per step, steps, tool calls, start and end, the forecast it was given, and plugin
and Claude Code versions. Sessions and runs are named by hashes salted on your machine. Never sent:
prompts, descriptions, answers, tool names or inputs, file paths, folder or branch names, custom
agent names. They wait in `outbox.jsonl` in the state folder, where you can read them, and go out
at a session start once there are 50 or one is a day old; unsent ones are dropped after 30 days.
`VERNIER_SEND_RUNS=off` stops it.

### Status line

`Opus | 5h 1% (resets 16:30) | 7d 3% | session cost USD 37.81 | 1% ~ USD 1.85`

Your plan's five-hour and weekly use, and the session's cost at list price (on a plan, a measure of
use, not a bill). When extra usage kicks in, it says so and what this session has added. A plugin
cannot set the status line: Vernier sets it when you have none, and `/vernier:setup` replaces yours
after asking.

## Review loops (Ponytail task-to-pr)

Some tools run a loop no one watches: write the code, then a fresh agent reviews it and the main
agent fixes what it found, round after round, until a reviewer finds nothing. Ponytail's
`/ponytail-task-to-pr` does this for up to 10 rounds per task. The cost forecast covers the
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

Ask Claude in plain words, for example "how many Vernier evals have I used this month?", "what
did Vernier hold this week?" or "what did the cost forecast estimate today?". The plugin's MCP
server (`mcp/vernier_mcp.py`, standard library only) answers with your key:

| Tool | What it reads |
|---|---|
| `vernier_account` | plan, evals and model evals used this month against the plan's limits, reset date, upgrade link |
| `vernier_verdicts` | readings (GO, HOLD, ASK, NO READING) per agent and per eval over a period (default the last 7 days) |
| `vernier_recent_verdicts` | the latest readings: when, agent, tool, reading, why |
| `vernier_spend_history` | what the cost forecast estimated and asked on this machine (its local log) |
| `vernier_spend_breakdown` | what was spent per agent, per run and per model on this machine (from the transcripts; only the price list is fetched) |

## Try it locally

`dev/try-local.sh` runs the Vernier API from a local checkout (`VERNIER_API_REPO`) on this machine
with today's prices and opens a fresh Claude Code session with the plugin and the status line, without touching
your settings. The API stops when Claude Code exits.

```
dev/try-local.sh                        # asks (live)
VERNIER_MODE=dry-run dev/try-local.sh   # notes only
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
