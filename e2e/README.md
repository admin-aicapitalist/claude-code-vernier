# End-to-end cases

Each case takes a claim this plugin makes in public (on a Claude Code issue, or in the README) and
checks it with real Claude Code and a real model, so anyone can see how it was tested and what came
out. Reports are in `results/`; a fix is shown by two reports, the version before it (FAIL) and the
version with it (PASS).

How a case runs (`run.py`):

- a throwaway project, `claude -p` with Haiku, the plugin loaded from a folder (`--plugin-dir`);
- the Vernier API is faked (as in `dev/check.py`): the cases test the plugin, not the forecast;
- where the claim needs a person to answer a question, `person.py` answers it, through Claude
  Code's `--permission-prompt-tool`, in the order the case gives;
- the verdict comes from the subagent's own session log (which tool calls ran, which were refused),
  never from what the model says;
- the report gives the date, plugin version and commit, Claude Code version, model, every call with
  the question and answer, and what was not tested.

Run one: `uv run --no-project python e2e/run.py issue_94013` (this checkout), or `--plugin-dir <folder>` for another
version. Needs `claude` logged in; a run costs a few cents of Haiku.

| Case | Issue | Claim | Reports |
|---|---|---|---|
| `issue_94013` | [#94013](https://github.com/anthropics/claude-code/issues/94013) | a background subagent past its tool call limit stays stopped until you approve | [0.7.5: FAIL](results/2026-12-06-issue_94013-0.7.5.md), [0.7.8: PASS](results/2026-12-06-issue_94013-0.7.8.md) |
| `spend_breakdown` | [#26](https://github.com/admin-aicapitalist/claude-code-vernier/issues/26) | spend per agent and per run, each table adding up to the total, from real subagent runs | [0.8.2: FAIL](results/2026-12-10-spend_breakdown-0.8.2.md), [0.9.0: PASS](results/2026-12-10-spend_breakdown-0.9.0.md) |
| (real runs, not `run.py`) | Ponytail 5.4 | a review loop is forecast whole before it starts, checked each round, and asked about past its forecast | [0.10.0: 9 tasks, forecast vs actual](results/2026-12-12-ponytail_loop-0.10.0.md) |
| (real runs, not `run.py`) | [#98362](https://github.com/anthropics/claude-code/issues/98362) | the plugin installs from npm and its hooks run from the npm copy (npm 12 needs `npm_config_allow_remote=all`; no npm, no install) | [0.11.0: npm 9 and 12, none](results/2026-12-12-npm_install-0.11.0.md) |
| (real runs, not `run.py`) | | a finished subagent leaves a run record (numbers only, its forecast attached) that reaches the Vernier API | [0.12.0: PASS](results/2026-12-12-run_records-0.12.0.md) |
