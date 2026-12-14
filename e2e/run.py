"""Run an e2e case: real Claude Code, a real (cheap) model, the plugin from a folder, in a throwaway
project. The verdict comes from the subagent's own session log (which calls ran, which were
refused), never from what the model says. Writes a report to e2e/results/.

    uv run --no-project python e2e/run.py issue_94013                          # the plugin in this checkout
    uv run --no-project python e2e/run.py issue_94013 --plugin-dir ../old      # another version, e.g. before a fix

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
import time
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
            "VERNIER_STATE_DIR": str(state), "VERNIER_SEND_RUNS": "off",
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


def run_account_arm(case, arm: dict, plugin: Path, api_port: int, state: Path) -> dict:
    """One session in one account configuration: it starts one subagent, and the plugin's own log
    says which account and billing it counted the session under, and what it told the session.
    Arms of a case share one state folder, as sessions on one computer do."""
    with tempfile.TemporaryDirectory(prefix="vernier-e2e-") as tmp:
        proj = Path(tmp)
        (proj / "a.txt").write_text("hello\n")
        env = {k: x for k, x in os.environ.items() if not k.startswith(("VERNIER_", "CLAUDE_PLUGIN_OPTION_"))}
        for k in arm.get("unset", []):
            env.pop(k, None)
        env.update({
            "VERNIER_API_URL": f"http://127.0.0.1:{api_port}", "VERNIER_API_KEY": "vk_e2e",
            "VERNIER_STATE_DIR": str(state), "VERNIER_USAGE_PAGE": "off", "VERNIER_SEND_RUNS": "off", **arm.get("env", {}),
        })
        before = (state / "log.jsonl").read_text().count("\n") if (state / "log.jsonl").exists() else 0
        cmd = ["claude", "-p", case.PROMPT, "--model", "haiku", "--output-format", "json", "--permission-mode", "bypassPermissions",
               "--setting-sources", "project", "--strict-mcp-config", "--plugin-dir", str(plugin)]
        r = subprocess.run(cmd, cwd=proj, env=env, capture_output=True, text=True, timeout=600)
        try:
            out = json.loads(r.stdout)
        except ValueError:
            return {"arm": arm["name"], "error": f"claude exited {r.returncode}: {(r.stderr or r.stdout)[-300:]}"}
        rows = [json.loads(x) for x in (state / "log.jsonl").read_text().splitlines()[before:]] if (state / "log.jsonl").exists() else []
        mine = [x for x in rows if x.get("session_id") == out.get("session_id")]
        said = json.dumps(subagent_messages(out.get("session_id"), proj))
        got = {"billing": next((x.get("billing") for x in mine), None), "account": next((x.get("account") for x in mine), None),
               "subagent_logged": any(x.get("event") == "subagent" for x in mine)}
        exp = arm["expect"]
        wrong = [f"{k} {got[k]!r}, expected {exp[k]!r}" for k in ("billing", "account") if k in exp and got[k] != exp[k]]
        wrong += [f"the session was not told {m!r}" for m in exp.get("told", []) if m not in said]
        wrong += [f"the session was told {m!r}" for m in exp.get("not_told", []) if m in said]
        if not got["subagent_logged"]:
            wrong.append("no subagent start was checked, so nothing was tested")
        return {"arm": arm["name"], "got": got, "told": said[:400], "wrong": wrong, "cost_usd": out.get("total_cost_usd"), "billed_as": out.get("total_cost_usd")}


def mcp_call(plugin: Path, env: dict, name: str, args: dict) -> dict:
    """One tool call to the plugin's MCP server, over stdio as Claude Code makes it."""
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": name, "arguments": args}},
    ]
    r = subprocess.run([sys.executable, str(plugin / "mcp" / "vernier_mcp.py")], input="".join(json.dumps(m) + "\n" for m in msgs),
                       env=env, capture_output=True, text=True, timeout=120)
    out = [json.loads(x) for x in r.stdout.splitlines() if x.strip()]
    res = next((o for o in out if o.get("id") == 2), {})
    return res.get("result") or {"isError": True, "content": [{"text": json.dumps(res.get("error") or r.stderr[-300:])}]}


