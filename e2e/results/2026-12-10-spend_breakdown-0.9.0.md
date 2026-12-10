# Spend per agent and per run, from real subagent runs: PASS

Issue: https://github.com/admin-aicapitalist/claude-code-vernier/issues/26

Claim: The report lists spend per agent (the main thread and each subagent type) and per run (a session, a claude -p job, a background task), and each table adds up to the same total.

Run 2026-12-10 08:35 UTC; plugin 0.9.0 (076249b); 2.1.339 (Claude Code); model Haiku; machine: this one.
Case: [`e2e/cases/spend_breakdown.py`](../cases/spend_breakdown.py), runner [`e2e/run.py`](../run.py).

## run 1: claude -p, waits for an Explore subagent: pass

Session `f9cb8053-b82f-4776-ad8f-19f038358768`; subagents the model started: Explore (background).

Claude Code's own cost for the run: USD 0.0035; the report's rows for it: USD 0.0035.

The model's answer: `main()` is defined in `app.py` at line 1 and returns `42`.

## run 2: claude -p, a general-purpose subagent in the background: pass

Session `12db4300-51cb-4591-a404-c6ea3b5cda0f`; subagents the model started: general-purpose (background).

Claude Code's own cost for the run: USD 0.0028; the report's rows for it: USD 0.0028.

The model's answer: The build tool named in notes.md is make.

## the report: pass

Prices: Vernier API. The tool's text, as `/vernier:spend` shows it:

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

Every table adds up to the total; each run and each subagent type has its row.

`claude -p "/vernier:spend today"` on the same transcripts, as a person sees it:

````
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

The `main` agent cost the most, at $0.0044 (70%), and the single costliest run was `f9cb8053` at $0.0025. The flag line reports no spike today, so no agent or run is running at 2x its usual spend.
````

## Not tested

- the same-day flag on real history (it needs 3 earlier days; the unit tests cover it)
- the share of the five-hour window (needs a learned rate on a real plan account)
- an interactive session (both runs are claude -p; interactive sessions are read the same way)
