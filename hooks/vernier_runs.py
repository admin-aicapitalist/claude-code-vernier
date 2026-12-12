"""Run records: what a finished subagent or review loop was forecast to cost and what it used, as
numbers only, kept on this machine and sent to the Vernier API in batches. They measure the
forecast on people's own runs (the README says what is sent and how to turn it off).

What a record holds: hashed ids (salted on this machine), the agent type (a Claude Code built-in
or a type the forecast knows; any other is sent as `custom`), the model, the call tree (depth and
parent), tokens per kind, the context window size per step (first, largest, last), steps, tool
calls, start and end, the forecast's inputs and answer, versions. Never: prompts, descriptions,
answers, tool names or inputs, paths, folder or branch names. Fields are picked from an allow list.

- `keep_forecast`: at PreToolUse, the estimate's inputs and answer, by the call's tool_use_id;
- `on_subagent_stop`: at SubagentStop, the run record, appended to `outbox.jsonl`;
- `loop_record`: at a review loop's end, the loop record;
- `maybe_send` (session start): starts `python3 vernier_runs.py send` in the background when the
  outbox holds more than 50 records or one older than a day.

VERNIER_SEND_RUNS=off: nothing is recorded or sent. Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vernier_spend as v  # noqa: E402

BUILT_IN, FORECAST_TYPES, known = v.BUILT_IN, v.FORECAST_TYPES, v.known_type
BILLING = {"subscription", "api", "cloud", "gateway"}
SEND_AT = 50  # records in the outbox
SEND_AFTER_S = 86400  # or one older than this
DROP_AFTER_S = 30 * 86400  # unsent records older than this are dropped
CHUNK = 200  # records per request, under the API's 512 KB body limit
KEEP_FORECAST_S = 86400
PLUGIN_ROOT = Path(__file__).resolve().parent.parent


def enabled() -> bool:
    return (v.env("VERNIER_SEND_RUNS") or "on").lower() not in ("off", "0", "false", "no")


def salt() -> str:
    p = v.state_dir() / "salt"
    try:
        s = p.read_text().strip()
        if len(s) >= 32:
            return s
    except OSError:
        pass
    s = secrets.token_hex(32)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(s)
    try:
        p.chmod(0o600)
    except OSError:
        pass
    return s


def h(value) -> str:
    return hashlib.sha256((salt() + ":" + str(value)).encode()).hexdigest()[:16]


def plugin_version() -> str:
    try:
        return str(json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text())["version"])
    except (OSError, ValueError, KeyError):
        return "0"


def outbox() -> Path:
    return v.state_dir() / "outbox.jsonl"


def append(record: dict) -> None:
    p = outbox()
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a") as f:
        f.write(json.dumps({"queued": round(time.time(), 1), "record": record}) + "\n")


# --- the forecast, kept at PreToolUse ---------------------------------------------------------

def keep_forecast(tool_use_id, part: dict, reply: dict) -> None:
    """The estimate's inputs (as sent) and answer for one subagent call, until the run ends."""
    if not enabled() or not tool_use_id:
        return
    agent = part.get("agent") or {}
    hist = agent.get("history") or {}
    inputs = {
        "type": known(agent.get("type")),
        "model": str(part.get("model", "")).split("/", 1)[-1],
        "prompt_chars": int(agent.get("prompt_chars") or 0),
        "thoroughness": agent.get("thoroughness"),
        "history": {k: hist[k] for k in ("runs", "median_steps", "first_request_tokens", "output_tokens_per_step") if hist.get(k) is not None} or None,
    }
    steps = reply.get("steps") or {}
    tokens = reply.get("tokens") or {}
    usd = reply.get("usd") or {}
    f = {
        "input": inputs,
        "steps": {k: int(steps[k]) for k in ("low", "expected", "high")} if all(k in steps for k in ("low", "expected", "high")) else None,
        "tokens": {k: int(tokens[k]) for k in ("input", "cached", "output") if k in tokens} or None,
        "usd": {k: float(usd[k]) for k in ("low", "expected", "high")} if all(k in usd for k in ("low", "expected", "high")) else None,
        "forecast_model": reply.get("forecast_model"),
    }
    p = v.state_dir() / "forecasts.json"
    rows = {k: r for k, r in v.read_json(p, {}).items() if r.get("ts", 0) > time.time() - KEEP_FORECAST_S}
    rows[str(tool_use_id)] = {"ts": time.time(), "forecast": f}
    v.write_json(p, rows)


