"""Vernier's status line: saves the plan windows and the session's list-price spend for the spend
check (hooks get neither), and prints them. Claude Code runs it after each answer.

    "statusLine": {"type": "command", "command": "python3 ~/.vernier/claude-code/bin/vernier_statusline.py"}

(`/vernier:setup` adds it; the SessionStart hook keeps that copy current.)
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

_here = Path(__file__).resolve().parent
sys.path[:0] = [str(_here), str(_here.parent / "hooks")]  # the stable copy, or the plugin folder
import vernier_spend as v  # noqa: E402


def extra_usage(data: dict, g: dict) -> list[str]:
    """Past any limit (five-hour, weekly, or a per-model week such as Fable's) Claude Code goes on
    with extra usage, billed at API prices, while the line can read "5h 0%": say so, with what it
    stands at and what this session has added since. Claude Code gives the status line no extra
    usage figures; a gateway's spend limit comes in `rate_limits.spend_limit`, otherwise the
    figures come from the /usage page, read in the background."""
    spend = ((data.get("rate_limits") or {}).get("spend_limit")) or {}
    if spend.get("limit_usd"):
        return [f"spend USD {float(spend.get('used_usd') or 0):.2f} of {float(spend['limit_usd']):.0f}"]
    page = v.usage_page()
    fresh = time.time() - page.get("ts", 0) < 6 * 3600
    weeks = page.get("weeks", {}) if fresh else {}
    used_up = any(w["pct"] >= 100 for w in g["windows"].values()) or any(p >= 100 for p in weeks.values())
    if g["windows"]:  # a session on a plan: its /usage page has the plan's numbers
        v.read_usage_soon(used_up)
    if not used_up:
        return []
    since = v.extra_since(g["session_id"] or "unknown", g["cost_usd"])
    session = f"; this session ~USD {g['cost_usd'] - since:.2f}"
    extra = page.get("credits")
    if not extra:
        return [f"extra usage (in use{session})"]
    return [f"extra usage USD {extra['spent']:.2f} of {extra['limit']:.0f} (in use{session})"]


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    try:
        g = v.save_gauge(data)
    except Exception as e:  # the status line must always print something
        print(f"vernier: {type(e).__name__}")
        return 0
    name = (data.get("model") or {}).get("display_name") or g["model"]
    bits = [name]
    try:
        a = v.account()
        billing = g.get("billing") or a.get("billing")
        if billing == "subscription":  # Claude Code's windows say plan, whatever was guessed
            label = a.get("label") if a.get("billing") == "subscription" and a.get("label") else "plan"
        else:
            label = a.get("label")
        if label:
            bits.append(label)
    except Exception:  # a broken part never blanks the line
        billing = None
    for key, label in (("five_hour", "5h"), ("seven_day", "7d")):
        w = g["windows"].get(key)
        if w:
            bits.append(f"{label} {w['pct']:.0f}%" + (f" (resets {v.when(w['resets_at'])})" if key == "five_hour" else ""))
    try:
        bits += extra_usage(data, g)
    except Exception:  # a broken part never blanks the line
        pass
    paid = billing in ("api", "cloud", "gateway")  # real money, not a measure of plan use
    bits.append(f"session cost USD {g['cost_usd']:.2f}" + (" (billed)" if paid else ""))
    try:
        rate, _ = v.known_rate()  # what 1% of the window costs, as the API last said
    except Exception:  # a broken part never blanks the line
        rate = None
    if g["windows"]:
        bits.append(f"1% ~ USD {rate:.2f}" if rate else "learning 1%")
    print(" | ".join(bits))
    return 0


if __name__ == "__main__":
    sys.exit(main())
