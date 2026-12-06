"""The spend check's local side: what the status line saw, what it learned, and the decision.

Standard library only. State lives in VERNIER_STATE_DIR (default ~/.vernier/claude-code):
- gauge-<session>.json: the status line's last reading (plan window %, session list-price USD);
- samples.jsonl: one line each time a window's % moves, used to learn USD per % of the window;
- history.json: this machine's earlier subagent runs (type, model, steps, prompt and output size),
  read from Claude Code's own transcripts, used to forecast the next run of the same kind;
- pending.json: subagents estimated in the last few minutes (a fan-out starts several at once);
- asked.json: which marks were already asked, so each is asked once;
- log.jsonl: every decision, to look back at how it felt.

Fixed plans (Pro, Max, Team, ...) are shown as a share of the five-hour and seven-day windows;
pay-per-token sessions in USD against VERNIER_SPEND_CAP_USD. The USD figures are list prices.
"""

from __future__ import annotations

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
    "VERNIER_LIMIT_SUBAGENTS_PER_PROMPT": "SUBAGENTS_PER_PROMPT",
    "VERNIER_LIMIT_SUBAGENT_CALLS": "SUBAGENT_CALLS",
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
def session_facts(transcript: str | None) -> dict:
    """What a session's own log says about it: the account (ownerAccountUuid, which only some
    Desktop sessions record) and where it runs (entrypoint: "cli", "claude-desktop", ...)."""
    out: dict = {}
    if not transcript:
        return out
    try:
        with open(transcript, errors="replace") as f:
            for _, line in zip(range(400), f):
                if '"ownerAccountUuid"' not in line and '"entrypoint"' not in line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("ownerAccountUuid") and "owner" not in out:
                    out["owner"] = row["ownerAccountUuid"]
                if row.get("entrypoint") and "entrypoint" not in out:
                    out["entrypoint"] = row["entrypoint"]
                if len(out) == 2:
                    break
    except OSError:
        pass
    return out


def account_key(transcript: str | None) -> str | None:
    """A short hash of the account a session runs on, or None when it cannot be told. A session
    log from the Desktop app records its account (ownerAccountUuid); otherwise it is the login
    Claude Code keeps in .claude.json. Readings of the plan's windows are per account, and two
    accounts can be in use on one computer, so a reading is borrowed only on the same account.
    Only the hash is kept."""
    import hashlib

    owner = None
    if transcript:
        try:
            with open(transcript, errors="replace") as f:
                for _, line in zip(range(200), f):
                    if '"ownerAccountUuid"' in line:
                        owner = json.loads(line).get("ownerAccountUuid")
                        if owner:
                            break
        except (OSError, ValueError):
            pass
    if not owner and session_facts(transcript).get("entrypoint") == "claude-desktop":
        return None  # the Desktop app may be on another account than the terminal's login
    if not owner:
        conf = Path(os.environ["CLAUDE_CONFIG_DIR"]) / ".claude.json" if os.environ.get("CLAUDE_CONFIG_DIR") else Path.home() / ".claude.json"
        owner = ((read_json(conf, {}) or {}).get("oauthAccount") or {}).get("accountUuid")
    return hashlib.sha256(str(owner).encode()).hexdigest()[:12] if owner else None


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
    g["account"] = account_key(data.get("transcript_path"))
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


def gauge(session_id: str | None, transcript: str | None = None) -> dict | None:
    d = state_dir()
    g = read_json(d / f"gauge-{session_id or 'unknown'}.json", None)
    if g is None:  # a new session: the account's window is shared, the last reading still says it
        g = read_json(d / "gauge-last.json", None)
        mine = account_key(transcript)
        desktop = session_facts(transcript).get("entrypoint") == "claude-desktop"
        if g and desktop and (not mine or g.get("account") != mine):
            # the Desktop app has no status line, so every reading here is a terminal's; borrow
            # one only when this session's log names the same account (Dec 6: the founder's
            # Desktop sessions on his own account were told the team account's week was used up)
            return None
        if g and g.get("account") and mine and g["account"] != mine:
            return None  # saved by a session on another account: its windows are not this one's
        if g:
            now = time.time()
            windows = {k: w for k, w in (g.get("windows") or {}).items() if not w.get("resets_at") or float(w["resets_at"]) > now}
            g = {**g, "windows": windows, "plan": "fixed" if windows else g.get("plan"), "cost_usd": 0.0, "session_id": session_id, "borrowed": True}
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


