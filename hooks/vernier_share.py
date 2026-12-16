"""Shares this machine's plan usage with the Vernier API, so one report covers every harness on the
account (Claude Code here, an agent such as NanoClaw elsewhere). Standard library only.

Only with a Vernier key, and only while `share_spend` is on (the default with a key). What is sent:
- the plan windows the status line saw: the five-hour and weekly percent and reset time, and this
  session's list-price cost (POST /v1/meter/readings), to learn what 1% of the window costs;
- one row per model response from Claude Code's transcripts: its message id, time, model, token
  counts, the agent type (main or the subagent type), the run (a session's first 8 characters, or
  a background task's) and the run's kind (POST /v1/meter/usage).
Never a prompt, an answer, a tool input, a file path or a project name.

It runs in a detached process the hooks start (`python3 vernier_share.py send`), at most every 5
minutes or when the five-hour window moved a point, so no hook waits on the network. The API's
answer has one line about the plan (each window, when it is full at this pace, what this window's
work cost so far per harness); the next prompt gives it to Claude when it changed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vernier_breakdown as bd  # noqa: E402
import vernier_spend as v  # noqa: E402

EVERY_S = 300  # a send at most this often, unless the five-hour window moved a point
BATCH = 500  # rows per post (the API's limit)
BACK_DAYS = 15  # the first send reaches back this far: the flags compare with 14 days
OVERLAP_S = 600  # each send starts this much before the last one ended (the API keeps each once)
CONTEXT_FRESH_S = 1800
TIMEOUT_S = 20
LOCK_STALE_S = 600
MSG_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
MODEL = re.compile(r"^[A-Za-z0-9_.:/<>\[\]-]{1,80}$")


def enabled() -> bool:
    """With a key, on a known account, and share_spend not turned off."""
    off = v.env("VERNIER_SHARE_SPEND", "on").strip().lower() in ("off", "0", "false", "no")
    return not off and bool(v.env("VERNIER_API_KEY")) and bool(v.account().get("key"))


def tz_name() -> str | None:
    """This machine's IANA time zone (for "today"), or None (the API counts in UTC)."""
    tz = os.environ.get("TZ", "")
    if "/" in tz and not tz.startswith((":", "/")):
        return tz
    try:
        target = os.path.realpath("/etc/localtime")
    except OSError:
        return None
    m = re.search(r"zoneinfo/(.+)$", target)
    return m.group(1) if m and re.fullmatch(r"[A-Za-z0-9_+/-]{1,64}", m.group(1)) else None


def _label(s: str, allowed: str, n: int, default: str) -> str:
    return re.sub(allowed, "-", str(s or ""))[:n] or default


def _post(path: str, body: dict) -> dict | None:
    req = urllib.request.Request(
        v.env("VERNIER_API_URL").rstrip("/") + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "X-API-Key": v.env("VERNIER_API_KEY")},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        v.log({"event": "share_error", "path": path, "status": e.code})
    except (urllib.error.URLError, OSError, ValueError) as e:
        v.log({"event": "share_error", "path": path, "error": type(e).__name__})
    return None


def readings_body(g: dict, session_id: str | None) -> dict | None:
    """The plan windows as POST /v1/meter/readings takes them; None without a window."""
    rows = [
        {"window": k, "pct": float(w["pct"]), "resets_at": w.get("resets_at")}
        for k, w in (g.get("windows") or {}).items()
        if k in ("five_hour", "seven_day") and w.get("pct") is not None
    ]
    if not rows:
        return None
    body = {"account": v.account()["key"], "harness": "claude-code", "readings": rows}
    if session_id and not g.get("borrowed"):
        body["session"] = hashlib.sha256(session_id.encode()).hexdigest()[:16]
        body["cost_usd"] = round(float(g.get("cost_usd") or 0), 6)
    return body


def usage_rows(since: float) -> list[dict]:
    """The model responses logged since `since`, as POST /v1/meter/usage takes them."""
    rows, _ = bd.scan(since)
    out = []
    for x in rows:
        r = x["r"]
        model = str(r[bd.MODEL] or "unknown")
        if not MSG_ID.match(str(r[bd.ID])) or not MODEL.match(model):
            continue
        out.append(
            {
                "msg_id": r[bd.ID],
                "ts": r[bd.TS],
                "model": model,
                "tokens_in": int(r[bd.IN]),
                "cache_write_5m": int(r[bd.CW5]),
                "cache_write_1h": int(r[bd.CW1]),
                "cache_read": int(r[bd.CR]),
                "tokens_out": int(r[bd.OUT]),
                "agent": _label(x["agent"], r"[^A-Za-z0-9_.:/ ()-]", 60, "main"),
                "run": _label(x["run"], r"[^A-Za-z0-9_.:/-]", 40, "run"),
                "kind": _label(x["kind"], r"[^A-Za-z0-9_.: -]", 30, ""),
            }
        )
    return out


