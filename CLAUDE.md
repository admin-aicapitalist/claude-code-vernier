# CLAUDE.md

The `vernier` plugin for Claude Code. This repo is public: write everything in it for strangers.

- Never write the founder's name in code, comments, docs, tests or commit messages: say "the
  founder". The one exception is the copyright line in `LICENSE`, which needs the legal name.
- No em dashes. Product name: Vernier API. In code the two kinds of checks are "code checks" and
  "model checks"; in anything a user reads they are "code evals" and "model evals".
- Public words (the Dec 14 glossary): what a user or buyer reads speaks offense, not the safety
  budget. check -> eval (live eval or inline eval when it runs before an action), check pack or
  verifier -> eval suite, verdict -> reading, BLOCK / ALLOW / ESCALATE / ABSTAIN -> HOLD / GO /
  ASK / NO READING, stop -> hold, caught -> held before it ran, false alarm -> needless hold, rule
  or policy -> spec, approval -> sign-off, shadow / enforce -> dry run / live, spend cap or budget
  -> burn plan, confidence bounds -> tolerance, the audit -> Autopilot Readiness Report. Kept as
  they are: guard, forecast, warning, monitor, datasheet. No car metaphors. Wire names never
  change (API paths, verdict values, pack ids, field names, MCP tool names, `mode` values): a new
  name comes as an alias next to the old one. Numbers and status labels stay exactly as measured.
- Dev commands (checks, tests, e2e, release) run through uv: `uv run --no-project python ...`. What
  Claude Code runs on a user's machine (`hooks/hooks.json`, `.mcp.json`) stays `python3`: users may
  not have uv.
- Standard library only (hooks, status line, MCP server): the plugin runs on whatever `python3` the
  person has, down to Python 3.9 (macOS's own `python3`): every module starts with
  `from __future__ import annotations`, and no syntax newer than 3.9.
- Keep `README.md` in step with the code: every `VERNIER_*` setting the hooks read is in its table,
  and the version in `.claude-plugin/plugin.json` matches `.claude-plugin/marketplace.json`.
- Before every push (and so every pull request): `uv run --no-project python dev/check.py`. It runs the unit tests,
  runs each script Claude Code calls (the hook on every event, the status line, the MCP server)
  against a fake API, checks that every `v.<name>` they call exists, and the repo rules. The
  pre-push hook runs it; turn the hook on once per clone with `git config core.hooksPath .githooks`.
  Never push past a failure.
- Public claims get an e2e case. When a reply on an issue (or a README line) says the plugin does
  something, `e2e/cases/` has a case for it, run with real Claude Code (`uv run --no-project python e2e/run.py
  <case>`), and the reply links its report in `e2e/results/`. Run it on the version before the fix
  too: the pair is the proof. Say what was not tested.
