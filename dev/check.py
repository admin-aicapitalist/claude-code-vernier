"""Everything that must hold before a push: run `uv run --no-project python dev/check.py` (the pre-push hook does).

1. The unit tests.
2. Every script Claude Code runs starts and answers, as Claude Code calls it: the hook on each event
   it is registered for, the status line, the MCP server. A broken check must never stop a tool or
   blank the status line, so each must exit 0 and print what Claude Code expects.
3. Every `v.<name>` the scripts call exists in `vernier_spend` (a name removed from the module but
   still called elsewhere blanked the status line in 0.7.0).
4. The version in plugin.json matches marketplace.json; every VERNIER_* setting read is in the
   README; no em dashes.

Standard library only. Exit code 0 when everything holds.
"""

from __future__ import annotations

import ast
import http.server
import threading
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = "@aicapitalist/claude-code-vernier"
SCRIPTS = [ROOT / "hooks" / "vernier_hook.py", ROOT / "statusline" / "vernier_statusline.py", ROOT / "mcp" / "vernier_mcp.py"]
FAILED: list[str] = []


def check(ok: bool, what: str) -> None:
    print(("ok    " if ok else "FAIL  ") + what)
    if not ok:
        FAILED.append(what)


def run(script: Path, payload: str, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script)], input=payload, capture_output=True, text=True, env=env, timeout=30)


def unit_tests() -> None:
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "tests"], cwd=ROOT, capture_output=True, text=True)
    check(r.returncode == 0, "unit tests" + ("" if r.returncode == 0 else "\n" + r.stderr[-2000:]))


