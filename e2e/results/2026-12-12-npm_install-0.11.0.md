# npm install: 0.11.0

Real runs, not `run.py`. Claude Code 2.1.346 on Linux, each run in its own empty
`CLAUDE_CONFIG_DIR`, with a marketplace whose entry is
`{"source": "npm", "package": "@aicapitalist/claude-code-vernier"}` (0.11.0 on npm).

| npm on the machine | `claude plugin install` | Result |
|---|---|---|
| npm 9.2.0 | plain | PASS: installed 0.11.0 from npm |
| npm 12.2.3 | plain | FAIL: `EALLOWREMOTE` ([anthropics/claude-code#98362](https://github.com/anthropics/claude-code/issues/98362): Claude Code runs `npm pack <tarball link>`, which npm 12 refuses by default) |
| npm 12.2.3 | `npm_config_allow_remote=all` before the command | PASS: installed 0.11.0 from npm |
| none on PATH | plain | FAIL: "npm exited with an error" (an npm source is fetched with the user's npm client, by design) |

After the npm 9 install, one `claude -p` on Haiku that starts one Explore subagent, against a
fake Vernier API: the plugin's log has the session start and the subagent priced
(`session_start`, then `subagent` on `claude-haiku-5-5`), so the hooks ran from the npm copy.

Both marketplace entries (`vernier` from this repo, `vernier-npm` from npm) install side by side
as the same plugin (`vernier 0.11.0`, the same commands and hooks), so a user who installs both
gets every check twice: the README says to install one.

What follows: the marketplace keeps `vernier` (this repo) as the install everyone can use, and
adds `vernier-npm` for people with npm.