def take_forecast(tool_use_id) -> dict | None:
    p = v.state_dir() / "forecasts.json"
    rows = v.read_json(p, {})
    r = rows.pop(str(tool_use_id), None) if tool_use_id else None
    if r is not None:
        v.write_json(p, rows)
    return (r or {}).get("forecast")


# --- the run record, at SubagentStop ----------------------------------------------------------

def scan(path: Path) -> dict:
    """Numbers from one transcript: per step tokens, tool calls, times, Claude Code's version."""
    import vernier_breakdown as b

    rows = b.read_file(path)["rows"]
    calls, version, first_ts, last_ts = 0, "", None, None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not version and isinstance(d.get("version"), str):
                version = d["version"]
            ts = b._utc(d.get("timestamp")) if d.get("timestamp") else 0.0
            if ts:
                first_ts = ts if first_ts is None else min(first_ts, ts)
                last_ts = ts if last_ts is None else max(last_ts, ts)
            content = (d.get("message") or {}).get("content") if d.get("type") == "assistant" else None
            if isinstance(content, list):
                calls += sum(1 for c in content if isinstance(c, dict) and c.get("type") == "tool_use")
    sent = [r[b.IN] + r[b.CR] + r[b.CW5] + r[b.CW1] for r in rows]
    return {
        "steps": len(rows),
        "tool_calls": calls,
        "tokens": {
            "input": sum(r[b.IN] for r in rows),
            "cache_read": sum(r[b.CR] for r in rows),
            "cache_write_5m": sum(r[b.CW5] for r in rows),
            "cache_write_1h": sum(r[b.CW1] for r in rows),
            "output": sum(r[b.OUT] for r in rows),
        },
        "context": {"first": sent[0] if sent else 0, "max": max(sent) if sent else 0, "last": sent[-1] if sent else 0},
        "start": first_ts or time.time(),
        "end": last_ts or time.time(),
        "claude_code": version,
        "models": [r[b.MODEL] for r in rows if r[b.MODEL]],
    }


def is_test_run(path: Path) -> bool:
    """A run in a temporary folder or a Claude Code scratchpad project: a test, not real work."""
    project = path.parent.parent.parent.name if path.parent.name == "subagents" else path.parent.name
    tmp = str(Path(tempfile.gettempdir()).resolve()).replace("/", "-").replace(".", "-")
    return "-scratchpad-" in project or project.startswith(tmp + "-") or project.startswith("-tmp-")


def parent_of(meta: dict, session_dir: Path, main: Path) -> tuple[str, bool]:
    """`main` or the hashed agent id whose transcript made the call that started this run, and
    whether that transcript was found."""
    tid = meta.get("toolUseId")
    if int(meta.get("spawnDepth") or 1) <= 1:
        return "main", main.exists()
    for f in sorted((session_dir / "subagents").glob("agent-*.jsonl")):
        try:
            if tid and tid in f.read_text(errors="replace"):
                return h(f.stem[len("agent-"):]), True
        except OSError:
            continue
    return "main", False


def open_loop(session_id: str) -> str | None:
    try:
        import vernier_loop as loops

        for key, r in loops._open().items():
            if r.get("session_id") == session_id:
                return h(key)
    except Exception:
        return None
    return None


def billing_kind(g: dict | None) -> str:
    """The gauge's billing (it corrects a wrong guess once plan windows show), else the account's."""
    b_ = (g or {}).get("billing") or v.account().get("billing")
    return b_ if b_ in BILLING else "unknown"


def on_subagent_stop(inp: dict, g: dict | None) -> dict | None:
    """Builds the run record of the subagent that just stopped and appends it to the outbox."""
    if not enabled():
        return None
    agent_id, main = inp.get("agent_id"), inp.get("transcript_path")
    if not agent_id or not main:
        return None
    main = Path(main)
    session_dir = main.parent / main.stem
    t = Path(inp.get("agent_transcript_path") or session_dir / "subagents" / f"agent-{agent_id}.jsonl")
    meta = v.read_json(t.with_name(t.stem + ".meta.json"), {})
    if not t.exists():
        return None
    s = scan(t)
    sid = inp.get("session_id") or main.stem
    parent, found = parent_of(meta, session_dir, main)
    model = str(meta.get("model") or (s["models"][-1] if s["models"] else ""))
    record = {
        "kind": "run",
        "run": h(agent_id),
        "session": h(sid),
        "machine": h("machine"),
        "parent": parent,
        "depth": max(int(meta.get("spawnDepth") or 1), 1),
        "loop": open_loop(sid),
        "agent_type": known(meta.get("agentType") if meta.get("isBuiltIn") or meta.get("agentType") in FORECAST_TYPES else "custom"),
        "model": model,
        "background": meta.get("requestShape") == "background",
        "billing": billing_kind(g),
        "steps": s["steps"],
        "tool_calls": s["tool_calls"],
        "tokens": s["tokens"],
        "context": s["context"],
        "start": s["start"],
        "end": s["end"],
        "test_run": is_test_run(t),
        "parent_found": found,
        "claude_code": s["claude_code"] or "0",
        "plugin": plugin_version(),
        "forecast": take_forecast(meta.get("toolUseId")),
    }
    if not model.startswith("claude-"):
        return None  # a model the API does not take (a gateway's own name): not recorded
    append(record)
    return record


