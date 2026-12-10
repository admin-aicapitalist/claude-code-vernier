# Spend per agent and per run, from real subagent runs: FAIL

Issue: https://github.com/admin-aicapitalist/claude-code-vernier/issues/26

Claim: The report lists spend per agent (the main thread and each subagent type) and per run (a session, a claude -p job, a background task), and each table adds up to the same total.

Run 2026-12-10 08:34 UTC; plugin 0.8.2 (2fd6043); 2.1.339 (Claude Code); model Haiku; machine: this one.
Case: [`e2e/cases/spend_breakdown.py`](../cases/spend_breakdown.py), runner [`e2e/run.py`](../run.py).

## run 1: claude -p, waits for an Explore subagent: pass

Session `b1ca1318-74e8-4373-adf2-6fefbe1451ad`; subagents the model started: Explore (background).

Claude Code's own cost for the run: USD 0.0033; the report's rows for it: tokens only (no prices).

The model's answer: `main()` is defined in `/tmp/vernier-e2e-cr27hg6z/project/app.py:1` and returns `42`.

## run 2: claude -p, a general-purpose subagent in the background: pass

Session `26813d17-eefc-44c0-a845-1450f1e85bb5`; subagents the model started: general-purpose (background).

Claude Code's own cost for the run: USD 0.0030; the report's rows for it: tokens only (no prices).

The model's answer: Build tool: make (notes.md line 3: "The build uses make.").

## the report: error

the plugin gave no report: {"code": -32602, "message": "no such tool"}. `/vernier:spend today` answered: Today's spend is about **$18.37 at list prices**, based on the local transcript records. The `/vernier:spend` command isn't installed in this session, so I read the files directly instead.

- **Opus 5.5:** 41 messages. About 80.8k output tokens, 119.8k cache-read, and 3.34M cache-write tokens. This accounts for nearly all of it, about $18.36.
- **Haiku 5.5:** 2 messages, under $0.01.
- **Plan wind

## Not tested

- the same-day flag on real history (it needs 3 earlier days; the unit tests cover it)
- the share of the five-hour window (needs a learned rate on a real plan account)
- an interactive session (both runs are claude -p; interactive sessions are read the same way)
