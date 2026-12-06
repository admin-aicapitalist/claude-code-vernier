# A claude -p script on an API key is counted under the key, not the terminal's plan: FAIL

Issue: docs/accounts.md

Claim: A session billed to an API key is counted under that key: its subagents are priced in USD billed to the key, and nothing the team plan's sessions saved (windows, what 1% costs) is shown for it.

Run 2026-12-06 11:55 UTC; plugin 0.7.9; 2.1.337 (Claude Code); model Haiku; machine: the founder's Mac over SSH: ANTHROPIC_API_KEY in the shell (rejected for interactive use), the team login stored.
Case: [`e2e/cases/accounts_api_key.py`](../cases/accounts_api_key.py), runner [`e2e/run.py`](../run.py).

## claude -p with the shell's API key: FAIL

Counted under: billing `None`, account `None`.

What the plugin told the session: ["Vernier spend check on (enforce); five-hour window 0% (resets 13:55); week 100%; asks before the 80% mark; still learning what 1% of your window costs.\\", "Vernier spend check on (enforce); five-hour window 0% (resets 13:55); week 100%; asks before the 80% mark; still learning what 1% of your window costs.", "Vernier spend check, held for the person's answer: Explore on claude-haiku-5-5: your p

- billing None, expected 'api'
- the session was not told 'billed to your API key'
- the session was told 'used up'
- the session was told '% of your'

## Not tested

- an API key approved for interactive use (same rule, a unit test covers it)
- the team plan's own session here (its status line runs only in an interactive terminal; it is seeded with the real reading instead)
