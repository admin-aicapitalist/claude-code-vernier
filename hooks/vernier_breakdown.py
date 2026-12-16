"""Spend per agent, per run and per model, from Claude Code's own transcripts on this machine.
Standard library only.

Every model response Claude Code logs carries its token usage. The main thread is logged in
`<project>/<session>.jsonl`, each subagent in `<project>/<session>/subagents/agent-<id>.jsonl`
with its type in the `.meta.json` beside it. Each response is counted once (by its message id,
across all files) and split three ways: by agent (`main` or the subagent type), by run (a session,
interactive or `claude -p`, with the subagents it waited for; a background subagent is a run of its
own) and by model. So each table adds up to the same total.

USD is list price: tokens times the prices the Vernier API serves (GET /v1/spend/prices, from open
price sources, kept here for a day). A one-hour cache write is priced at twice the input price, as
Anthropic prices it. On a plan (Pro, Max, Team) it is what the same usage would cost on the API.
Without a key or a network the report gives tokens only.

Run: python3 vernier_breakdown.py [5h|today|7d|<N>h|<N>d] [--json] (what /vernier:spend runs)
"""

from __future__ import annotations

import json
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vernier_spend as v  # noqa: E402

KEEP_DAYS = 21  # the report's longest period (7d) plus the 14 days the flag compares against
FLAG_DAYS = 14
FLAG_MIN = 3  # days (or runs) of history before the flag compares anything
PRICES_S = 86400
KINDS = {"cli": "interactive", "sdk-cli": "claude -p", "claude-desktop": "desktop"}
# one row per model response: [message id, ts, model, input, cache write 5m, cache write 1h,
# cache read, output]
ID, TS, MODEL, IN, CW5, CW1, CR, OUT = range(8)