def run_spend(case, plugin: Path, api_port: int) -> list[dict]:
    """The case's runs with real Claude Code, then the plugin's report on their transcripts only
    (copied to a folder of their own), with the Vernier API's real prices when VERNIER_E2E_PRICES_KEY
    is set (only the price list is fetched), else tokens only."""
    import shutil

    projects = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    results: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="vernier-e2e-") as tmp:
        tmp = Path(tmp)
        proj, state, copied = tmp / "project", tmp / "state", tmp / "history"
        proj.mkdir()
        state.mkdir()
        for name, body in case.FILES.items():
            (proj / name).write_text(body)
        env = {k: x for k, x in os.environ.items() if not k.startswith(("VERNIER_", "CLAUDE_PLUGIN_OPTION_"))}
        env.update({"VERNIER_API_URL": f"http://127.0.0.1:{api_port}", "VERNIER_API_KEY": "vk_e2e", "VERNIER_STATE_DIR": str(state), "VERNIER_SEND_RUNS": "off",
                    "VERNIER_USAGE_PAGE": "off", "VERNIER_MODE": "shadow"})
        for run in case.RUNS:
            cmd = ["claude", "-p", run["prompt"], "--model", "haiku", "--output-format", "json", "--permission-mode", "bypassPermissions",
                   "--setting-sources", "project", "--strict-mcp-config", "--plugin-dir", str(plugin)]
            r = subprocess.run(cmd, cwd=proj, env=env, capture_output=True, text=True, timeout=900)
            try:
                out = json.loads(r.stdout)
            except ValueError:
                results.append({"arm": run["name"], "error": f"claude exited {r.returncode}: {(r.stderr or r.stdout)[-300:]}"})
                continue
            sid = out["session_id"]
            time.sleep(3)  # the last lines of a background subagent's log
            for main in projects.glob(f"*/{sid}.jsonl"):
                dest = copied / main.parent.name
                dest.mkdir(parents=True, exist_ok=True)
                shutil.copy2(main, dest / main.name)
                if (main.parent / sid).is_dir():
                    shutil.copytree(main.parent / sid, dest / sid, dirs_exist_ok=True)
            metas = [json.loads(p.read_text()) for p in copied.glob(f"*/{sid}/subagents/*.meta.json")]
            results.append({"arm": run["name"], "session": sid, "cost_usd": out.get("total_cost_usd") or 0.0, "answer": str(out.get("result", ""))[:200],
                            "subagents": [(m.get("agentType"), m.get("requestShape") == "background") for m in metas], "run": run})
        prices_key = os.environ.get("VERNIER_E2E_PRICES_KEY", "")
        rep_env = {**env, "VERNIER_HISTORY_DIR": str(copied), "VERNIER_STATE_DIR": str(tmp / "report-state")}
        if prices_key:
            rep_env.update({"VERNIER_API_URL": os.environ.get("VERNIER_E2E_PRICES_URL", "https://api.aicapitalist.net"), "VERNIER_API_KEY": prices_key})
        else:
            rep_env.update({"VERNIER_API_KEY": ""})
        data = mcp_call(plugin, rep_env, "vernier_spend_breakdown", {"period": "today", "format": "json"})
        text = mcp_call(plugin, rep_env, "vernier_spend_breakdown", {"period": "today"})
        # what a person sees: the slash command in a real session, on the same transcripts
        cmd = ["claude", "-p", "/vernier:spend today", "--model", "haiku", "--output-format", "json", "--permission-mode", "bypassPermissions",
               "--setting-sources", "project", "--plugin-dir", str(plugin)]
        slash_env = {**rep_env, "CLAUDE_PLUGIN_OPTION_API_KEY": rep_env["VERNIER_API_KEY"], "CLAUDE_PLUGIN_OPTION_API_URL": rep_env["VERNIER_API_URL"]}
        r = subprocess.run(cmd, cwd=proj, env=slash_env, capture_output=True, text=True, timeout=600)
        try:
            slash = str(json.loads(r.stdout).get("result", ""))
        except ValueError:
            slash = f"(claude exited {r.returncode}: {(r.stderr or r.stdout)[-300:]})"
    for res in results:
        res.setdefault("wrong", [])
    if data.get("isError"):
        why = data["content"][0]["text"][:300]
        return results + [{"arm": "the report", "error": f"the plugin gave no report: {why}. `/vernier:spend today` answered: {slash[:400]}"}]
    b = json.loads(data["content"][0]["text"])
    report_text = json.loads(text["content"][0]["text"])["text"] if not text.get("isError") else text["content"][0]["text"]
    wrong: list[str] = []
    total = b["total"]
    for table in ("by_agent", "by_run", "by_model"):
        for k in ("tokens_in", "tokens_cached", "tokens_out"):
            if sum(x[k] for x in b[table]) != total[k]:
                wrong.append(f"{table} {k} does not add up to the total")
        if total["usd"] is not None and abs(sum(x["usd"] for x in b[table]) - total["usd"]) > 1e-6 * len(b[table]):
            wrong.append(f"{table} USD does not add up to the total")
    agents = {x["name"] for x in b["by_agent"]}
    for res in results:
        if res.get("error"):
            continue
        run = res["run"]
        if run["expect_agent"] not in [a for a, _ in res["subagents"]]:
            wrong.append(f"{res['arm']}: the model started no {run['expect_agent']} subagent, so it was not tested")
        elif run["expect_agent"] not in agents:
            wrong.append(f"{res['arm']}: no {run['expect_agent']} row in the report")
        mine = [x for x in b["by_run"] if x["name"].startswith(res["session"][:8])]
        if not mine:
            wrong.append(f"{res['arm']}: no row for the run")
        if run.get("expect_background") and not any(x["kind"] == "background" for x in mine):
            wrong.append(f"{res['arm']}: the background subagent is not a run of its own")
        res["report_usd"] = round(sum(x["usd"] or 0 for x in mine), 4) if total["usd"] is not None else None
        res["wrong"] = []
    return results + [{"arm": "the report", "wrong": wrong, "report": report_text, "slash": slash, "prices": b["prices"]}]


