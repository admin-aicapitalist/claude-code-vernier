"""Vernier's MCP server for Claude Code: your numbers, when you ask for them. Standard library only.

Ask Claude things like "how many Vernier evals have I used this month?" or "what did the cost
forecast say today?" and it calls these tools:

- vernier_account: your plan, this month's evals and model evals against the plan's limits,
  when they start again, and the upgrade link (GET /v1/account);
- vernier_verdicts: readings per agent and per eval over a period (GET /v1/stats);
- vernier_recent_verdicts: the latest readings, one line each (GET /v1/receipts);
- vernier_spend_history: what the cost forecast estimated and asked on this machine (its local log);
- vernier_spend_breakdown: what was actually spent per agent, per run and per model, from Claude
  Code's transcripts on this machine (read here; only the price list is fetched).

Speaks MCP over stdio (one JSON-RPC message per line). The key comes from the plugin's settings.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))
import vernier_breakdown  # noqa: E402
import vernier_spend as v  # noqa: E402

PROTOCOL = "2025-06-18"
# the public words for the API's wire values (verdict and mode stay as the API sends them)
SIGNALS = {"ALLOW": "GO", "BLOCK": "HOLD", "ESCALATE": "ASK", "ABSTAIN": "NO READING"}
MODES = {"enforce": "live", "shadow": "dry run"}
VERSION = "0.4.0"

TOOLS = [
    {
        "name": "vernier_account",
        "description": "The Vernier account: plan, evals and model evals used this month against "
        "the plan's limits, the date they start again, and the upgrade link.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "vernier_verdicts",
        "description": "Vernier readings per agent and per eval over a period: how many were "
        "GO, HOLD, ASK (a person signs off) or NO READING.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "since": {
                    "type": "string",
                    "description": "Nd for the last N days (default 7d), or an ISO date.",
                }
            },
        },
    },
    {
        "name": "vernier_recent_verdicts",
        "description": "The latest Vernier readings, newest first: when, agent, action, reading "
        "and why.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                "only": {
                    "type": "string",
                    "enum": ["all", "stopped", "allow"],
                    "description": "stopped: held (HOLD) or asked (ASK) only.",
                    "default": "all",
                },
                "agent": {"type": "string", "description": "One agent, by name."},
            },
        },
    },
    {
        "name": "vernier_spend_history",
        "description": "What the Vernier cost forecast estimated for subagents on this machine and "
        "when it asked before one ran, over the last days.",
        "inputSchema": {
            "type": "object",
            "properties": {"days": {"type": "number", "default": 1, "minimum": 0.1}},
        },
    },
    {
        "name": "vernier_spend_breakdown",
        "description": "What Claude Code actually spent on this machine, per agent (the main thread "
        "and each subagent type), per run (a session, a claude -p job, a background task) and per "
        "model, in tokens and list-price USD; each table adds up to the same total. Flags an agent "
        "type or run that cost at least twice its usual today. format text is a ready table to "
        "show as is.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "period": {
                    "type": "string",
                    "description": "5h (the current five-hour window), today, 7d, <N>h or <N>d.",
                    "default": "today",
                },
                "format": {"type": "string", "enum": ["text", "json"], "default": "text"},
            },
        },
    },
]


def setting(name: str) -> str:
    """VERNIER_* (filled from the plugin's settings by .mcp.json), else the plugin option, else
    the default. An unfilled ${user_config...} placeholder counts as unset."""
    option = "CLAUDE_PLUGIN_OPTION_" + v.OPTIONS.get(name, "")
    for val in (os.environ.get(name, ""), os.environ.get(option, "")):
        if val and not val.startswith("${"):
            return val
    return v.DEFAULTS.get(name, "")


def get(path: str, params: dict | None = None) -> dict:
    key, base = setting("VERNIER_API_KEY"), setting("VERNIER_API_URL")
    if not key:
        raise RuntimeError(
            "this needs a Vernier API key, which is optional: get a free one at "
            + base.rstrip("/")
            + "/signup and add it with /plugin configure vernier@vernier. Without a key, "
            "vernier_spend_history and vernier_spend_breakdown still work"
        )
    q = {k: val for k, val in (params or {}).items() if val not in (None, "")}
    url = base.rstrip("/") + path + ("?" + urllib.parse.urlencode(q) if q else "")
    req = urllib.request.Request(url, headers={"X-API-Key": key})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("detail") or ""
        except ValueError:
            detail = ""
        why = {401: "the API key was not accepted: run /plugin configure vernier@vernier"}
        raise RuntimeError(why.get(e.code, f"the Vernier API answered {e.code} {detail}")) from None


def account(_: dict) -> dict:
    return get("/v1/account")


def verdicts(args: dict) -> dict:
    return get("/v1/stats", {"since": args.get("since") or "7d"})


def recent(args: dict) -> dict:
    limit = max(1, min(int(args.get("limit") or 20), 100))
    out = get(
        "/v1/receipts",
        {"limit": limit, "verdict": args.get("only") or "all", "agent": args.get("agent")},
    )
    rows = []
    for r in out.get("receipts", []):
        why = [
            x if isinstance(x, str) else x.get("message") or x.get("atom")
            for x in r.get("violations") or []
        ]
        rows.append(
            {
                "when": r.get("created_at"),
                "agent": r.get("agent"),
                "tool": r.get("tool"),
                "verdict": r.get("verdict"),
                "signal": SIGNALS.get(str(r.get("verdict") or "").upper(), "NO READING"),
                "mode": MODES.get(r.get("mode"), r.get("mode")),
                "why": [w for w in why if w],
                "missing_evidence": r.get("missing_evidence") or [],
                "receipt_id": r.get("receipt_id"),
            }
        )
    return {"verdicts": rows, "shown": len(rows), "summary": out.get("summary")}


def spend_history(args: dict) -> dict:
    days = float(args.get("days") or 1)
    since = time.time() - days * 86400
    path = v.state_dir() / "log.jsonl"
    events = []
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("ts", 0) >= since and e.get("event") in ("subagent", "mark", "cap"):
                e["when"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(e.pop("ts")))
                events.append(e)
    subs = [e for e in events if e["event"] == "subagent" and "usd" in e]
    total = sum(e["usd"].get("expected", 0) for e in subs)
    return {
        "days": days,
        "subagents_estimated": len(subs),
        "estimated_usd_list_price": round(total, 2),
        "asked": sum(1 for e in events if e.get("asked") or e["event"] in ("mark", "cap")),
        "events": events[-50:],
    }


def spend_breakdown(args: dict) -> dict:
    b = vernier_breakdown.breakdown(str(args.get("period") or "today"))
    if (args.get("format") or "text") == "json":
        return b
    return {"text": vernier_breakdown.text(b)}


HANDLERS = {
    "vernier_account": account,
    "vernier_verdicts": verdicts,
    "vernier_recent_verdicts": recent,
    "vernier_spend_history": spend_history,
    "vernier_spend_breakdown": spend_breakdown,
}


def handle(msg: dict) -> dict | None:
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:  # a notification
        return None
    if method == "initialize":
        result = {
            "protocolVersion": (msg.get("params") or {}).get("protocolVersion") or PROTOCOL,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "vernier", "version": VERSION},
        }
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        p = msg.get("params") or {}
        fn = HANDLERS.get(p.get("name"))
        if fn is None:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "no such tool"}}
        try:
            text, err = json.dumps(fn(p.get("arguments") or {}), indent=1), False
        except Exception as e:  # the answer says what went wrong; the server keeps running
            text, err = f"Vernier: {e}", True
        result = {"content": [{"type": "text", "text": text}], "isError": err}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "not found"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            out = handle(json.loads(line))
        except ValueError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        if out is not None:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