def _utc(s) -> float:
    """An ISO time as the transcripts write it (UTC, `Z`) to epoch seconds; 0 when unreadable."""
    import calendar

    try:
        return float(calendar.timegm(time.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S")))
    except (TypeError, ValueError):
        return 0.0


def read_file(path: Path) -> dict:
    """One transcript: its model responses (first record of each message id) and the session's
    entrypoint."""
    rows, seen, entry = [], set(), None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if entry is None and '"entrypoint"' in line:
                m = re.search(r'"entrypoint":\s*"([^"]+)"', line)
                entry = m.group(1) if m else None
            if '"usage"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            m = d.get("message") or {}
            u = m.get("usage")
            if d.get("type") != "assistant" or not isinstance(u, dict) or m.get("id") in seen:
                continue
            seen.add(m.get("id"))
            cw = u.get("cache_creation_input_tokens") or 0
            split = u.get("cache_creation") or {}
            cw1 = split.get("ephemeral_1h_input_tokens") or 0 if isinstance(split, dict) else 0
            rows.append(
                [
                    m.get("id") or f"{path}:{len(rows)}",
                    _utc(d.get("timestamp")),
                    str(m.get("model") or ""),
                    u.get("input_tokens") or 0,
                    max(cw - cw1, 0),
                    cw1,
                    u.get("cache_read_input_tokens") or 0,
                    u.get("output_tokens") or 0,
                ]
            )
    return {"rows": rows, "entrypoint": entry}


def transcripts(since: float) -> list[tuple[Path, dict]]:
    """Transcripts changed since `since`, each with who it belongs to: the session, the agent
    (`main` or the subagent type) and whether it ran in the background."""
    root = v.projects_dir()
    out = []
    try:
        mains = list(root.glob("*/*.jsonl"))
        subs = list(root.glob("*/*/subagents/agent-*.jsonl"))
    except OSError:
        return out
    for p in mains + subs:
        try:
            if p.stat().st_mtime < since:
                continue
        except OSError:
            continue
        if p.parent.name == "subagents":
            meta = v.read_json(p.with_name(p.stem + ".meta.json"), {})
            who = {
                "session": p.parent.parent.name,
                "project": p.parent.parent.parent.name,
                "agent": meta.get("agentType") or "general-purpose",
                "background": meta.get("requestShape") == "background",
                "agent_id": p.stem[len("agent-") :],
            }
        else:
            who = {"session": p.stem, "project": p.parent.name, "agent": "main", "background": False}
        out.append((p, who))
    return out


def scan(since: float, deadline: float | None = None) -> tuple[list[dict], bool]:
    """Every model response logged since `since`, once each, labelled. Files are read once per size
    and kept in transcript-usage.json. With a deadline, files not read by then are left for the next call and
    the second value is False (the scan is not complete)."""
    p = v.state_dir() / "transcript-usage.json"
    cache = v.read_json(p, {})
    files = transcripts(since)
    complete, changed = True, False
    entry_of: dict[str, str | None] = {}
    labelled: list[tuple[list, dict]] = []
    for path, who in files:
        key = str(path)
        try:
            size = path.stat().st_size
        except OSError:
            continue
        hit = cache.get(key)
        if not hit or hit.get("size") != size:
            if deadline is not None and time.time() > deadline:
                complete = False
                continue
            try:
                hit = {"size": size, "mtime": path.stat().st_mtime, **read_file(path)}
            except OSError:
                continue
            cache[key] = hit
            changed = True
        if who["agent"] == "main":
            entry_of[who["session"]] = hit.get("entrypoint")
        labelled.extend((r, who) for r in hit["rows"])
    if changed:
        old = time.time() - (KEEP_DAYS + 1) * 86400
        cache = {k: e for k, e in cache.items() if e.get("mtime", 0) >= old}
        v.write_json(p, cache)
    out, seen = [], set()
    for r, who in sorted(labelled, key=lambda x: x[0][TS]):
        if r[TS] < since or r[ID] in seen:
            continue
        seen.add(r[ID])
        kind = KINDS.get(entry_of.get(who["session"]) or "", entry_of.get(who["session"]) or "interactive")
        if who["background"]:
            run, kind = f"{who['session'][:8]}/{who['agent_id'][:6]}", "background"
        else:
            run = who["session"][:8]
        out.append(
            {"r": r, "agent": who["agent"], "run": run, "kind": kind, "project": who["project"], "session": who["session"]}
        )
    return out, complete


# ---------- prices ----------
def _setting(name: str) -> str:
    """A setting as v.env gives it; an unfilled ${user_config...} placeholder (the MCP server's
    environment before the plugin is configured) counts as unset."""
    val = v.env(name)
    if val.startswith("${"):
        val = os.environ.get("CLAUDE_PLUGIN_OPTION_" + v.OPTIONS.get(name, ""), "")
    return "" if val.startswith("${") else val or v.DEFAULTS.get(name, "")


def prices(timeout: float | None = None) -> tuple[dict, str]:
    """Anthropic model prices (USD per million tokens) by model id, and where they came from:
    the API (kept for a day), the last copy kept (when the API cannot be reached), or nothing.
    Only the price list is fetched: nothing about this machine's usage is sent."""
    p = v.state_dir() / "list-prices-v2.json"  # v2: with price tiers (0.10.0)
    kept = v.read_json(p, {})
    if kept.get("prices") and time.time() - kept.get("ts", 0) < PRICES_S:
        return kept["prices"], "Vernier API"
    key, base = _setting("VERNIER_API_KEY"), _setting("VERNIER_API_URL")
    why = "no Vernier API key (run /plugin configure vernier@vernier)"
    if key and base:
        q = urllib.parse.urlencode({"route": "anthropic", "limit": 1000})
        req = urllib.request.Request(base.rstrip("/") + "/v1/spend/prices?" + q, headers={"X-API-Key": key})
        try:
            with urllib.request.urlopen(req, timeout=timeout or v.env_float("VERNIER_API_TIMEOUT_S", 6)) as r:
                body = json.loads(r.read())
            table = {
                x["model"]: {**{k: x.get(k) for k in ("input", "output", "cache_read", "cache_write")}, **tiers_of(x)}
                for x in body.get("prices", [])
                if x.get("input") is not None and x.get("output") is not None
            }
            if table:
                v.write_json(p, {"ts": time.time(), "prices": table})
                return table, "Vernier API"
            why = "the price list came back empty"
        except (OSError, ValueError, urllib.error.URLError) as e:
            why = f"prices not reachable ({type(e).__name__})"
    if kept.get("prices"):
        return kept["prices"], "kept copy, " + time.strftime("%Y-%m-%d", time.localtime(kept.get("ts", 0)))
    return {}, why


TIER_KEYS = {"input": "input_mtok", "output": "output_mtok", "cache_read": "cache_read_mtok", "cache_write": "cache_write_mtok"}


def tiers_of(row: dict) -> dict:
    """A price row's prices above a request size, as [{start, input, output, cache_read,
    cache_write}] sorted by start: from `tiers` (genai-prices' shape, per field) or from
    `extra.tiers` (models.dev's, per tier). Claude Haiku 5.5 costs 5x above 100k tokens a request."""
    by_start: dict = {}
    for field, key in TIER_KEYS.items():
        for t in (row.get("tiers") or {}).get(key) or []:
            if isinstance(t, dict) and t.get("start") is not None and t.get("price") is not None:
                by_start.setdefault(int(t["start"]), {})[field] = float(t["price"])
    for t in ((row.get("extra") or {}).get("tiers") or []):
        tier = t.get("tier") or {} if isinstance(t, dict) else {}
        if tier.get("type") == "context" and tier.get("size"):
            got = by_start.setdefault(int(tier["size"]), {})
            for field in TIER_KEYS:
                if t.get(field) is not None:
                    got.setdefault(field, float(t[field]))
    return {"tiers": [{"start": k, **v} for k, v in sorted(by_start.items())]} if by_start else {}


def price_at(pr: dict, request_tokens: float) -> dict:
    """The price for a request this large: the highest tier it passes, else the base price."""
    out = dict(pr)
    for t in pr.get("tiers") or []:
        if request_tokens > t["start"]:
            out.update({k: x for k, x in t.items() if k != "start"})
    return out


def price_of(model: str, table: dict) -> dict | None:
    """The price of a model id as transcripts write it: exact, without a date suffix
    (claude-haiku-4-5-20251001), or the longest priced id it starts with."""
    m = v.model_id(model)
    if m in table:
        return table[m]
    base = re.sub(r"-\d{8}$", "", m)
    if base in table:
        return table[base]
    best = max((k for k in table if m.startswith(k + "-")), key=len, default=None)
    return table.get(best) if best else None


def usd(r: list, table: dict) -> float | None:
    """One model response at list price; a request past a price tier (long context) pays the
    tier's price for the whole request, as Anthropic bills it."""
    pr = price_of(r[MODEL], table)
    if not pr:
        return None
    pr = price_at(pr, r[IN] + r[CW5] + r[CW1] + r[CR])
    inp, out = pr["input"], pr["output"]
    cw = pr.get("cache_write") if pr.get("cache_write") is not None else inp * 1.25
    cr = pr.get("cache_read") if pr.get("cache_read") is not None else inp * 0.1
    return (r[IN] * inp + r[CW5] * cw + r[CW1] * inp * 2 + r[CR] * cr + r[OUT] * out) / 1e6


# ---------- the report ----------
def since_of(period: str, now: float | None = None) -> tuple[float, str]:
    """The start of a period and its name: 5h (the current five-hour window when the status line
    has seen it, else the last five hours), today (since local midnight), 7d, <N>h, <N>d."""
    now = now or time.time()
    p = (period or "today").strip().lower()
    if p == "today":
        t = time.localtime(now)
        return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1)), "today"
    if p == "5h":
        home = v.account_dir()
        g = v.read_json(home / "gauge-last.json", {}) if home else {}
        fh = (g.get("windows") or {}).get("five_hour") or {}
        try:
            reset = float(fh.get("resets_at"))
        except (TypeError, ValueError):
            reset = 0
        if reset > now:
            return reset - 5 * 3600, "this five-hour window"
        return now - 5 * 3600, "the last 5 hours"
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([hd])", p)
    if not m:
        raise ValueError(f"unknown period {period!r}: use 5h, today, 7d, <N>h or <N>d")
    n = float(m.group(1)) * (3600 if m.group(2) == "h" else 86400)
    return now - n, f"the last {m.group(1)}{m.group(2)}"