class FakeApi(http.server.BaseHTTPRequestHandler):
    """POST /v1/spend/estimate with the answer's shape: what the hook reads from the real API."""

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        usd = {"low": 0.1, "expected": 0.2, "high": 0.6}
        parts = [{"name": p["name"], "model": p["model"], "priced": True, "usd": usd, "steps": {"low": 3, "expected": 6, "high": 11}} for p in body["parts"]]
        window = {"usd_per_pct": 0.4, "sessions": 2, "source": "learned", "points": {k: x / 0.4 for k, x in usd.items()}}
        out = json.dumps({"unit": "USD", "usd": usd, "parts": parts, "window": window}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


def entry_points() -> None:
    api = http.server.HTTPServer(("127.0.0.1", 0), FakeApi)
    threading.Thread(target=api.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as tmp:
        env = {
            **{k: v for k, v in os.environ.items() if not k.startswith(("VERNIER_", "CLAUDE_PLUGIN_OPTION_"))},
            "VERNIER_STATE_DIR": tmp,
            "CLAUDE_CONFIG_DIR": tmp + "/cc",
            "VERNIER_API_URL": f"http://127.0.0.1:{api.server_port}",
            "VERNIER_API_KEY": "vk_check",
            "VERNIER_API_TIMEOUT_S": "1",
            "VERNIER_USAGE_PAGE": "off",  # no background `claude -p /usage` from the checks
            "VERNIER_SEND_RUNS": "off",  # the checks' runs are not run records
        }
        status = {
            "session_id": "s1",
            "model": {"id": "claude-opus-5-5", "display_name": "Opus"},
            "cost": {"total_cost_usd": 1.0},
            "rate_limits": {"five_hour": {"used_percentage": 12, "resets_at": 2_000_000_000}, "seven_day": {"used_percentage": 30, "resets_at": 2_000_100_000}},
        }
        r = run(SCRIPTS[1], json.dumps(status), env)
        check(r.returncode == 0 and "5h 12%" in r.stdout, f"status line prints ({r.stdout.strip() or r.stderr.strip()[-200:]})")
        events = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]
        inputs = {
            "SessionStart": {"hook_event_name": "SessionStart", "session_id": "s1"},
            "PreToolUse": {"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Agent", "prompt_id": "p1", "tool_input": {"subagent_type": "Explore", "prompt": "medium: look around"}},
            "SubagentStop": {"hook_event_name": "SubagentStop", "session_id": "s1", "agent_type": "Explore"},
            "UserPromptSubmit": {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "cwd": tmp, "prompt": "/ponytail-task-to-pr add a todo list"},
            "Stop": {"hook_event_name": "Stop", "session_id": "s1"},
        }
        for event in events:
            r = run(SCRIPTS[0], json.dumps(inputs[event]), env)
            out = r.stdout.strip()
            try:
                parsed = json.loads(out) if out else None
            except ValueError:
                parsed = "not json"
            check(r.returncode == 0 and parsed != "not json" and "skipped (" not in out, f"hook on {event} ({out[:120] or 'no output'})")
        down = {**env, "VERNIER_API_URL": "http://127.0.0.1:9"}  # nothing listens there
        r = run(SCRIPTS[0], json.dumps(inputs["PreToolUse"]), down)
        check(r.returncode == 0 and "skipped (URLError)" in r.stdout, "the API down: the check fails open")
        inside = {**inputs["PreToolUse"], "tool_name": "Read", "tool_input": {"file_path": "a"}, "agent_id": "a1", "agent_type": "Explore"}
        r = run(SCRIPTS[0], json.dumps(inside), env)
        check(r.returncode == 0 and "skipped (" not in r.stdout, "hook on a tool call inside a subagent")
        init = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n"
        r = run(SCRIPTS[2], init, env)
        check(r.returncode == 0 and '"id": 1' in r.stdout.replace('"id":1', '"id": 1'), "MCP server answers initialize")


def accounts_matrix() -> None:
    """Several accounts on one computer, one state folder, the real scripts as Claude Code runs
    them: what a session on one account learns must never be shown in a session on another
    (docs/accounts.md). The terminal's account has its week used up; each other configuration
    starts a subagent and must get its own account's answer."""
    import time

    api = http.server.HTTPServer(("127.0.0.1", 0), FakeApi)
    threading.Thread(target=api.serve_forever, daemon=True).start()
    key = "sk-ant-api03-" + "x" * 40 + "MADEUPKEYTAIL0000000"  # made up; only its last 20 characters matter
    with tempfile.TemporaryDirectory() as tmp:
        cc = Path(tmp) / "cc"
        cc.mkdir()
        (cc / ".claude.json").write_text(json.dumps({
            "oauthAccount": {"accountUuid": "team-account", "organizationType": "claude_team"},
            "customApiKeyResponses": {"rejected": [key[-20:]], "approved": []},
        }))
        base = {k: x for k, x in os.environ.items() if not k.startswith(("VERNIER_", "CLAUDE_PLUGIN_OPTION_", "CLAUDE_CODE_", "ANTHROPIC_"))}
        base.update({"VERNIER_STATE_DIR": tmp, "CLAUDE_CONFIG_DIR": str(cc), "VERNIER_API_URL": f"http://127.0.0.1:{api.server_port}",
                     "VERNIER_API_KEY": "vk_check", "VERNIER_API_TIMEOUT_S": "1", "VERNIER_USAGE_PAGE": "off", "VERNIER_SEND_RUNS": "off"})
        terminal = {**base, "CLAUDE_CODE_ENTRYPOINT": "cli", "ANTHROPIC_API_KEY": key}  # key rejected: on the plan
        status = {"session_id": "team-1", "model": {"id": "claude-opus-5-5", "display_name": "Opus"}, "cost": {"total_cost_usd": 5.0},
                  "rate_limits": {"five_hour": {"used_percentage": 0, "resets_at": time.time() + 3600},
                                  "seven_day": {"used_percentage": 100, "resets_at": time.time() + 86400}}}
        r = run(SCRIPTS[1], json.dumps(status), terminal)
        check("plan team" in r.stdout and "7d 100%" in r.stdout, f"accounts: the terminal on the team plan, key rejected ({r.stdout.strip()})")

        def start_subagent(env: dict, session: str) -> str:
            inp = {"hook_event_name": "PreToolUse", "session_id": session, "tool_name": "Agent", "prompt_id": "p1",
                   "tool_input": {"subagent_type": "Explore", "prompt": "medium: look around"}}
            return run(SCRIPTS[0], json.dumps(inp), env).stdout

        cases = [
            ("a second terminal session on the team login", {**terminal}, "team-2", ["used up"], []),
            ("Desktop on the team account", {**base, "CLAUDE_CODE_ENTRYPOINT": "claude-desktop", "CLAUDE_CODE_ACCOUNT_UUID": "team-account"}, "d-team", ["used up"], []),
            ("Desktop on a personal account", {**base, "CLAUDE_CODE_ENTRYPOINT": "claude-desktop", "CLAUDE_CODE_ACCOUNT_UUID": "personal-account"}, "d-personal", ["not visible here"], ["used up", "% of your"]),
            ("claude -p with the rejected key (bills the key)", {**base, "CLAUDE_CODE_ENTRYPOINT": "sdk-cli", "ANTHROPIC_API_KEY": key}, "script", ["billed to your API key"], ["used up", "% of your"]),
            ("a second login (CLAUDE_CONFIG_DIR)", {**base, "CLAUDE_CONFIG_DIR": str(Path(tmp) / "cc2"), "CLAUDE_CODE_ENTRYPOINT": "cli"}, "second", ["cannot tell which account"], ["used up"]),
            ("Bedrock", {**base, "CLAUDE_CODE_USE_BEDROCK": "1", "AWS_REGION": "eu-west-1"}, "cloud", ["billed to your cloud (bedrock) account"], ["used up"]),
            ("a gateway", {**base, "ANTHROPIC_AUTH_TOKEN": "t", "ANTHROPIC_BASE_URL": "https://gw.example"}, "gw", ["billed through your gateway"], ["used up"]),
        ]
        (Path(tmp) / "cc2").mkdir()
        for name, env, session, must, never in cases:
            out = start_subagent(env, session)
            bad = [m for m in must if m not in out] + [f"not {n}" for n in never if n in out]
            check(not bad, f"accounts: {name}" + (f": {bad} in {out[:160]}" if bad else ""))


def names_exist() -> None:
    sys.path.insert(0, str(ROOT / "hooks"))
    import vernier_spend

    for script in SCRIPTS + [ROOT / "hooks" / "vernier_breakdown.py", ROOT / "hooks" / "vernier_loop.py", ROOT / "hooks" / "vernier_runs.py"]:
        tree = ast.parse(script.read_text())
        used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "v"}
        missing = sorted(n for n in used if not hasattr(vernier_spend, n))
        check(not missing, f"{script.relative_to(ROOT)} calls only what vernier_spend has" + (f": missing {missing}" if missing else ""))


