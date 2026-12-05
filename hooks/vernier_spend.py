"""The spend check's local side: what the status line saw, what it learned, and the decision.

Standard library only. State lives in VERNIER_STATE_DIR (default ~/.vernier/claude-code):
- gauge-<session>.json: the status line's last reading (plan window %, session list-price USD);
- samples.jsonl: one line each time a window's % moves, used to learn USD per % of the window;
- pending.json: subagents estimated in the last few minutes (a fan-out starts several at once);
- asked.json: which marks were already asked, so each is asked once;
- log.jsonl: every decision, to look back at how it felt.

Fixed plans (Pro, Max, Team, ...) are shown as a share of the five-hour and seven-day windows;
pay-per-token sessions in USD against VERNIER_SPEND_CAP_USD. The USD figures are list prices.
"""

import json
import os
import re
import statistics
import time
import urllib.error
import urllib.request
from pathlib import Path

PENDING_S = 180  # a subagent estimate counts as "not in the gauge yet" for this long
ALIASES = {  # Agent tool `model` aliases -> model ids (current Claude 5 family)
    "opus": "claude-opus-5-5",
    "sonnet": "claude-sonnet-5-5",
    "haiku": "claude-haiku-5-5",
    "fable": "claude-fable-5-2",
}
CHEAPER = {"claude-opus-5-5": "claude-sonnet-5-5", "claude-fable-5-2": "claude-sonnet-5-5"}


# settings set at install (/plugin configure) reach hooks as CLAUDE_PLUGIN_OPTION_<KEY>
OPTIONS = {
    "VERNIER_API_KEY": "API_KEY",
    "VERNIER_API_URL": "API_URL",
    "VERNIER_MODE": "MODE",
    "VERNIER_LIMIT_ASK_AT": "ASK_AT",
}
DEFAULTS = {"VERNIER_API_URL": "https://vernier-api-4sut5e5a6q-ez.a.run.app", "VERNIER_MODE": "enforce"}


def env(name: str, default: str = "") -> str:
    """A VERNIER_* env var, else the plugin's installed setting, else the default."""
    v = os.environ.get(name)
    if not v and name in OPTIONS:
        v = os.environ.get(f"CLAUDE_PLUGIN_OPTION_{OPTIONS[name]}")
    return v or DEFAULTS.get(name, default)


def env_float(name: str, default: float) -> float:
    try:
        return float(env(name))
    except ValueError:
        return default


def state_dir() -> Path:
    d = Path(env("VERNIER_STATE_DIR") or Path.home() / ".vernier" / "claude-code")
    d.mkdir(parents=True, exist_ok=True)
    return d


def read_json(p: Path, default):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return default


def write_json(p: Path, data) -> None:
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(p)


HERE = Path(__file__).resolve().parent


def install_statusline() -> Path:
    """Copy the status line script and this module to the state folder: a path that stays the same
    when the plugin updates (the plugin's own folder changes with each version)."""
    import shutil

    dest = state_dir() / "bin"
    dest.mkdir(exist_ok=True)
    src = HERE.parent / "statusline" / "vernier_statusline.py"
    for f in (src, HERE / "vernier_spend.py"):
        shutil.copyfile(f, dest / f.name)
    return dest / src.name


def settings_path() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    return Path(base) / "settings.json"


def statusline_set() -> bool:
    try:
        settings = json.loads(settings_path().read_text())
    except (OSError, ValueError):
        return False
    return bool(settings.get("statusLine"))


def ensure_statusline() -> str:
    """Turn on Vernier's status line when the person has none (the founder, Dec 4: no setup step).
    "added" (just now), "ours" (already Vernier's: its script refreshed), "other" (someone else's,
    left alone; /vernier:setup asks before replacing it), or "error" (settings not readable)."""
    path = settings_path()
    try:
        settings = json.loads(path.read_text()) if path.exists() else {}
    except (OSError, ValueError):
        return "error"
    if not isinstance(settings, dict):
        return "error"
    current = settings.get("statusLine")
    if current and "vernier_statusline" not in json.dumps(current):
        return "other"
    script = install_statusline()
    if current:
        return "ours"
    settings["statusLine"] = {"type": "command", "command": f'python3 "{script}"'}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".vernier-tmp")
    tmp.write_text(json.dumps(settings, indent=2) + "\n")
    os.replace(tmp, path)
    return "added"


def log(event: dict) -> None:
    with open(state_dir() / "log.jsonl", "a") as f:
        f.write(json.dumps({"ts": round(time.time(), 1), **event}) + "\n")


def model_id(raw: str | None) -> str:
    s = (raw or "").split("[", 1)[0].strip()
    return ALIASES.get(s, s)