def window_segments(rows: list[dict]) -> list[dict]:
    """Per session and five-hour window: how many points the window moved and what the session
    spent over the same readings (readings at 100% left out, where the window stops moving). The
    API turns these into what 1% of the window costs."""
    seg: dict[tuple, list[dict]] = {}
    for r in rows:
        if r["pct"] < 100:
            seg.setdefault((r["session_id"], r["resets_at"]), []).append(r)
    out = []
    for rs in seg.values():
        rs.sort(key=lambda r: r["ts"])
        points, usd = rs[-1]["pct"] - rs[0]["pct"], rs[-1]["cost_usd"] - rs[0]["cost_usd"]
        if points > 0 and usd > 0:
            out.append({"points": round(points, 3), "usd": round(usd, 6)})
    return out[-1000:]


def window_body() -> dict:
    """The window part of an estimate request: the rate when set by hand, else the segments."""
    forced = env_float("VERNIER_USD_PER_PCT", 0)
    return {"usd_per_pct": forced} if forced > 0 else {"segments": window_segments(samples())}


def known_rate() -> tuple[float | None, str]:
    """What 1% of the window costs, as the API last said (kept between calls), and where from."""
    forced = env_float("VERNIER_USD_PER_PCT", 0)
    if forced > 0:
        return forced, "set by hand"
    r = read_json(state_dir() / "rate.json", {})
    if not r.get("usd_per_pct"):
        return None, ""
    return r["usd_per_pct"], f"learned from {r.get('sessions', 0)} session(s)"


def keep_rate(window: dict | None) -> float | None:
    """The API's rate from an estimate answer, kept for the session start and the marks."""
    if not window or not window.get("usd_per_pct"):
        return None
    if window.get("source") == "learned":
        write_json(
            state_dir() / "rate.json",
            {"usd_per_pct": window["usd_per_pct"], "sessions": window.get("sessions", 0)},
        )
    return window["usd_per_pct"]


# ---------- earlier subagent runs on this machine ----------
HISTORY_MIN = 3  # runs of a kind before this machine's summary is sent with a forecast request
HISTORY_LAST = 50  # the most recent runs of a kind count
HISTORY_READ_PER_CALL = 200  # transcripts read in one hook call; the rest on the next
USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
# Explore prompts say how thorough to be; runs are compared with runs of the same level
# (on the founder's runs: "quick" 2 steps, "medium" 5 to 15, "very thorough" 9 to 70)
THOROUGHNESS = re.compile(r"\b(very thorough|medium|quick)\b", re.I)


def thoroughness(prompt: str) -> str | None:
    m = THOROUGHNESS.search(prompt or "")
    return m.group(1).lower() if m else None


def projects_dir() -> Path:
    d = env("VERNIER_HISTORY_DIR")
    if d:
        return Path(d)
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"


def run_row(transcript: Path, agent_type: str | None) -> dict | None:
    """One finished subagent run from its transcript: its prompt's length, steps (model
    responses), the first request's size, output per step, the model."""
    seen, first, out, models = set(), None, 0, {}
    prompt_chars = level = None
    with open(transcript, encoding="utf-8", errors="replace") as f:
        for line in f:
            if prompt_chars is None and '"user"' in line:
                try:
                    d = json.loads(line)
                except ValueError:
                    d = {}
                if d.get("type") == "user":
                    c = (d.get("message") or {}).get("content")
                    text = c if isinstance(c, str) else json.dumps(c)
                    prompt_chars = len(text)
                    level = thoroughness(text)
            if '"usage"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            m = d.get("message") or {}
            if d.get("type") != "assistant" or not m.get("usage") or m.get("id") in seen:
                continue
            seen.add(m.get("id"))
            u = m["usage"]
            if first is None:
                first = sum(u.get(k) or 0 for k in USAGE_KEYS)
            out += u.get("output_tokens") or 0
            models[m.get("model")] = models.get(m.get("model"), 0) + 1
    if not seen:
        return None
    return {
        "type": agent_type or "general-purpose",
        "model": model_id(max(models, key=models.get)),
        "prompt_chars": prompt_chars,
        "thoroughness": level,
        "steps": len(seen),
        "first": first,
        "out_per_step": round(out / len(seen)),
        "ended": transcript.stat().st_mtime,
    }