def repo_rules() -> None:
    a = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())["version"]
    entries = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())["plugins"]
    b = [p.get("version") for p in entries if p.get("source") == "./"]
    check(b == [a], f"plugin.json version {a} matches marketplace.json {b}")
    npm = [p for p in entries if isinstance(p.get("source"), dict) and p["source"].get("source") == "npm"]
    check(all(p["source"].get("package") == PACKAGE and "version" not in p["source"] for p in npm),
          f"the npm entries install {PACKAGE}, at its latest version")
    code = "".join(p.read_text() for p in SCRIPTS + [ROOT / "hooks" / "vernier_spend.py", ROOT / "hooks" / "vernier_breakdown.py", ROOT / "hooks" / "vernier_loop.py", ROOT / "hooks" / "vernier_runs.py"])
    readme = (ROOT / "README.md").read_text()
    read = sorted(set(re.findall(r'"(VERNIER_[A-Z_]+)"', code)) - {"VERNIER_"})
    missing = [s for s in read if s not in readme]
    check(not missing, "every VERNIER_* setting read is in the README" + (f": missing {missing}" if missing else ""))
    texts = [p for p in ROOT.rglob("*") if p.is_file() and p.suffix in (".py", ".md", ".json") and ".git" not in p.parts]
    dashed = [str(p.relative_to(ROOT)) for p in texts if chr(0x2014) in p.read_text(errors="replace")]
    check(not dashed, "no em dashes" + (f": {dashed}" if dashed else ""))
    # macOS ships Python 3.9 as python3: `str | None` in a hint breaks there without this line
    old = [str(p.relative_to(ROOT)) for p in ROOT.rglob("*.py") if ".git" not in p.parts and "| None" in p.read_text() and "from __future__ import annotations" not in p.read_text()]
    check(not old, "loads on Python 3.9 (macOS python3)" + (f": add `from __future__ import annotations` to {old}" if old else ""))


def package_rules() -> None:
    """The npm package: same version as the plugin, no install scripts, and every file Claude Code
    loads is in it (and nothing else: no tests, e2e, dev)."""
    pkg = json.loads((ROOT / "package.json").read_text())
    version = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())["version"]
    check(pkg.get("name") == PACKAGE and pkg.get("version") == version, f"package.json is {PACKAGE} {version}")
    check("scripts" not in pkg, "package.json has no scripts (nothing runs on npm install)")
    needed = {".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", ".claude-plugin/icon.png", ".mcp.json", "hooks/hooks.json", "LICENSE", "README.md"}
    for f in (ROOT / "hooks" / "hooks.json", ROOT / ".mcp.json"):
        needed |= set(re.findall(r"CLAUDE_PLUGIN_ROOT\}/([\w./-]+)", f.read_text()))
    needed |= {str(p.relative_to(ROOT)) for d in ("hooks", "statusline", "mcp") for p in (ROOT / d).glob("*.py")}
    needed |= {str(p.relative_to(ROOT)) for p in (ROOT / "commands").glob("*.md")}
    packed = pack_list(ROOT)
    if packed is None:
        print("skip  npm pack (no npm here)")
        return
    missing, extra = sorted(needed - packed), sorted(packed - needed - {"package.json"})
    check(not missing and not extra, "npm package holds exactly the plugin's files" + (f": missing {missing}" if missing else "") + (f": extra {extra}" if extra else ""))


def pack_list(root: Path) -> set | None:
    """The files `npm pack` would put in the package, or None without npm."""
    try:
        r = subprocess.run(["npm", "pack", "--dry-run", "--json", "--ignore-scripts"], cwd=root, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return set()
    data = json.loads(r.stdout)  # a list of one up to npm 11, a dict by package name from npm 12
    info = data[0] if isinstance(data, list) else next(iter(data.values()))
    return {f["path"] for f in info["files"]}


def main() -> int:
    global ROOT, SCRIPTS
    args = sys.argv[1:]
    if args[:1] == ["--installed"]:
        # an installed copy of the package (dev/release.py): it has no tests, so only what Claude
        # Code runs is checked, as Claude Code calls it
        ROOT = Path(args[1]).resolve()
        SCRIPTS = [ROOT / "hooks" / "vernier_hook.py", ROOT / "statusline" / "vernier_statusline.py", ROOT / "mcp" / "vernier_mcp.py"]
        entry_points()
        print(f"\n{'all checks passed' if not FAILED else f'{len(FAILED)} check(s) failed'} ({ROOT})")
        return 0 if not FAILED else 1
    unit_tests()
    entry_points()
    accounts_matrix()
    names_exist()
    repo_rules()
    package_rules()
    print(f"\n{'all checks passed' if not FAILED else f'{len(FAILED)} check(s) failed'}")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