def _add(acc: dict, key: str, row: dict, cost: float | None, run: str) -> None:
    r = row["r"]
    a = acc.setdefault(key, {"in": 0, "cached": 0, "out": 0, "usd": 0.0, "unpriced": 0, "runs": set()})
    a["in"] += r[IN] + r[CW5] + r[CW1]
    a["cached"] += r[CR]
    a["out"] += r[OUT]
    if cost is None:
        a["unpriced"] += 1
    else:
        a["usd"] += cost
    a["runs"].add(run)


def _table(acc: dict, total_usd: float, priced: bool, extra=None) -> list[dict]:
    rows = []
    for k, a in acc.items():
        row = {
            "name": k,
            "runs": len(a["runs"]),
            "tokens_in": a["in"],
            "tokens_cached": a["cached"],
            "tokens_out": a["out"],
            "usd": round(a["usd"], 6) if priced else None,
            "share": round(a["usd"] / total_usd, 4) if priced and total_usd else None,
        }
        if extra:
            row.update(extra(k))
        rows.append(row)
    weight = (lambda x: x["usd"] or 0) if priced else (lambda x: x["tokens_in"] + x["tokens_out"])
    return sorted(rows, key=weight, reverse=True)


def breakdown(period: str = "today", now: float | None = None, deadline: float | None = None, price_timeout: float | None = None) -> dict:
    """The report as data: totals, by agent, by run, by model, and the same-day flag."""
    now = now or time.time()
    since, name = since_of(period, now)
    start = min(since, now - (FLAG_DAYS + 1) * 86400)
    rows, complete = scan(start, deadline)
    table, source = prices(price_timeout)
    priced = bool(table)
    for x in rows:
        x["usd"] = usd(x["r"], table) if priced else None
    inside = [x for x in rows if x["r"][TS] >= since]
    total = {"in": 0, "cached": 0, "out": 0, "usd": 0.0, "responses": len(inside)}
    by_agent: dict = {}
    by_run: dict = {}
    by_model: dict = {}
    run_info: dict = {}
    for x in inside:
        r = x["r"]
        total["in"] += r[IN] + r[CW5] + r[CW1]
        total["cached"] += r[CR]
        total["out"] += r[OUT]
        total["usd"] += x["usd"] or 0
        _add(by_agent, x["agent"], x, x["usd"], x["run"])
        _add(by_run, x["run"], x, x["usd"], x["run"])
        _add(by_model, v.model_id(r[MODEL]) or "unknown", x, x["usd"], x["run"])
        info = run_info.setdefault(x["run"], {"kind": x["kind"], "project": x["project"], "agents": {}})
        info["agents"][x["agent"]] = info["agents"].get(x["agent"], 0) + 1
    unpriced = sorted({v.model_id(x["r"][MODEL]) for x in inside if priced and x["usd"] is None} - {"<synthetic>"})
    rate, _ = v.known_rate()
    out = {
        "period": name,
        "since": time.strftime("%Y-%m-%d %H:%M", time.localtime(since)),
        "complete": complete,
        "prices": source,
        "list_price": True,
        "total": {
            "tokens_in": total["in"],
            "tokens_cached": total["cached"],
            "tokens_out": total["out"],
            "usd": round(total["usd"], 6) if priced else None,
            "model_responses": total["responses"],
            "window_pct": round(total["usd"] / rate, 1) if priced and rate else None,
        },
        "by_agent": _table(by_agent, total["usd"], priced),
        "by_run": _table(
            by_run,
            total["usd"],
            priced,
            lambda k: {"kind": run_info[k]["kind"], "project": run_info[k]["project"], "agents": run_info[k]["agents"]},
        ),
        "by_model": _table(by_model, total["usd"], priced),
        "unpriced_models": unpriced,
        "flags": flags(rows, now, priced) if complete else [],
    }
    return out


