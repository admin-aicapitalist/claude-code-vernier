# A claude -p script on an API key is counted under the key, not the terminal's plan: PASS

Issue: docs/accounts.md

Claim: A session billed to an API key is counted under that key: its subagents are priced in USD billed to the key, and nothing the team plan's sessions saved (windows, what 1% costs) is shown for it.

Run 2026-12-06 11:55 UTC; plugin 0.8.0; 2.1.337 (Claude Code); model Haiku; machine: the founder's Mac over SSH: ANTHROPIC_API_KEY in the shell (rejected for interactive use), the team login stored.
Case: [`e2e/cases/accounts_api_key.py`](../cases/accounts_api_key.py), runner [`e2e/run.py`](../run.py).

## claude -p with the shell's API key: pass

Counted under: billing `api`, account `08531bd241cc`.

What the plugin told the session: ["Vernier spend check on (enforce); counted under API key (an API key, account 08531bd241cc); asks in USD, billed to your API key.\\", "Vernier spend check on (enforce); counted under API key (an API key, account 08531bd241cc); asks in USD, billed to your API key.", "Vernier spend check: Explore on claude-haiku-5-5: about USD 0.20 (0.10 to 0.60), billed to your API key; session so far USD 0.00, af

As expected.

## Not tested

- an API key approved for interactive use (same rule, a unit test covers it)
- the team plan's own session here (its status line runs only in an interactive terminal; it is seeded with the real reading instead)
