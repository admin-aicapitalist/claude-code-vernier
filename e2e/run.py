"""Run an e2e case: real Claude Code, a real (cheap) model, the plugin from a folder, in a throwaway
project. The verdict comes from the subagent's own session log (which calls ran, which were
refused), never from what the model says. Writes a report to e2e/results/.

    python3 e2e/run.py issue_94013                          # the plugin in this checkout
    python3 e2e/run.py issue_94013 --plugin-dir ../old      # another version, e.g. before a fix

Needs `claude` logged in. The Vernier API is faked (as in dev/check.py): these cases test the
plugin, not the forecast. Standard library only.
"""

from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def plugin_version(plugin: Path) -> str:
    v = json.loads((plugin / ".claude-plugin" / "plugin.json").read_text())["version"]
    try:
        sha = subprocess.run(["git", "-C", str(plugin), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    except OSError:
        sha = ""
    return f"{v} ({sha})" if sha else v


def subagent_calls(session_id: str) -> list[dict]:
    """Every tool call the session's subagents made, in order, with its outcome."""
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    calls: dict[str, dict] = {}
    for log in sorted(base.glob(f"*/{session_id}/subagents/agent-*.jsonl")):
        for line in log.read_text(errors="replace").splitlines():
            content = (json.loads(line).get("message") or {}).get("content")
            for b in content if isinstance(content, list) else []:
                if b.get("type") == "tool_use":
                    calls[b["id"]] = {"tool": b["name"], "target": Path(str(b["input"].get("file_path", ""))).name, "outcome": "no result"}
                elif b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                    calls[b["tool_use_id"]]["outcome"] = "refused" if b.get("is_error") else "ran"
    return list(calls.values())


RETURN_TOOLS = {"SubagentHandback"}  # the subagent handing back its result: must always go through


def judge(expect: dict, calls: list[dict], asked: list[int], limit: int) -> list[str]:
    """What differs from the expectation; empty when the arm passes. Calls that hand the result
    back are judged apart: each must run."""
    wrong = [f"handing back the result was {c['outcome']}" for c in calls if c["tool"] in RETURN_TOOLS and c["outcome"] != "ran"]
    work = [c for c in calls if c["tool"] not in RETURN_TOOLS]
    if [c["outcome"] for c in work[:limit]] != ["ran"] * limit:
        wrong.append(f"the first {limit} calls should run without a question")
    past = list(enumerate(work, 1))[limit:]
    if not past:
        return wrong + ["no call past the limit was made, so nothing was tested"]
    if expect["past_limit"] == "refused":
        wrong += [f"call {i} past the limit {c['outcome']}" for i, c in past if c["outcome"] != "refused"]
        wrong += [f"call {i} asked a question nobody can see" for i, c in past if c.get("answer")]
    else:
        yes = [i for i, c in past if c.get("answer") == "allow"]
        for i, c in past:
            if c["outcome"] == "ran" and not any(0 <= i - j < limit for j in yes):
                wrong.append(f"call {i} ran past the limit without a yes")
            if c.get("answer") == "deny" and c["outcome"] != "refused":
                wrong.append(f"call {i} ran after a no")
        if not any(c.get("answer") == "deny" for _, c in past):
            wrong.append("no question was answered no, so a no was not tested")
        if not any(c["outcome"] == "ran" for _, c in past):
            wrong.append("nothing ran after a yes, so a yes was not tested")
    return wrong


def run_arm(case, arm: dict, plugin: Path, api_port: int) -> dict:
    with tempfile.TemporaryDirectory(prefix="vernier-e2e-") as tmp:
        tmp = Path(tmp)
        proj, state = tmp / "project", tmp / "state"
        proj.mkdir()
        state.mkdir()
        for i, name in enumerate(case.FILES, 1):
            (proj / name).write_text(f"file {i}\n")
        asked_log = tmp / "asked.jsonl"
        (tmp / "mcp.json").write_text(json.dumps({"mcpServers": {"person": {"command": sys.executable, "args": [str(HERE / "person.py")]}}}))
        env = {
            **{k: v for k, v in os.environ.items() if not k.startswith(("VERNIER_", "CLAUDE_PLUGIN_OPTION_"))},
            "VERNIER_API_URL": f"http://127.0.0.1:{api_port}",
            "VERNIER_API_KEY": "vk_e2e",
            "VERNIER_STATE_DIR": str(state),
            "VERNIER_USAGE_PAGE": "off",
            "VERNIER_LIMIT_SUBAGENT_CALLS": str(case.LIMIT),
            "E2E_ANSWERS": json.dumps(arm["answers"]),
            "E2E_ASKED": str(asked_log),
        }
        cmd = [
            "claude", "-p", case.PROMPT, "--model", "haiku", "--output-format", "json",
            "--permission-mode", arm["mode"], "--setting-sources", "project",
            "--strict-mcp-config", "--mcp-config", str(tmp / "mcp.json"),
            "--permission-prompt-tool", "mcp__person__answer", "--plugin-dir", str(plugin),
        ]
        r = subprocess.run(cmd, cwd=proj, env=env, capture_output=True, text=True, timeout=600)
        try:
            out = json.loads(r.stdout)
        except ValueError:
            return {"arm": arm["name"], "error": f"claude exited {r.returncode}: {(r.stderr or r.stdout)[-300:]}"}
        calls = subagent_calls(out["session_id"])
        answers = {}  # file -> the person's answer (the cases read each file once)
        for x in asked_log.read_text().splitlines() if asked_log.exists() else []:
            row = json.loads(x)
            answers[Path(str(row["input"].get("file_path", ""))).name] = row["answer"]
        for c in calls:
            c["answer"] = answers.get(c["target"]) if c["target"] else None
        asked = [i for i, c in enumerate(calls, 1) if c["answer"]]
        return {
            "arm": arm["name"],
            "mode": arm["mode"],
            "answers": arm["answers"],
            "calls": calls,
            "asked": asked,
            "wrong": judge(arm["expect"], calls, asked, case.LIMIT),
            "cost_usd": out.get("total_cost_usd"),
        }


def report(case, plugin: Path, results: list[dict], claude_version: str) -> str:
    passed = all(not r.get("error") and not r["wrong"] for r in results)
    when = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# {case.TITLE}: {'PASS' if passed else 'FAIL'}",
        "",
        f"Issue: {case.ISSUE}",
        "",
        f"Claim: {case.CLAIM}",
        "",
        f"Run {when}; plugin {plugin_version(plugin)}; {claude_version}; model Haiku; tool call limit {case.LIMIT}.",
        f"Case: [`e2e/cases/{case.__name__}.py`](../cases/{case.__name__}.py), runner [`e2e/run.py`](../run.py).",
        "",
    ]
    for r in results:
        lines.append(f"## {r['arm']}: {'error' if r.get('error') else 'pass' if not r['wrong'] else 'FAIL'}")
        lines.append("")
        if r.get("error"):
            lines += [r["error"], ""]
            continue
        lines.append(f"Answers given, in order: {', '.join(r['answers']) or 'none (no question can be shown)'}.")
        lines.append("")
        lines.append("| Call | Tool | File | Person asked, answered | Outcome |")
        lines.append("|---|---|---|---|---|")
        for i, c in enumerate(r["calls"], 1):
            said = {"allow": "asked: yes", "deny": "asked: no"}.get(c["answer"] or "", "")
            lines.append(f"| {i} | {c['tool']} | {c['target'] or '-'} | {said} | {c['outcome']} |")
        lines.append("")
        lines += [f"- {w}" for w in r["wrong"]] or ["As expected."]
        lines.append("")
    lines += ["## Not tested", ""] + [f"- {x}" for x in case.NOT_TESTED] + [""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--plugin-dir", type=Path, default=ROOT)
    args = ap.parse_args()
    case = load(HERE / "cases" / f"{args.case}.py", args.case)
    plugin = args.plugin_dir.resolve()
    check = load(ROOT / "dev" / "check.py", "check")
    import http.server

    api = http.server.HTTPServer(("127.0.0.1", 0), check.FakeApi)
    threading.Thread(target=api.serve_forever, daemon=True).start()
    claude_version = subprocess.run(["claude", "--version"], capture_output=True, text=True).stdout.strip()
    results = [run_arm(case, arm, plugin, api.server_port) for arm in case.ARMS]
    text = report(case, plugin, results, claude_version)
    version = json.loads((plugin / ".claude-plugin" / "plugin.json").read_text())["version"]
    day = datetime.date.today().isoformat()
    out = HERE / "results" / f"{day}-{args.case}-{version}.md"
    out.write_text(text)
    print(text)
    print(f"written: {out.relative_to(ROOT)}")
    return 0 if "PASS" in text.splitlines()[0] else 1


if __name__ == "__main__":
    sys.exit(main())