def _weight(x: dict, priced: bool) -> float:
    r = x["r"]
    return (x["usd"] or 0) if priced else r[IN] + r[CW5] + r[CW1] + r[OUT]


def flags(rows: list[dict], now: float, priced: bool) -> list[dict]:
    """Today's agent types and runs that cost at least VERNIER_SPEND_FLAG_X times their own usual:
    an agent type against its median day over the last 14 days it ran, the day's top run against
    the median run of its kind. Each needs FLAG_MIN earlier days (or runs) to compare with."""
    x_of = max(v.env_float("VERNIER_SPEND_FLAG_X", 2.0), 1.0)
    t = time.localtime(now)
    midnight = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))
    days: dict = {}
    runs: dict = {}
    run_kind: dict = {}
    for x in rows:
        ts = x["r"][TS]
        day = time.strftime("%Y-%m-%d", time.localtime(ts))
        w = _weight(x, priced)
        days.setdefault(x["agent"], {})
        days[x["agent"]][day] = days[x["agent"]].get(day, 0) + w
        runs.setdefault(x["run"], [0.0, ts])
        runs[x["run"]][0] += w
        runs[x["run"]][1] = min(runs[x["run"]][1], ts)
        # a background run is compared with runs of its own agent type, a session with its kind
        run_kind[x["run"]] = f"background {x['agent']}" if x["kind"] == "background" else x["kind"]
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    out = []
    for agent, by_day in days.items():
        before = [w for d, w in by_day.items() if d != today and w > 0]
        now_w = by_day.get(today, 0)
        if len(before) >= FLAG_MIN and now_w > 0:
            med = statistics.median(before)
            if med > 0 and now_w >= x_of * med:
                out.append({"what": "agent", "name": agent, "today": round(now_w, 4), "median": round(med, 4), "times": round(now_w / med, 1), "days": len(before)})
    today_runs = {k: w for k, (w, first) in runs.items() if first >= midnight}
    if today_runs:
        top = max(today_runs, key=today_runs.get)
        same = [w for k, (w, first) in runs.items() if first < midnight and run_kind[k] == run_kind[top] and w > 0]
        if len(same) >= FLAG_MIN:
            med = statistics.median(same)
            if med > 0 and today_runs[top] >= x_of * med:
                out.append({"what": "run", "name": top, "kind": run_kind[top], "today": round(today_runs[top], 4), "median": round(med, 4), "times": round(today_runs[top] / med, 1), "days": len(same)})
    unit = "usd" if priced else "tokens"
    for f in out:
        f["unit"] = unit
    return sorted(out, key=lambda f: f["times"], reverse=True)