def due(g: dict | None, now: float) -> bool:
    last = v.read_json(v.account_dir() / "share-last.json", {})
    if now - last.get("ts", 0) >= EVERY_S:
        return True
    fh = ((g or {}).get("windows") or {}).get("five_hour") or {}
    if fh.get("resets_at") != last.get("reset"):
        return True
    return fh.get("pct") is not None and abs(float(fh["pct"]) - last.get("five", -99)) >= 1


def maybe_share(session_id: str | None, now: float | None = None) -> bool:
    """From a hook: start a send in a detached process when one is due. Never waits."""
    now = now or time.time()
    try:
        if not enabled():
            return False
        g = v.gauge(session_id)
        if not due(g, now):
            return False
        fh = ((g or {}).get("windows") or {}).get("five_hour") or {}
        v.write_json(
            v.account_dir() / "share-last.json",
            {"ts": now, "reset": fh.get("resets_at"), "five": fh.get("pct")},
        )
        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "send", session_id or ""],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, env=os.environ.copy(),
        )
        return True
    except Exception as e:  # sharing never stops anything
        v.log({"event": "share_error", "error": f"{type(e).__name__}: {e}"[:200]})
        return False


def _lock() -> Path | None:
    p = v.account_dir() / "share.lock"
    try:
        if time.time() - p.stat().st_mtime > LOCK_STALE_S:
            p.unlink()
    except OSError:
        pass
    try:
        os.close(os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return p
    except OSError:
        return None


def send(session_id: str | None = None, now: float | None = None) -> int:
    """Post the windows, then the rows not sent yet; how many rows the API took. The rows' mark
    moves only once every batch went through, so a failed send is sent again (the API keeps each
    response once)."""
    now = now or time.time()
    if not enabled():
        return 0
    lock = _lock()
    if not lock:
        return 0
    try:
        home = v.account_dir()
        g = v.gauge(session_id or None)
        body = readings_body(g or {}, session_id) if g else None
        if body:
            got = _post("/v1/meter/readings", body)
            if got and got.get("context"):
                v.write_json(home / "meter-context.json", {"text": got["context"], "ts": now})
        mark = v.read_json(home / "share-sent.json", {})
        since = mark["until"] - OVERLAP_S if mark.get("until") else now - BACK_DAYS * 86400
        rows = [r for r in usage_rows(since) if r["ts"] >= since]
        tz = tz_name()
        sent = 0
        for i in range(0, len(rows), BATCH):
            chunk = rows[i : i + BATCH]
            out = {"account": v.account()["key"], "harness": "claude-code", "rows": chunk}
            if tz:
                out["tz"] = tz
            if _post("/v1/meter/usage", out) is None:
                return sent
            sent += len(chunk)
        if rows:
            v.write_json(home / "share-sent.json", {"until": max(r["ts"] for r in rows)})
        return sent
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


def context_for(session_id: str | None, now: float | None = None) -> str | None:
    """The API's line about the plan for the next prompt: when it is fresh and this session has
    not seen this line yet."""
    now = now or time.time()
    try:
        if not enabled():
            return None
        home = v.account_dir()
        c = v.read_json(home / "meter-context.json", {})
        text = c.get("text")
        if not text or now - c.get("ts", 0) > CONTEXT_FRESH_S:
            return None
        seen_p = home / "meter-context-seen.json"
        seen = v.read_json(seen_p, {})
        sid = session_id or "unknown"
        if seen.get(sid) == text:
            return None
        seen[sid] = text
        if len(seen) > 200:  # keep the newest sessions only
            seen = dict(list(seen.items())[-100:])
        v.write_json(seen_p, seen)
        return text
    except Exception:  # a context line never stops a prompt
        return None


def remote_breakdown(period: str) -> dict | None:
    """GET /v1/meter/breakdown for this account: every harness together; None when it cannot
    be had (no key, sharing off, the API down)."""
    if not enabled():
        return None
    q = {"account": v.account()["key"], "period": period}
    tz = tz_name()
    if tz:
        q["tz"] = tz
    import urllib.parse

    url = v.env("VERNIER_API_URL").rstrip("/") + "/v1/meter/breakdown?" + urllib.parse.urlencode(q)
    req = urllib.request.Request(url, headers={"X-API-Key": v.env("VERNIER_API_KEY")})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    except (urllib.error.URLError, OSError, ValueError):
        return None


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "send":
        try:
            send(sys.argv[2] if len(sys.argv) > 2 else None)
        except Exception as e:  # a detached send logs and ends
            v.log({"event": "share_error", "error": f"{type(e).__name__}: {e}"[:200]})
    sys.exit(0)