def history() -> list[dict]:
    """Earlier subagent runs on this machine, from Claude Code's transcripts. Kept in history.json,
    so each transcript is read once and its numbers stay after Claude Code deletes it."""
    p = state_dir() / "history.json"
    cache = read_json(p, {})
    read = 0
    now = time.time()
    try:
        metas = sorted(projects_dir().glob("*/*/subagents/*.meta.json"))
    except OSError:
        metas = []
    for mp in metas:
        tp = mp.with_name(mp.name[: -len(".meta.json")] + ".jsonl")
        try:
            st = tp.stat()
        except OSError:
            continue
        old = cache.get(str(tp))
        current = old and old.get("size") == st.st_size and "thoroughness" in (old.get("row") or {"thoroughness": 0})
        if current or now - st.st_mtime < 120:
            continue  # known, or still running
        if read >= HISTORY_READ_PER_CALL:
            break
        read += 1
        try:
            row = run_row(tp, json.loads(mp.read_text()).get("agentType"))
        except (OSError, ValueError):
            row = None
        cache[str(tp)] = {"size": st.st_size, "row": row}
    if read:
        write_json(p, cache)
    return [e["row"] for e in cache.values() if e.get("row")]


def history_summary(agent_type: str, model: str, level: str | None = None) -> dict:
    """This machine's last runs of the same type and thoroughness (the same model first, when there
    are enough), summarised for the API's step forecast: how many, their median steps, first
    request size and output per step. Numbers only; the forecast itself is the API's."""
    rows = [r for r in history() if r["type"] == agent_type and r.get("thoroughness") == level]
    same = [r for r in rows if r["model"] == model]
    if len(same) < HISTORY_MIN:
        same = rows
    same = sorted(same, key=lambda r: r["ended"])[-HISTORY_LAST:]
    if len(same) < HISTORY_MIN:
        return {"runs": len(same)}
    firsts = [r["first"] for r in same if r.get("first")]
    return {
        "runs": len(same),
        "median_steps": statistics.median(r["steps"] for r in same),
        "first_request_tokens": round(statistics.median(firsts)) if firsts else None,
        "output_tokens_per_step": round(statistics.median(r["out_per_step"] for r in same)),
    }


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
    body = {"parts": parts, "window": window_body()}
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
    """The subagent for POST /v1/spend/estimate: what is known before it starts (type, model, the
    length of its task prompt, the thoroughness it states, this machine's summary of earlier runs
    of the kind); the API forecasts its steps and sizes. A VERNIER_SUBAGENT_* setting is sent as
    given and wins over the forecast."""
    m = model or model_id(tool_input.get("model")) or session_model or "claude-sonnet-5-5"
    prompt = str(tool_input.get("prompt") or "")
    agent_type = str(tool_input.get("subagent_type") or "general-purpose")
    level = thoroughness(prompt)
    part = {
        "name": str(tool_input.get("subagent_type") or tool_input.get("description") or "subagent")[
            :100
        ],
        "model": f"anthropic/{m}",
        "agent": {
            "type": agent_type,
            "prompt_chars": len(prompt),
            "thoroughness": level,
            "history": history_summary(agent_type, m, level),
        },
    }
    for key, name in (
        ("steps", "VERNIER_SUBAGENT_STEPS"),
        ("max_steps", "VERNIER_SUBAGENT_MAX_STEPS"),
        ("output_tokens_per_step", "VERNIER_SUBAGENT_OUTPUT_TOKENS"),
    ):
        if env(name):
            part[key] = int(env_float(name, 0))
    if env("VERNIER_SUBAGENT_BASE_TOKENS"):
        part["prompt_tokens"] = int(env_float("VERNIER_SUBAGENT_BASE_TOKENS", 0)) + len(prompt) // 4
    return part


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


def unpend(session_id: str, name: str) -> None:
    """A held call did not start: take its estimate out of the pending ones (else the same call,
    made again after the person's yes, is counted twice)."""
    p = state_dir() / "pending.json"
    rows = read_json(p, [])
    for i in range(len(rows) - 1, -1, -1):
        if rows[i]["session_id"] == session_id and rows[i].get("name") == name:
            del rows[i]
            write_json(p, rows)
            return


RETRY_S = 600  # a call held in auto mode goes through when it is made again within this


def held_rows(now: float) -> dict:
    rows = read_json(state_dir() / "held.json", {})
    return {k: r for k, r in rows.items() if isinstance(r, dict) and now - r["ts"] <= RETRY_S}


