# Accounts and billing types

People run many Claude Code accounts on one computer, in different ways at the same time: a
terminal on a team plan, the Desktop app on a personal plan, `claude -p` scripts on an API key, a
second login under `CLAUDE_CONFIG_DIR`, a cloud provider, a company gateway. "How much of my limit
will this cost" only means something for the account the session actually runs on. This page says
how the plugin tells them apart, what it keeps for each, and what it was tested on.

The code is [`hooks/vernier_account.py`](../hooks/vernier_account.py) (`who()`).

## How a session's account is told

Hooks and the status line are started by the Claude Code session, so they carry its environment.
`who()` reads only that environment and Claude Code's own files; it runs no command. The first
match wins:

| # | What is seen | Billing | Account key from |
|---|---|---|---|
| 1 | `CLAUDE_CODE_USE_BEDROCK`, `_VERTEX` or `_FOUNDRY` set | `cloud` | provider, region or project |
| 2 | `ANTHROPIC_AUTH_TOKEN` set | `gateway` | base URL and token |
| 3 | `CLAUDE_CODE_ACCOUNT_UUID` set (the Desktop app passes its account) | `subscription` | that account |
| 4 | `ANTHROPIC_API_KEY` set, and used: a `claude -p` session, or the key not rejected | `api` | the key's last 20 characters |
| 5 | `apiKeyHelper` in the user's or project's settings | `api` | config folder and project |
| 6 | `CLAUDE_CODE_OAUTH_TOKEN` set (`claude setup-token`) | `subscription` | that token |
| 7 | the login stored in `.claude.json` of the config folder | `subscription` | that account |
| 8 | none of these | `unknown` | none: nothing is shared |

Only a 12-character hash of each source is kept, never the value.

Three things Claude Code does that its documented order does not say, seen on real sessions
(Dec 6, 2026, Claude Code 2.1.337, macOS):

- **A rejected API key is not used in an interactive session.** When `ANTHROPIC_API_KEY` is in the
  shell, Claude Code asks once whether to use it and records the answer by the key's last 20
  characters (`customApiKeyResponses` in `.claude.json`). A rejected key leaves the terminal on the
  stored login, so row 4 falls through to row 7. `claude auth status` still says `api_key` there,
  which is why the plugin does not ask it.
- **`claude -p` uses the key anyway**, rejected or not (`CLAUDE_CODE_ENTRYPOINT=sdk-cli`).
- **The Desktop app runs on its own account**, whatever the terminal's login is, and ignores
  `ANTHROPIC_API_KEY`. Its sessions get `CLAUDE_CODE_ACCOUNT_UUID` (row 3). From inside such a
  session, `claude auth status` and `claude -p /usage` answer for the terminal's login, not for the
  Desktop account.

The status line checks the guess: Claude Code sends plan windows only to a session on a plan. If
they arrive for a session guessed as `api`, the windows win, the reading stays with that session
only, and the mismatch is logged (`billing_mismatch` in `log.jsonl`).

## What is kept where

The state folder is `~/.vernier/claude-code` (or `VERNIER_STATE_DIR`).

- **Per session:** the session's own window reading, held calls, call counts, allowances.
- **Per account** (`accounts/<key>/`): the last window reading, the samples that teach what 1% of
  the window costs, the learned rate, the `/usage` page. A new session borrows only its own
  account's last reading; a session whose account is `unknown` borrows nothing.
- **Per machine:** how many steps each kind of subagent takes (a fact about the work, not the
  account), and `log.jsonl`, where each row names the account key and billing.

## What each billing type shows

- **subscription:** the plan's windows (from the session's status line, else its account's last
  reading), what 1% costs, extra usage once a window is used up. Status line: `Opus | plan team |
  5h 12% | 7d 40% | session cost USD 3.20`. "session cost" is list price, a measure of plan use.
- **api, cloud, gateway:** no windows. The subagent check says the USD is billed to the key, cloud
  account or gateway, and asks against `VERNIER_SPEND_CAP_USD` when set. Status line:
  `Opus | API key | session cost USD 3.20 (billed)`.
- **unknown:** USD only, and the session start says the account cannot be told.

## The Desktop app

It has no status line, so a Desktop session sees windows only when a terminal session on the same
account saved a reading. The `/usage` page is read in the background only when it would answer for
the session's own account, that is when the Desktop account is the terminal's stored login. On a
different account the Desktop session asks in USD and says why.

## Which account was a session counted under?

At the start of each session the plugin says it: `counted under plan team (the claude.ai login,
account 1a2b3c4d5e6f)`. Afterwards, the log:

```sh
grep '"session_id": "<session id>"' ~/.vernier/claude-code/log.jsonl | head -1
```

## Tested

- Every row above, and that nothing crosses accounts: `tests/test_accounts.py`, and
  `dev/check.py` runs the real scripts for eight configurations sharing one state folder (each
  push).
- End to end on a real machine: [`e2e/results/`](../e2e/results/), cases `accounts_*`.
- Not tested on real accounts: Bedrock, Vertex, Foundry, a gateway, `apiKeyHelper`. Their rows are
  covered by unit tests only.