def loop_record(key: str, loop: dict, main_tokens: dict, g: dict | None) -> dict | None:
    """The record of a review loop that ended: its forecast, rounds, findings and the main
    thread's write and fix turns (its subagents send their own run records, with its loop id)."""
    if not enabled():
        return None
    f = loop.get("forecast") or {}
    model = str(loop.get("model") or "")
    if not model.startswith("claude-"):
        return None
    record = {
        "kind": "loop",
        "loop": h(key),
        "session": h(loop.get("session_id") or ""),
        "machine": h("machine"),
        "model": model,
        "billing": billing_kind(g),
        "rounds": len(loop.get("rounds") or []) + int(loop.get("start_round") or 0),
        "findings": [r.get("findings") if isinstance(r.get("findings"), int) else None for r in loop.get("rounds") or []],
        "forecast": {k: float(f[k]) for k in ("low", "expected", "high")} if all(k in f for k in ("low", "expected", "high")) else None,
        "main_tokens": main_tokens,
        "start": float(loop.get("ts") or time.time()),
        "end": time.time(),
        "plugin": plugin_version(),
    }
    append(record)
    return record


# --- sending ----------------------------------------------------------------------------------

def due(now: float | None = None) -> bool:
    now = now or time.time()
    try:
        lines = outbox().read_text().splitlines()
    except OSError:
        return False
    if len(lines) > SEND_AT:
        return True
    try:
        return json.loads(lines[0])["queued"] < now - SEND_AFTER_S if lines else False
    except (ValueError, KeyError, IndexError):
        return True


def maybe_send() -> bool:
    """At session start: send in a detached process when due. Never waits on the network."""
    if not enabled() or not v.env("VERNIER_API_KEY") or not v.env("VERNIER_API_URL") or not due():
        return False
    try:
        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "send"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, env=os.environ.copy(),
        )
        return True
    except OSError:
        return False


def post(records: list[dict]) -> bool:
    req = urllib.request.Request(
        v.env("VERNIER_API_URL").rstrip("/") + "/v1/spend/runs",
        data=json.dumps({"records": records}).encode(),
        headers={"Content-Type": "application/json", "X-API-Key": v.env("VERNIER_API_KEY")},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return 200 <= r.status < 300
    except urllib.error.HTTPError as e:
        v.log({"event": "runs_send", "status": e.code})
        return e.code == 422  # refused as malformed: sending again cannot help, so drop it
    except (urllib.error.URLError, OSError, TimeoutError):
        return False


def send(now: float | None = None) -> int:
    """Sends the outbox in chunks; a chunk leaves the file only once the API took it. One sender
    at a time. Returns the records sent."""
    now = now or time.time()
    lock = v.state_dir() / "outbox.lock"
    try:
        fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            if lock.stat().st_mtime > now - 600:
                return 0
            lock.unlink()
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except OSError:
            return 0
    os.close(fd)
    sent = 0
    try:
        rows = []
        try:
            orig = outbox().read_text().splitlines()
        except OSError:
            orig = []
        for line in orig:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("queued", 0) >= now - DROP_AFTER_S and isinstance(r.get("record"), dict):
                rows.append(r)
        left = list(rows)
        while left:
            chunk = left[:CHUNK]
            if not post([r["record"] for r in chunk]):
                break
            sent += len(chunk)
            left = left[CHUNK:]
        # rewrite with what is left plus anything appended while sending
        try:
            fresh = outbox().read_text().splitlines()[len(orig):]
        except OSError:
            fresh = []
        tmp = outbox().with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(r) + "\n" for r in left) + "".join(x + "\n" for x in fresh))
        tmp.replace(outbox())
        v.log({"event": "runs_sent", "records": sent, "left": len(left)})
    finally:
        try:
            lock.unlink()
        except OSError:
            pass
    return sent


if __name__ == "__main__":
    if sys.argv[1:2] == ["send"]:
        send()
