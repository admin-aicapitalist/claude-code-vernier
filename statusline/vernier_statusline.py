"""Vernier's status line: saves the plan windows and the session's list-price spend for the spend
check (hooks get neither), and prints them. Claude Code runs it after each answer.

    "statusLine": {"type": "command", "command": "python3 <plugin>/statusline/vernier_statusline.py"}
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))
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
    bits.append(f"USD {g['cost_usd']:.2f} list")
    rate, n = v.usd_per_pct(v.samples())
    if g["windows"]:
        bits.append(f"1% ~ USD {rate:.2f}" if rate else "learning 1%")
    print(" | ".join(bits))
    return 0


if __name__ == "__main__":
    sys.exit(main())