# ---------- the gauge (written by the status line) ----------
def save_gauge(data: dict, now: float | None = None) -> dict:
    """Keep what the status line got; add a sample when a window's % moved."""
    now = now or time.time()
    rl = data.get("rate_limits") or {}
    g = {
        "ts": now,
        "session_id": data.get("session_id"),
        "model": model_id((data.get("model") or {}).get("id")),
        "cost_usd": float((data.get("cost") or {}).get("total_cost_usd") or 0),
        "windows": {
            k: {"pct": float(w["used_percentage"]), "resets_at": w.get("resets_at")}
            for k, w in rl.items()
            if k in ("five_hour", "seven_day") and isinstance(w, dict) and "used_percentage" in w
        },
    }
    g["plan"] = "fixed" if g["windows"] else "tokens"
    # what Claude Code sent besides the windows we read (extra usage fields, if it ever sends any)
    g["rate_limit_keys"] = sorted(rl)
    d = state_dir()
    sid = g["session_id"] or "unknown"
    old = read_json(d / f"gauge-{sid}.json", {})
    write_json(d / f"gauge-{sid}.json", g)
    write_json(d / "gauge-last.json", g)
    fh = g["windows"].get("five_hour")
    ofh = (old.get("windows") or {}).get("five_hour")
    # past 100% the window stops moving while the spend goes on (extra usage): no sample then
    moved = fh and (not ofh or ofh["pct"] != fh["pct"] or old.get("cost_usd") != g["cost_usd"])
    if moved and fh["pct"] < 100:
        with open(d / "samples.jsonl", "a") as f:
            f.write(
                json.dumps(
                    {
                        "ts": now,
                        "session_id": sid,
                        "resets_at": fh["resets_at"],
                        "pct": fh["pct"],
                        "cost_usd": g["cost_usd"],
                    }
                )
                + "\n"
            )
    return g


def gauge(session_id: str | None) -> dict | None:
    d = state_dir()
    g = read_json(d / f"gauge-{session_id or 'unknown'}.json", None)
    if g is None:  # a new session: the account's window is shared, the last reading still says it
        g = read_json(d / "gauge-last.json", None)
        if g:
            g = {**g, "cost_usd": 0.0, "session_id": session_id, "borrowed": True}
    return g


def samples() -> list[dict]:
    out = []
    try:
        with open(state_dir() / "samples.jsonl") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def usd_per_pct(rows: list[dict], min_pct: float = 2.0) -> tuple[float | None, int]:
    """List-price USD that moved the five-hour window by one percent, from this machine's sessions:
    per session and window, the first and last sample; the median over those that moved at least
    `min_pct`. Other sessions running at the same time move the window too, so this leans low
    (projections lean high). VERNIER_USD_PER_PCT overrides it."""
    forced = env_float("VERNIER_USD_PER_PCT", 0)
    if forced > 0:
        return forced, -1
    seg: dict[tuple, list[dict]] = {}
    for r in rows:
        seg.setdefault((r["session_id"], r["resets_at"]), []).append(r)
    rates = []
    for rs in seg.values():
        rs.sort(key=lambda r: r["ts"])
        dp = rs[-1]["pct"] - rs[0]["pct"]
        dc = rs[-1]["cost_usd"] - rs[0]["cost_usd"]
        if dp >= min_pct and dc > 0:
            rates.append(dc / dp)
    return (statistics.median(rates) if rates else None), len(rates)


def pace_pct_per_min(rows: list[dict], session_id: str, window_s: float = 900) -> float | None:
    now = time.time()
    rs = sorted(
        (r for r in rows if r["session_id"] == session_id and now - r["ts"] <= window_s),
        key=lambda r: r["ts"],
    )
    if len(rs) < 2 or rs[-1]["resets_at"] != rs[0]["resets_at"]:
        return None
    dt = (rs[-1]["ts"] - rs[0]["ts"]) / 60
    return (rs[-1]["pct"] - rs[0]["pct"]) / dt if dt >= 1 else None


# ---------- the API ----------
def api_estimate(parts: list[dict], cap_usd: float | None = None) -> dict:
    base = env("VERNIER_API_URL")
    if not base:
        raise RuntimeError("VERNIER_API_URL is not set")
    url = base.rstrip("/") + "/v1/spend/estimate"
    body = {"parts": parts}
    if cap_usd is not None:
        body["cap_usd"] = cap_usd
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "X-API-Key": env("VERNIER_API_KEY")},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=env_float("VERNIER_API_TIMEOUT_S", 6)) as r:
        return json.loads(r.read())


def transcript_model(path: str | None) -> str | None:
    """The session's model from the end of its transcript (the last assistant message), for when
    the status line has not reported it yet. None when unknown."""
    if not path:
        return None
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(f.tell() - 65536, 0))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    found = re.findall(r'"model":"(claude-[A-Za-z0-9.\-]+)"', tail)
    return model_id(found[-1]) if found else None