def session_flag(budget_s: float = 2.0) -> str | None:
    """For the session start: the day's flag in one line, or None. It reads transcripts for at
    most `budget_s` seconds (the rest on the next start) and says nothing while the read is
    partial; it refreshes the price list at most once a day (the hook has the key)."""
    try:
        b = breakdown("today", deadline=time.time() + budget_s, price_timeout=2)
    except Exception:  # a report must never break a session start
        return None
    if not b["flags"]:
        return None
    return "spend flag: " + "; ".join(flag_line(f) for f in b["flags"][:2]) + " (/vernier:spend for the breakdown)"


# ---------- text ----------
def tokens(n: float) -> str:
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if n >= size:
            return f"{n / size:.1f}{suffix}"
    return str(int(n))


def money(x: float | None) -> str:
    if x is None:
        return "-"
    return f"${x:,.2f}" if abs(x) >= 0.1 or x == 0 else f"${x:.4f}"


def amount(x: float, unit: str) -> str:
    return money(x) if unit == "usd" else tokens(x) + " tokens"


def flag_line(f: dict) -> str:
    what = f"{f['name']} today" if f["what"] == "agent" else f"run {f['name']} ({f['kind']})"
    usual = "its median day" if f["what"] == "agent" else f"the median {f['kind']} run"
    return (
        f"{what}: {amount(f['today'], f['unit'])}, {f['times']}x {usual} "
        f"({amount(f['median'], f['unit'])} over {f['days']} earlier {'days' if f['what'] == 'agent' else 'runs'})"
    )