def subagent_messages(session_id: str | None, proj: Path) -> list[str]:
    """What the plugin's hook said in the session (its messages are recorded in the session log)."""
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    out = []
    for log in base.glob(f"*/{session_id}.jsonl"):
        for line in log.read_text(errors="replace").splitlines():
            if "Vernier spend check" in line or "Vernier forecast" in line:
                for m in __import__("re").findall(r"Vernier (?:spend check|forecast)[^\"]*", line):
                    out.append(m)
    return out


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
        f"Run {when}; plugin {plugin_version(plugin)}; {claude_version}; model Haiku"
        + (f"; tool call limit {case.LIMIT}." if hasattr(case, "LIMIT") else f"; machine: {getattr(case, 'MACHINE', 'this one')}."),
        f"Case: [`e2e/cases/{case.__name__}.py`](../cases/{case.__name__}.py), runner [`e2e/run.py`](../run.py).",
        "",
    ]
    for r in results:
        lines.append(f"## {r['arm']}: {'error' if r.get('error') else 'pass' if not r['wrong'] else 'FAIL'}")
        lines.append("")
        if r.get("error"):
            lines += [r["error"], ""]
            continue
        if "session" in r:  # a spend run
            subs = ", ".join(f"{a}{' (background)' if bg else ''}" for a, bg in r["subagents"]) or "none"
            lines.append(f"Session `{r['session']}`; subagents the model started: {subs}.")
            lines.append("")
            usd = r.get("report_usd")
            lines.append(f"Claude Code's own cost for the run: USD {r['cost_usd']:.4f}; the report's rows for it: "
                         + (f"USD {usd:.4f}." if usd is not None else "tokens only (no prices)."))
            lines.append("")
            lines.append(f"The model's answer: {r['answer']}")
            lines.append("")
            continue
        if "report" in r:  # the spend report
            lines.append(f"Prices: {r['prices']}. The tool's text, as `/vernier:spend` shows it:")
            lines += ["", "```", r["report"], "```", ""]
            lines += [f"- {w}" for w in r["wrong"]] or ["Every table adds up to the total; each run and each subagent type has its row."]
            lines += ["", "`claude -p \"/vernier:spend today\"` on the same transcripts, as a person sees it:", "", "````", r["slash"], "````", ""]
            continue
        if "got" in r:  # an account arm
            lines.append(f"Counted under: billing `{r['got']['billing']}`, account `{r['got']['account']}`.")
            lines.append("")
            lines.append(f"What the plugin told the session: {r['told'] or '(nothing)'}")
            lines.append("")
            lines += [f"- {w}" for w in r["wrong"]] or ["As expected."]
            lines.append("")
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
    if getattr(case, "KIND", "") == "accounts":
        with tempfile.TemporaryDirectory(prefix="vernier-e2e-state-") as state:
            for seed in getattr(case, "SEED", []):  # what other sessions on this computer saved first
                env = {k: x for k, x in os.environ.items() if not k.startswith("VERNIER_")}
                env.update({"VERNIER_STATE_DIR": state, "VERNIER_USAGE_PAGE": "off", "VERNIER_SEND_RUNS": "off", **seed.get("env", {})})
                status = {**seed["status"], "rate_limits": {k: {**w, "resets_at": time.time() + w.pop("resets_in_s")} for k, w in json.loads(json.dumps(seed["status"]["rate_limits"])).items()}}
                subprocess.run([sys.executable, str(plugin / "statusline" / "vernier_statusline.py")], input=json.dumps(status), env=env, capture_output=True, text=True, timeout=30)
            results = [run_account_arm(case, arm, plugin, api.server_port, Path(state)) for arm in case.ARMS]
    elif getattr(case, "KIND", "") == "spend":
        results = run_spend(case, plugin, api.server_port)
    else:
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