AUTOMATIC = {"scheduled", "task_notification"}  # turns nobody typed: /loop and cron firings, a task ending


def turn_origin(transcript: str | None, prompt_id: str | None) -> str | None:
    """Who started the turn with this prompt id, as the session log records it ("human" when typed,
    "scheduled" for a /loop or cron firing, "task_notification" when a background task ends; the
    hook input does not say). None when the log or the row cannot be read."""
    if not transcript or not prompt_id:
        return None
    try:
        with open(transcript, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 4_000_000))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    for line in reversed(tail.splitlines()):
        if prompt_id not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("type") == "user" and row.get("promptId") == prompt_id and row.get("turnOrigin"):
            return row["turnOrigin"]
    return None


def held_before(session_id: str, call: str, prompt_id: str | None = None, transcript: str | None = None) -> bool:
    """True when this exact call was held (denied with a question) in the last RETRY_S seconds and
    the person has written since (a new prompt id: their answer). Made again with no message from
    the person in between, as in an unattended run, it stays held; so does a new turn nobody typed
    (a /loop or cron firing, a background task ending). Each hold lets one retry through."""
    now = time.time()
    rows = held_rows(now)
    key = f"{session_id}:{call}"
    r = rows.get(key)
    found = bool(r) and (not prompt_id or not r.get("prompt") or r["prompt"] != prompt_id)
    if found and prompt_id and turn_origin(transcript, prompt_id) in AUTOMATIC:
        return False
    if found:
        rows.pop(key)
        write_json(state_dir() / "held.json", rows)
    return found


def hold(session_id: str, call: str, prompt_id: str | None = None) -> None:
    now = time.time()
    rows = held_rows(now)
    rows[f"{session_id}:{call}"] = {"ts": now, "prompt": prompt_id}
    write_json(state_dir() / "held.json", rows)


RETURN_TOOLS = {"SubagentHandback"}  # how a subagent hands its result back (seen Dec 6, e2e 94013)


def subagent_log(inp: dict) -> Path | None:
    """The subagent's own session log, beside the parent's: <session>/subagents/agent-<id>.jsonl."""
    parent = inp.get("transcript_path")
    if not parent or not inp.get("agent_id"):
        return None
    p = Path(parent)
    return p.parent / p.stem / "subagents" / f"agent-{inp['agent_id']}.jsonl"


