# Run records: 0.12.0

Real runs, not `run.py`. Claude Code 2.1.346 on Linux, the plugin from this branch
(`--plugin-dir`), the Vernier API run locally from its own branch with run records kept in a local
folder, and one `claude -p` on Haiku in an empty project in a temporary folder: "Use the Agent tool
once with subagent_type Explore to find what calc.py defines" (cost USD 0.004).

| Step | Result |
|---|---|
| PreToolUse: estimate | PASS: the forecast (3 steps expected, 2 to 5; USD 0.0023) kept by the call's id |
| SubagentStop: run record | PASS: one record in `outbox.jsonl`, the forecast attached |
| The record against Claude Code's own files | PASS: steps 3, tool calls 2, cache write 8841, cache read 17218, context per step 8513 / 8709 / 8843 (first, max, last as recorded), `background` as the subagent's `requestShape`, `test_run` true (a temporary folder) |
| No text | PASS: the record holds no prompt, description, answer, path or folder name |
| Send | PASS: `vernier_runs.py send` posted it; the API answered 200 and wrote `<tenant>/2026-12-12/<batch>.jsonl`; the outbox emptied |
| Session start with 60 records waiting | PASS: the hook answered in 0.15 s; a detached process sent all 60 in one request |

What it shows: a forecast and the run it was for meet in one record, from real transcripts, and
reach the API's store. Not shown here: a review loop's record (covered by the unit tests), and the
staging bucket (its upload is covered by the API's tests; the first real batch is checked after
the API is deployed).
