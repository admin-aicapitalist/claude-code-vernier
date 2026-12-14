# AGENTS.md: installing Vernier for Claude Code

For an AI agent setting this plugin up for a person. What it does: before a subagent starts, it
forecasts what the subagent will cost (share of the five-hour and weekly window on Pro, Max or Team
plans, or USD on pay per token) and asks the person before one would take a window past 80%.
Details: [README.md](README.md).

## 1. The key (the person does this)

The plugin needs a free Vernier API key (starts with `vk_`). Sign-up is by email, so ask the
person to get one at https://api.aicapitalist.net/signup?s=agents-md and paste it
to you. Do not try to sign up on their behalf.

## 2. Install (shell, no prompts)

```sh
claude plugin marketplace add admin-aicapitalist/claude-code-vernier
claude plugin install vernier@vernier
echo '{"api_key":"vk_..."}' | claude plugin configure vernier@vernier --values-stdin
```

Then restart Claude Code. Every other option has a default. To check: `claude plugin configure
vernier@vernier --json` lists `api_key` as configured.

Inside a Claude Code session the same is `/plugin marketplace add admin-aicapitalist/claude-code-vernier`,
then `/plugin install vernier@vernier` (it asks for the key), then `/vernier:setup` for the status line.

## 3. Options

Set them the same way (`--values-stdin` with a JSON object; options left out keep their values):

| Option | Default | |
|---|---|---|
| `api_key` | | required, the person's key |
| `mode` | `live` | `dry-run`: notes only, never asks or holds (`enforce` and `shadow` still work) |
| `ask_at` | `80` | % of a window at which it asks |
| `subagents_per_prompt` | `5` | subagents one prompt may start before it asks; `0`: never |
| `subagent_calls` | `100` | tool calls one subagent may make before it asks; `0`: never |
| `api_url` | the hosted API | leave as it is |

Environment variables (`VERNIER_*`) for scripts and CI are in the README's settings table.

## Other MCP clients

Without Claude Code's hooks, the cost forecast and live evals are also a remote MCP server (in the MCP Registry as
`net.aicapitalist/vernier`): `https://mcp.aicapitalist.net/v1/mcp`, streamable HTTP, header
`X-API-Key` with the same key. Tools: `vernier_estimate_spend`, `vernier_check_action`,
`vernier_account`, `vernier_recent_verdicts`. These evaluate what the client sends; the
plugin's plan-window readings stay with the plugin.

## Plans

Free: the cost forecast with no monthly limit, plus 10,000 live evals a month. Paid: EUR 25 a
month. Our own 30-day agent bill, run by run: https://www.aicapitalist.net/cost
