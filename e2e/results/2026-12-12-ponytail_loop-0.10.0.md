# Review loops (Ponytail task-to-pr): the whole-loop forecast against real runs

Claim: before a `/ponytail-task-to-pr` loop starts, the spend check forecasts the whole loop (the
write turn, then rounds of a review agent and a fix turn), low to high. At each round from the
second it says what has been spent and what is left. It asks when the loop has spent more than its
expected forecast.

Runs: 2026-12-12, real Claude Code (`claude -p`), Ponytail v5.4.0, this plugin's unreleased branch
`loop-forecast` (0.10.0 in its files), Sonnet 5.5 and Haiku 5.5, the real Vernier API. Nine tasks, each one
`/ponytail-task-to-pr` on a GitHub issue of
[ponytail-vernier-example](https://github.com/admin-aicapitalist/ponytail-vernier-example), where
the runs, the forecasts as logged, the measurement and the experiment log are kept.

Not run with the e2e runner here: these runs need GitHub and Ponytail, and they test the forecast
against the real cost, so the API is not faked. The unit tests (`tests/test_loop.py`) cover
detection, the parts sent, the asks and the fan-out sum.

## Result

| Forecast version (commit) | Tasks scored | Inside its low-to-high range | Actual / expected |
|---|---|---|---|
| v1 (68485cc) | 1 (Sonnet) | 0 of 1 | 0.05 |
| v2 (0df2966) | 4 (Sonnet) | 3 of 4 | 0.24, 0.31, 0.42, 0.79 |
| v3 (bd03886) | 4 (2 Haiku, 2 Sonnet) | 4 of 4 | 1.57, 1.68, 1.09, 1.82 |

Each version is scored only on tasks that started after it was committed. The range is wide (v3:
high is 14x to 17x low) and not calibrated, so the ratios matter more: v3 is low on all 4 tasks
(within 2x, a bar chosen after the results), v2 high on all 4. The two Haiku tasks borrowed part
sizes from Sonnet loops. v3's test set was changed after the Haiku results (#19 and #20 replaced
four issues that waited on an unmerged PR); the example repo's README and experiment log state this
and every other deviation. The asks: in two v3 runs
(Haiku #16, Sonnet #20) the loop passed its expected forecast before round 3, and the check asked
before the round's review agent started.

Found by these runs and fixed on the branch: Ponytail's reviewers run in the background, so their
findings are read from the reviewer's own log (3c19de0); findings written as "Must fix 0, Should
fix 1" are read (e6afcb4); a long-context request is priced at its tier (3b0b2d9).

Not tested here: several loops at once (unit tests only); a reviewer in the foreground; tasks
larger than a small module; a plan's window share learned live (`claude -p` has no status line, so
the rate was given).
