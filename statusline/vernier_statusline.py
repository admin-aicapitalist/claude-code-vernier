"""Vernier's status line: saves the plan windows and the session's list-price spend for the spend
check (hooks get neither), and prints them. Claude Code runs it after each answer.

    "statusLine": {"type": "command", "command": "python3 ~/.vernier/claude-code/bin/vernier_statusline.py"}

(`/vernier:setup` adds it; the SessionStart hook keeps that copy current.)
"""

import json
import sys
from pathlib import Path

_here = Path(__file__).resolve().parent
sys.path[:0] = [str(_here), str(_here.parent / "hooks")]  # the stable copy, or the plugin folder
import vernier_spend as v  # noqa: E402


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
    for key, label in (("five_hour", "5h"), ("seven_day", "7d")):
        w = g["windows"].get(key)
        if w:
            bits.append(f"{label} {w['pct']:.0f}%" + (f" (resets {v.when(w['resets_at'])})" if key == "five_hour" else ""))
    used_up = any(w["pct"] >= 100 for w in g["windows"].values())
    try:
        v.read_usage_soon(used_up)
        credits = v.usage_page().get("credits")
    except Exception:  # a broken part never blanks the line
        credits = None
    if credits and used_up:
        # past a window's limit Claude Code goes on with usage credits: say so, or "0%" looks free
        bits.append(f"credits USD {credits['spent']:.2f} of {credits['limit']:.0f}" + " (in use)")
    bits.append(f"USD {g['cost_usd']:.2f} list")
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