def subagent_part(tool_input: dict, session_model: str | None, model: str | None = None) -> dict:
    m = model or model_id(tool_input.get("model")) or session_model or "claude-sonnet-5-5"
    prompt = str(tool_input.get("prompt") or "")
    return {
        "name": str(tool_input.get("subagent_type") or tool_input.get("description") or "subagent")[
            :100
        ],
        "model": f"anthropic/{m}",
        "steps": int(env_float("VERNIER_SUBAGENT_STEPS", 25)),
        "max_steps": int(env_float("VERNIER_SUBAGENT_MAX_STEPS", 100)),
        "prompt_tokens": int(env_float("VERNIER_SUBAGENT_BASE_TOKENS", 12000)) + len(prompt) // 4,
        "output_tokens_per_step": int(env_float("VERNIER_SUBAGENT_OUTPUT_TOKENS", 600)),
    }


# ---------- work in flight ----------
WORK_S = 4 * 3600  # a subagent not seen to stop is dropped after this long


def start_work(session_id: str, name: str, usd: dict, cost_now: float) -> None:
    p = state_dir() / "work.json"
    now = time.time()
    rows = [r for r in read_json(p, []) if now - r["ts"] <= WORK_S]
    rows.append(
        {
            "ts": now,
            "session_id": session_id,
            "name": name,
            "expected": usd["expected"],
            "high": usd["high"],
            "cost_at_start": cost_now,
            "done": False,
        }
    )
    write_json(p, rows)


def stop_work(session_id: str, name: str | None) -> None:
    """A subagent stopped: mark the oldest open one of its kind (or any) done."""
    p = state_dir() / "work.json"
    rows = read_json(p, [])
    open_ = [r for r in rows if r["session_id"] == session_id and not r["done"]]
    match = [r for r in open_ if r["name"] == name] or open_
    if match:
        match[0]["done"] = True
        write_json(p, rows)


def in_flight(session_id: str, cost_now: float) -> dict | None:
    """The subagents still running: their estimate, what the session spent since the first one
    started, and what is left of the estimate (never below zero)."""
    rows = [
        r
        for r in read_json(state_dir() / "work.json", [])
        if r["session_id"] == session_id and not r["done"] and time.time() - r["ts"] <= WORK_S
    ]
    if not rows:
        return None
    spent = max(cost_now - min(r["cost_at_start"] for r in rows), 0.0)
    exp = sum(r["expected"] for r in rows)
    high = sum(r["high"] for r in rows)
    return {
        "n": len(rows),
        "expected": exp,
        "high": high,
        "spent": spent,
        "left_expected": max(exp - spent, 0.0),
        "left_high": max(high - spent, 0.0),
    }


def minutes_to(epoch) -> float | None:
    try:
        return (float(epoch) - time.time()) / 60
    except (TypeError, ValueError):
        return None


# ---------- pending and asked ----------
def pending(session_id: str, add: dict | None = None) -> list[dict]:
    """This session's subagents estimated in the last PENDING_S seconds (before `add` is added)."""
    p = state_dir() / "pending.json"
    now = time.time()
    rows = [r for r in read_json(p, []) if now - r["ts"] <= PENDING_S]
    mine = [r for r in rows if r["session_id"] == session_id]
    if add:
        rows.append({"ts": now, "session_id": session_id, **add})
    write_json(p, rows)
    return mine


RETRY_S = 600  # a call held in auto mode goes through when it is made again within this


def held_before(session_id: str, call: str) -> bool:
    """True when this exact call was held (denied with a question) in the last RETRY_S seconds:
    the person was asked in the chat and said yes. Each hold lets one retry through."""
    p = state_dir() / "held.json"
    now = time.time()
    rows = {k: t for k, t in read_json(p, {}).items() if now - t <= RETRY_S}
    key = f"{session_id}:{call}"
    found = key in rows
    if found:
        rows.pop(key)
    write_json(p, rows)
    return found


def hold(session_id: str, call: str) -> None:
    p = state_dir() / "held.json"
    now = time.time()
    rows = {k: t for k, t in read_json(p, {}).items() if now - t <= RETRY_S}
    rows[f"{session_id}:{call}"] = now
    write_json(p, rows)


def first_time(key: str) -> bool:
    p = state_dir() / "asked.json"
    asked = read_json(p, {})
    if key in asked:
        return False
    asked[key] = time.time()
    write_json(p, asked)
    return True


def when(epoch) -> str:
    if not epoch:
        return "unknown"
    return time.strftime("%H:%M", time.localtime(float(epoch)))


def pct_range(usd: dict, rate: float) -> dict:
    return {k: v / rate for k, v in usd.items()}


if __name__ == "__main__":  # `python3 vernier_spend.py install-statusline`, from /vernier:setup
    import sys

    if sys.argv[1:] == ["install-statusline"]:
        print(install_statusline())