def call_outcome(log: Path | None, tool_use_id: str | None) -> str | None:
    """"ran" when the call has a result that is not an error, "refused" when its result is an error
    (a no, in whatever words Claude Code or a permission tool put it; a tool that failed after a yes
    reads the same, and costs one more question), None when the log has no result for it yet."""
    if not log or not tool_use_id:
        return None
    try:
        lines = log.read_text(errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if tool_use_id not in line:
            continue
        try:
            content = (json.loads(line).get("message") or {}).get("content")
        except ValueError:
            continue
        for b in content if isinstance(content, list) else []:
            if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") == tool_use_id:
                return "refused" if b.get("is_error") else "ran"
    return None


def past_allowance(key: str, n: int, limit: int, log: Path | None) -> bool:
    """True when call n of a subagent is past what it may make: the first `limit`, plus `limit`
    more for each call past it the person let run."""
    r = read_json(state_dir() / "allowance.json", {}).get(key) or {}
    ok_until = r.get("ok_until", limit)
    if r.get("asked") and call_outcome(log, r["asked"]) == "ran":
        ok_until = r["asked_n"] + limit - 1  # a yes: this many more, counting the call let run
        rows = read_json(state_dir() / "allowance.json", {})
        rows[key] = {"ts": time.time(), "ok_until": ok_until}
        write_json(state_dir() / "allowance.json", rows)
    return n > ok_until


def asked_call(key: str, n: int, tool_use_id: str | None) -> None:
    """Remember the call past the limit just asked about (or refused), to read the answer later."""
    p = state_dir() / "allowance.json"
    rows = {k: r for k, r in read_json(p, {}).items() if time.time() - r["ts"] < 7 * 86400}
    r = rows.get(key) or {}
    rows[key] = {"ts": time.time(), "ok_until": r.get("ok_until", n - 1), "asked": tool_use_id, "asked_n": n}
    write_json(p, rows)


def tally(name: str, key: str, item: str | None = None, keep_s: float = 7 * 86400) -> int:
    """How many distinct items were seen under `key` (an item seen again counts once: a held call
    made again after the person's yes is the same call); without an item, a plain counter."""
    p = state_dir() / f"{name}.json"
    now = time.time()
    rows = {k: r for k, r in read_json(p, {}).items() if now - r["ts"] <= keep_s}
    r = rows.setdefault(key, {"ts": now, "items": [], "n": 0})
    if item is None:
        r["n"] += 1
    elif item not in r["items"]:
        r["items"].append(item)
    r["ts"] = now
    write_json(p, rows)
    return r["n"] if item is None else len(r["items"])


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


USAGE_EVERY_S = 1800  # how often the plan's /usage page is read in the background
USAGE_EVERY_OUT_S = 120  # more often once a window is used up: the spend is on usage credits
_MONEY = r"\$\s?([\d,]+(?:\.\d+)?)"


def parse_usage(text: str) -> dict:
    """What Claude Code's /usage page says that the status line input does not: usage credits
    spent and their limit ("$389.11 / $900.00 spent"), and per-model weekly windows
    ("Current week (Fable): 54% used")."""
    out: dict = {"credits": None, "weeks": {}}
    m = re.search(_MONEY + r"\s*/\s*" + _MONEY + r"\s*spent", text)
    if m:
        spent, limit = (float(x.replace(",", "")) for x in m.groups())
        out["credits"] = {"spent": spent, "limit": limit}
    for name, pct in re.findall(r"Current week \(([^)]+)\):?\s*(\d+(?:\.\d+)?)% used", text):
        if name != "all models":
            out["weeks"][name] = float(pct)
    return out


def usage_page() -> dict:
    """The last reading of /usage (read_usage), or {} when none."""
    return read_json(state_dir() / "usage.json", {})


def read_usage() -> None:
    """Run `claude -p /usage` (a page of the plan's numbers, no model call) and keep what it says.
    No settings, plugins or MCP servers are loaded for it, so no hook or status line runs. It runs
    only for a session on a plan (the status line got its windows), and without the API key
    variables: when ANTHROPIC_API_KEY is set, `claude -p` takes it over the claude.ai login and
    /usage shows the key's cost page, not the plan's (seen on a Mac, Dec 5)."""
    import shutil
    import subprocess
    import tempfile

    claude = shutil.which("claude")
    if not claude:
        return
    with tempfile.TemporaryDirectory() as cwd:
        try:
            r = subprocess.run(
                [claude, "-p", "/usage", "--setting-sources", "project", "--strict-mcp-config"],
                cwd=cwd, capture_output=True, text=True, timeout=60, env=plan_env(),
            )
        except (OSError, subprocess.SubprocessError):
            return
    if r.returncode == 0 and "used" in r.stdout:
        write_json(state_dir() / "usage.json", {"ts": time.time(), **parse_usage(r.stdout)})


def extra_since(session_id: str, cost_usd: float) -> float:
    """The session's list-price USD when it was first seen past a limit: what it added on extra
    usage is its USD now less this."""
    p = state_dir() / "extra-usage.json"
    rows = {k: r for k, r in read_json(p, {}).items() if time.time() - r["ts"] < 7 * 86400}
    if session_id not in rows:
        rows[session_id] = {"ts": time.time(), "usd": cost_usd}
        write_json(p, rows)
    return rows[session_id]["usd"]


def plan_env() -> dict:
    """The environment for `claude -p /usage` on the claude.ai login: without the variables that
    put Claude Code on an API key instead."""
    drop = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX")
    return {k: x for k, x in os.environ.items() if k not in drop}


def read_usage_soon(used_up: bool) -> None:
    """Start read_usage in the background when the last reading is old: the status line must print
    at once. At most one start per interval, even when the reading fails."""
    import subprocess
    import sys

    if env("VERNIER_USAGE_PAGE").lower() == "off":
        return
    every = USAGE_EVERY_OUT_S if used_up else USAGE_EVERY_S
    p = state_dir() / "usage-started.json"
    if time.time() - read_json(p, {}).get("ts", 0) < every:
        return
    write_json(p, {"ts": time.time()})
    try:
        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "read-usage"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass


if __name__ == "__main__":  # `python3 vernier_spend.py install-statusline`, from /vernier:setup
    import sys

    if sys.argv[1:] == ["install-statusline"]:
        print(install_statusline())
    elif sys.argv[1:] == ["read-usage"]:  # started by the status line in the background
        read_usage()
