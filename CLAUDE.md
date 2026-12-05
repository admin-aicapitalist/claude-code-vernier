# CLAUDE.md

The `vernier` plugin for Claude Code. This repo is public: write everything in it for strangers.

- Never write the founder's name in code, comments, docs, tests or commit messages: say "the
  founder". The one exception is the copyright line in `LICENSE`, which needs the legal name.
- No em dashes. Product name: Vernier API. The two kinds of checks are "code checks" and "model
  checks".
- Standard library only (hooks, status line, MCP server): the plugin runs on whatever `python3` the
  person has.
- Keep `README.md` in step with the code: every `VERNIER_*` setting the hooks read is in its table,
  and the version in `.claude-plugin/plugin.json` matches `.claude-plugin/marketplace.json`.
- Tests: `python3 -m unittest discover tests`.