def text(b: dict, top: int = 10) -> str:
    t = b["total"]
    priced = t["usd"] is not None
    source = b.get("source") or "this machine's Claude Code transcripts"
    head = f"Spend {b['period']} (since {b['since']}), from {source}"
    lines = [head]
    if priced:
        tail = f", about {t['window_pct']:.0f}% of a five-hour window" if t.get("window_pct") is not None else ""
        lines.append(f"Total {money(t['usd'])} at list price{tail}; {t['model_responses']} model responses; prices: {b['prices']}.")
    else:
        lines.append(f"Tokens only: {b['prices']}. {t['model_responses']} model responses.")
    lines.append(f"Tokens: {tokens(t['tokens_in'])} in, {tokens(t['tokens_cached'])} cache reads, {tokens(t['tokens_out'])} out.")
    if not b["complete"]:
        lines.append("(Partial: some transcripts are still to be read; run it again.)")

    def block(title: str, rows: list[dict], label=lambda r: r["name"]) -> None:
        lines.append("")
        lines.append(f"{title:<34}{'runs':>5}{'in':>9}{'cached':>9}{'out':>8}{'USD':>11}{'share':>7}")
        for r in rows[:top]:
            share = f"{r['share'] * 100:.0f}%" if r.get("share") is not None else "-"
            lines.append(
                f"{label(r)[:33]:<34}{r['runs']:>5}{tokens(r['tokens_in']):>9}{tokens(r['tokens_cached']):>9}"
                f"{tokens(r['tokens_out']):>8}{money(r['usd']):>11}{share:>7}"
            )
        if len(rows) > top:
            lines.append(f"... and {len(rows) - top} more")

    if b.get("by_harness"):
        block("By harness", b["by_harness"])
    block("By agent", b["by_agent"])
    def run_label(r: dict) -> str:
        if r["kind"] == "background":
            return f"{r['name']} {next(iter(r['agents']), '')} (bg)"
        if r.get("harness"):
            return f"{r['name']} {r['kind']}, {r['harness']}"
        return f"{r['name']} {r['kind']}, {r['project'].strip('-').split('-')[-1]}"

    block("By run (session or background task)", b["by_run"], run_label)
    block("By model", b["by_model"])
    if b["unpriced_models"]:
        lines.append("")
        lines.append("No price for: " + ", ".join(b["unpriced_models"]) + " (counted in tokens, not in USD).")
    lines.append("")
    if b["flags"]:
        for f in b["flags"]:
            lines.append("Flag: " + flag_line(f))
    else:
        lines.append("Flag: nothing today at %gx its usual or more." % max(v.env_float("VERNIER_SPEND_FLAG_X", 2.0), 1.0))
    lines.append("USD is list price (on a plan, what the same usage would cost on the API).")
    return "\n".join(lines)


def from_remote(rb: dict) -> dict:
    """GET /v1/meter/breakdown's answer in this report's shape."""
    names = ", ".join(r["name"] for r in rb.get("by_harness") or []) or "none yet"
    return {
        "period": rb["period_name"],
        "since": time.strftime("%Y-%m-%d %H:%M", time.localtime(rb["since"])),
        "complete": True,
        "prices": "Vernier API",
        "source": f"every harness on this account ({names})",
        "total": rb["total"],
        "by_harness": rb["by_harness"],
        "by_agent": rb["by_agent"],
        "by_run": rb["by_run"],
        "by_model": rb["by_model"],
        "unpriced_models": rb["unpriced_models"],
        "flags": rb["flags"],
    }


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    period = args[0] if args else "today"
    if "--local" not in argv and period in ("5h", "today", "7d"):
        import vernier_share as share  # imports this module: here, not at the top

        rb = share.remote_breakdown(period)
        if rb:
            b = from_remote(rb)
            print(json.dumps(b, indent=1) if "--json" in argv else text(b))
            return 0
    try:
        b = breakdown(period)
    except ValueError as e:
        print(f"Vernier: {e}")
        return 2
    print(json.dumps(b, indent=1) if "--json" in argv else text(b))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
