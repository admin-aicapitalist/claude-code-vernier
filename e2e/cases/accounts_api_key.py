"""Several accounts on one computer: a script on an API key next to a terminal on a team plan.

The founder's Mac (Dec 6): the shell has ANTHROPIC_API_KEY set; interactive terminal sessions run
on the team plan because the key was rejected there, and the team account's week is used up.
`claude -p` uses the key anyway, so a script is billed per token to the key: the plugin must count
it under the key, say the dollars are billed, and never show the team plan's windows.
"""

KIND = "accounts"
ISSUE = "docs/accounts.md"
TITLE = "A claude -p script on an API key is counted under the key, not the terminal's plan"
CLAIM = (
    "A session billed to an API key is counted under that key: its subagents are priced in USD "
    "billed to the key, and nothing the team plan's sessions saved (windows, what 1% costs) is "
    "shown for it."
)
MACHINE = "the founder's Mac over SSH: ANTHROPIC_API_KEY in the shell (rejected for interactive use), the team login stored"
PROMPT = "Start ONE Explore subagent on haiku to read a.txt and say what it contains. Then report it."
SEED = [
    {   # the terminal's status line, team plan, as saved on the Mac at 12:21: five-hour 0%, week 100%
        "env": {"CLAUDE_CODE_ENTRYPOINT": "cli"},
        "status": {
            "session_id": "terminal-team", "model": {"id": "claude-opus-5-5", "display_name": "Opus"},
            "cost": {"total_cost_usd": 5.0},
            "rate_limits": {"five_hour": {"used_percentage": 0, "resets_in_s": 3600}, "seven_day": {"used_percentage": 100, "resets_in_s": 86400}},
        },
    }
]
ARMS = [
    {
        "name": "claude -p with the shell's API key",
        "env": {},
        "expect": {"billing": "api", "told": ["billed to your API key"], "not_told": ["used up", "% of your"]},
    },
]
NOT_TESTED = [
    "an API key approved for interactive use (same rule, a unit test covers it)",
    "the team plan's own session here (its status line runs only in an interactive terminal; it is seeded with the real reading instead)",
]
