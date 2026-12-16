"""Vernier's Claude Code hook: the spend check. Standard library only.

SessionStart: says the check is on, and where the plan's windows stand.
UserPromptSubmit: a prompt that runs a review-loop command (Ponytail's /ponytail-task-to-pr) gets
a whole-loop forecast (vernier_loop.py); Stop: a finished loop is kept, to learn its rounds.
PreToolUse on a review agent: the loop's round check (spent, left, findings), with the subagent's.
PreToolUse on Agent / Task: estimates the subagent (POST /v1/spend/estimate) and, on a fixed plan,
turns it into a share of the five-hour window with the USD per % learned on this machine; asks
before the window (with subagents just started) would pass VERNIER_LIMIT_ASK_AT. On pay per token,
the same against VERNIER_SPEND_CAP_USD. It also asks before every subagent while the weekly window
is past the mark, and after every VERNIER_LIMIT_SUBAGENTS_PER_PROMPT subagents from one prompt.
PreToolUse inside a subagent: counts its tool calls and asks past VERNIER_LIMIT_SUBAGENT_CALLS
(where no question can be shown, the subagent is told to stop and return what it has).
PreToolUse on any tool: asks once when a window passes the mark (and at 95% and 100%), with the
pace. Past 100% of a window, a plan with extra usage bills every request (Claude Code does not
say whether the plan has it), so every subagent is asked about in USD at list price.

Live (the default, `enforce` also works) asks; VERNIER_MODE=dry-run (or `shadow`) only notes. In default mode Claude Code shows the
ask. In auto mode it may not: on one Mac (Dec 4, v2.1.337) six asks were settled with no prompt,
while a Linux machine on the same version showed them. So in auto, bypassPermissions and dontAsk
the call is held instead (denied with the question): Claude asks in the chat, and the same call
made again within 10 minutes goes through. A broken check never stops a tool: the spend check fails open.
"""

from __future__ import annotations

import hashlib
import re

import json
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vernier_spend as v  # noqa: E402
import vernier_loop as loops  # noqa: E402
import vernier_runs as runs
import vernier_share as share  # noqa: E402

SUBAGENT_TOOLS = ("Agent", "Task")
# permission modes where a hook's "ask" may never reach the person (auto: settled with no prompt
# on a Mac, Dec 4, from its transcript)
NO_QUESTIONS = ("auto", "bypassPermissions", "dontAsk")
CALL = {"session_id": "unknown", "call": "", "mode": "", "prompt_id": None, "transcript": None}  # the tool call being checked (main)


def ask_at() -> float:
    return v.env_float("VERNIER_LIMIT_ASK_AT", 80)


def per_prompt() -> int:
    """Subagents one prompt may start before the check asks (then again at each further as many)."""
    return int(v.env_float("VERNIER_LIMIT_SUBAGENTS_PER_PROMPT", 5))


def calls_limit() -> int:
    """Tool calls one subagent may make before the check asks (then again at each further as many)."""
    return int(v.env_float("VERNIER_LIMIT_SUBAGENT_CALLS", 100))


def past_step(n: int, limit: int) -> bool:
    """True at limit+1, 2*limit+1, ...: the first call past the limit and each further limit."""
    return limit > 0 and n > limit and (n - 1) % limit == 0


def subagent_calls(inp: dict) -> dict | None:
    """A tool call made inside a subagent: count it, and past VERNIER_LIMIT_SUBAGENT_CALLS the
    subagent stays stopped until the person lets it go on. In default mode each call past the
    limit asks; a yes lets the next `limit` calls through, a no keeps asking (the answer is read
    from the subagent's own log: Claude Code tells hooks nothing of it). A subagent cannot put a
    question to the person, so in a mode that may not show questions every call past the limit is
    refused, with word to stop and return what it has. (Until 0.7.5 only one call in each `limit`
    was asked or refused, and a subagent that went on anyway was let through: checked Dec 6.)"""
    if inp.get("tool_name") in v.RETURN_TOOLS:  # handing back what it found: never counted or stopped
        return None
    limit = calls_limit()
    sid = inp.get("session_id") or "unknown"
    key = f"{sid}:{inp['agent_id']}"
    n = v.tally("calls", key)
    if not enforce():
        if not past_step(n, limit):
            return None
    elif limit <= 0 or not v.past_allowance(key, n, limit, v.subagent_log(inp)):
        return None
    who = inp.get("agent_type") or "subagent"
    msg = f"the {who} subagent has made {n - 1} tool calls (limit {limit} per subagent)."
    v.log({"event": "subagent_calls", "session_id": sid, "agent_type": who, "calls": n - 1})
    if enforce():
        v.asked_call(key, n, inp.get("tool_use_id"))
    if enforce() and CALL["mode"] in NO_QUESTIONS:
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": (
                    f"Vernier forecast: {msg} Stop here: make no more tool calls, and return "
                    "what you have found so far with a short note of what is left undone."
                ),
            }
        }
    return say(msg + " Let it go on?", ask=True)


DRY_RUN = ("dry-run", "dry run", "dryrun", "shadow")  # the mode values that only note


def enforce() -> bool:
    """Live (enforce) is the default (the founder, Dec 4); VERNIER_MODE or the installed `mode` may
    say dry-run (or shadow, its old name)."""
    return v.env("VERNIER_MODE").lower().replace("_", "-") not in DRY_RUN


def say(msg: str, ask: bool) -> dict | None:
    """An ask in enforce mode; a note to the person in shadow mode (or when nothing is asked). In a
    mode that may not show questions, the call is held: denied with the question for Claude to put
    to the person; the same call again within 10 minutes goes through."""
    if ask and enforce() and CALL["mode"] in NO_QUESTIONS:
        if v.held_before(CALL["session_id"], CALL["call"], CALL["prompt_id"], CALL["transcript"]):
            v.log({"event": "held_retry_allowed", "session_id": CALL["session_id"]})
            return {"systemMessage": f"Vernier forecast: you said go. {msg}"}
        v.hold(CALL["session_id"], CALL["call"], CALL["prompt_id"])
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": (
                    f"Vernier forecast, HOLD until the person says go: {msg} "
                    "Ask the person this question in the chat now and wait for their answer. "
                    "If they say yes, make exactly the same call again within 10 minutes and it "
                    "goes through (only after their answer: made again before it, it stays "
                    "held); if they say no, do not make it."
                ),
            }
        }
    if ask and enforce():
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "ask",
                "permissionDecisionReason": f"Vernier forecast: {msg}",
            }
        }
    prefix = "Vernier forecast (dry run, would ask): " if ask else "Vernier forecast: "
    return {"systemMessage": prefix + msg}


def session_start(inp: dict) -> dict | None:
    g = v.gauge(inp.get("session_id"), inp.get("transcript_path"))
    mode = "live" if enforce() else "dry run"
    cap = v.env("VERNIER_SPEND_CAP_USD")
    parts = [f"on ({mode})", account_line()]
    if g and g.get("windows"):
        fh = g["windows"].get("five_hour")
        if fh:
            parts.append(f"five-hour window {fh['pct']:.0f}% (resets {v.when(fh['resets_at'])})")
        sd = g["windows"].get("seven_day")
        if sd:
            parts.append(f"week {sd['pct']:.0f}%")
        past = fh and fh["pct"] >= ask_at()
        parts.append(f"{'already past' if past else 'asks before'} the {ask_at():.0f}% mark")
    elif cap:
        parts.append(f"burn plan USD {float(cap):.2f}")
    elif v.account().get("billing") != "subscription":
        parts.append(f"asks in USD{billed_to()}")
    elif v.account().get("entrypoint") == "claude-desktop":
        parts.append("the Desktop app gives the plugin no window numbers, so it asks in USD")
    else:
        parts.append("window not seen yet (the status line reports it after the first answer)")
    rate, src = v.known_rate()
    if v.account().get("billing") != "subscription":
        pass  # no plan window to measure
    elif rate:
        parts.append(f"1% of the window ~ USD {rate:.2f} list price ({src})")
    else:
        parts.append("still learning what 1% of your window costs")
    line = v.ensure_statusline()
    if line == "added":
        parts.append("status line turned on: your plan's usage shows at the bottom")
    elif line == "other":
        parts.append("you have your own status line; /vernier:setup switches it to Vernier's")
    if not v.env("VERNIER_API_KEY"):
        parts.append(key_help())
    if v.env("VERNIER_SPEND_FLAG").lower() != "off":
        import vernier_breakdown

        flag = vernier_breakdown.session_flag()
        if flag:
            parts.append(flag)
    if runs.enabled() and v.first_time("runs_notice"):
        parts.append(
            "to measure its forecast it sends numbers about each finished subagent (tokens, steps, "
            "type, model; never prompts, answers or paths) to the Vernier API; VERNIER_SEND_RUNS=off "
            "stops it (README, Run records)"
        )
    try:
        runs.maybe_send()
    except Exception as e:
        v.log({"event": "runs_error", "error": f"{type(e).__name__}: {e}"[:300]})
    v.log({"event": "session_start", "session_id": inp.get("session_id")})
    return {"systemMessage": "Vernier forecast " + "; ".join(parts) + "."}


def finish_line(w: dict, g: dict, sid: str) -> str:
    """Will what is running finish before the five-hour window runs out?"""
    left = max(100 - w["pct"], 0)
    mins = v.minutes_to(w["resets_at"])
    reset = f"resets {v.when(w['resets_at'])}" + (f", in {mins:.0f} min" if mins and mins > 0 else "")
    head = f"Five-hour window at {w['pct']:.0f}%, {left:.0f}% left ({reset})."
    work = v.in_flight(sid, g.get("cost_usd", 0.0))
    rate, _ = v.known_rate()
    pace = v.pace_pct_per_min(v.samples(), sid)
    tail = ""
    if pace and pace > 0:
        out_in = left / pace
        tail = f" At the current pace the limit comes in about {out_in:.0f} min"
        if mins and mins > out_in:
            tail += f", {mins - out_in:.0f} min before the reset."
        else:
            tail += ", after the reset."
    if not work:
        return head + " Nothing running in the background." + tail
    run = (
        f" Running: {work['n']} subagent(s), estimated USD {work['expected']:.2f}, "
        f"USD {work['spent']:.2f} spent so far"
    )
    if not rate:
        return head + run + "; still learning what 1% costs, so no answer on finishing yet." + tail
    need, need_high = work["left_expected"] / rate, work["left_high"] / rate
    run += f", about {need:.0f}% of the window to go"
    if need_high <= left:
        verdict = "Should finish, even on a long run."
    elif need <= left:
        verdict = f"Should finish; a long run (up to {need_high:.0f}%) would not."
    else:
        verdict = "Not likely to finish before the limit: switch to a cheaper model (/model sonnet) or stop a subagent."
    return head + run + ". " + verdict + tail


def window_marks(inp: dict, g: dict) -> dict | None:
    """Ask once when a window passes the mark (and 95%); windows passed together, in one ask."""
    sid = inp.get("session_id") or "unknown"
    lines = []
    for name in ("five_hour", "seven_day"):
        w = (g.get("windows") or {}).get(name)
        if not w:
            continue
        marks = [m for m in sorted({ask_at(), 95.0, 100.0}) if w["pct"] >= m]
        if not [m for m in marks if v.first_time(f"{name}:{w['resets_at']}:{m:g}")]:
            continue
        if w["pct"] >= 100:
            label = "Five-hour" if name == "five_hour" else "Weekly"
            lines.append(
                f"{label} window used up (resets {v.when(w['resets_at'])}). If your plan has extra "
                "usage, every request from now on is billed to it at API list prices."
            )
        elif name == "five_hour":
            lines.append(finish_line(w, g, sid))
        else:
            lines.append(f"Weekly window at {w['pct']:.0f}% (resets {v.when(w['resets_at'])}).")
        v.log({"event": "mark", "session_id": sid, "window": name, "pct": w["pct"]})
    if not lines:
        return None
    return say(" ".join(lines) + " Go on?", ask=True)


def cap_marks(inp: dict, g: dict) -> dict | None:
    cap = v.env_float("VERNIER_SPEND_CAP_USD", 0)
    if not cap:
        return None
    sid = inp.get("session_id") or "unknown"
    for mult in (1.0, 1.5, 2.0, 3.0):
        if g["cost_usd"] >= cap * mult and v.first_time(f"cap:{sid}:{mult:g}"):
            msg = f"this session has spent USD {g['cost_usd']:.2f}, over {'the' if mult == 1 else f'{mult:g}x the'} cap USD {cap:.2f}. Go on?"
            v.log({"event": "cap", "session_id": sid, "usd": g["cost_usd"]})
            return say(msg, ask=True)
    return None


def key_help(rejected: bool = False) -> str:
    """What a missing or refused Vernier key costs the person, and how to fix it, in one message."""
    signup = v.env("VERNIER_API_URL").rstrip("/") + "/signup"
    head = "your Vernier key was not accepted (wrong or revoked)" if rejected else "no Vernier key is set"
    return (
        f"{head}, so subagent costs are not forecast before they start and what 1% of your window "
        f"costs is not learned. Still working without it: the status line, the window warnings and "
        f"the call limits. To fix: get a free key at {signup}, then run /plugin configure "
        f"vernier@vernier and paste it (or set VERNIER_API_KEY)"
    )


def without_key(inp: dict, g: dict | None, sid: str, who: str) -> dict | None:
    """A subagent start with no Vernier key: no forecast, but a used-up window, a week past the
    mark and many subagents from one prompt still ask, as they do with a key."""
    fan_n = v.tally("prompts", f"{sid}:{inp.get('prompt_id') or ''}", CALL["call"])
    windows = windows_of(g)
    used_up = [w for w in windows.values() if w["pct"] >= 100] if (g or {}).get("plan") == "fixed" else []
    sd = windows.get("seven_day")
    lines = []
    if used_up:
        reset = min(v.when(w["resets_at"]) for w in used_up)
        lines.append(f"{who}: your plan's window is used up (resets {reset}). If your plan has extra usage, this subagent is billed to it at list price.")
    elif sd and ask_at() <= sd["pct"] < 100:
        lines.append(f"{who}: the weekly window is at {sd['pct']:.0f}% (resets {v.when(sd['resets_at'])}).")
    if past_step(fan_n, per_prompt()):
        lines.append(f"This is subagent {fan_n} from this one prompt (asks after every {per_prompt()}).")
    first = v.first_time(f"no-key:{sid}")
    v.log({"event": "subagent", "session_id": sid, "no_key": True, "asked": bool(lines), "fan_out": fan_n})
    if lines:
        return say(" ".join(lines) + (f" Not forecast: {key_help()}." if first else " Not forecast (no Vernier key).") + " Run it?", ask=True)
    return {"systemMessage": f"Vernier forecast: {key_help()}."} if first else None


def billed_to() -> str:
    """How this session's USD is paid, said with the dollars: real money on a key, cloud or
    gateway; list price as a measure on a plan whose windows the plugin cannot see."""
    a = v.account()
    return {
        "api": ", billed to your API key",
        "cloud": f", billed to your {a.get('label', 'cloud')} account",
        "gateway": ", billed through your gateway",
        "subscription": " at list price (this account's plan windows are not visible here)",
    }.get(a.get("billing"), " at list price (cannot tell which account this session runs on)")


def account_line() -> str:
    """For the session start: which account the check counts this session under."""
    a = v.account()
    where = {
        "host": "the Desktop app's account",
        "login": "the claude.ai login",
        "oauth_token": "an OAuth token (CLAUDE_CODE_OAUTH_TOKEN)",
        "api_key": "an API key",
        "api_key_helper": "an API key (apiKeyHelper)",
    }.get(a.get("source"), a.get("source") or "")
    if a.get("billing") == "unknown":
        return "cannot tell which account this session runs on, so nothing is shared with other sessions"
    return f"counted under {a.get('label') or a.get('billing')} ({where}, account {a.get('key')})"


def windows_of(g: dict | None) -> dict:
    return (g or {}).get("windows") or {}


def subagent(inp: dict, g: dict | None) -> dict | None:
    sid = inp.get("session_id") or "unknown"
    ti = inp.get("tool_input") or {}
    session_model = (g or {}).get("model") or v.transcript_model(inp.get("transcript_path"))
    part = v.subagent_part(ti, session_model)
    model = part["model"].split("/", 1)[1]
    parts = [part]
    cheaper = v.CHEAPER.get(model)
    if cheaper:
        parts.append({**v.subagent_part(ti, session_model, cheaper), "name": "cheaper"})
    if not v.env("VERNIER_API_KEY"):  # no call that can only fail: the limits still ask, in plain words
        return without_key(inp, g, sid, f"{part['name']} on {model}")
    try:
        est = v.api_estimate(parts)
    except urllib.error.HTTPError as e:
        why = {
            401: key_help(rejected=True),
            429: "a plan or rate limit was reached: ask Claude to show your Vernier account",
        }.get(e.code, f"the API answered {e.code}")
        v.log({"event": "api_error", "session_id": sid, "status": e.code})
        return {"systemMessage": f"Vernier forecast skipped: {why}."}
    mine = est["parts"][0]
    try:
        runs.keep_forecast(inp.get("tool_use_id"), part, mine)
    except Exception as e:  # run records never stop the check
        v.log({"event": "runs_error", "error": f"{type(e).__name__}: {e}"[:300]})
    if not mine.get("priced"):
        v.log({"event": "subagent", "session_id": sid, "unpriced": model})
        return {"systemMessage": f"Vernier forecast: no price for {model}; not estimated."}
    usd = mine["usd"]
    alt = est["parts"][1] if cheaper and est["parts"][1].get("priced") else None
    earlier = v.pending(sid, {"usd": usd["expected"], "name": part["name"]})
    fan_n = v.tally("prompts", f"{sid}:{inp.get('prompt_id') or ''}", CALL["call"])
    fan = past_step(fan_n, per_prompt())
    fan_msg = (
        f" This is subagent {fan_n} from this one prompt (asks after every {per_prompt()})."
        if fan
        else ""
    )
    sd = windows_of(g).get("seven_day")
    week = bool(sd) and ask_at() <= sd["pct"] < 100
    week_msg = f" The weekly window is at {sd['pct']:.0f}% (resets {v.when(sd['resets_at'])})." if week else ""
    v.start_work(sid, part["name"], usd, (g or {}).get("cost_usd", 0.0))
    earlier_usd = sum(r["usd"] for r in earlier)
    who = f"{part['name']} on {model}"
    plan = (g or {}).get("plan") or "tokens"
    windows = (g or {}).get("windows") or {}
    event = {"event": "subagent", "session_id": sid, "agent_type": part["agent"]["type"], "model": model, "usd": usd, "plan": plan}

    used_up = [w for w in windows.values() if w["pct"] >= 100]
    if plan == "fixed" and used_up:
        reset = min(v.when(w["resets_at"]) for w in used_up)
        msg = (
            f"{who}: your plan's window is used up (resets {reset}). If your plan has extra usage, "
            f"this subagent is billed to it: about USD {usd['expected']:.2f} at list price "
            f"({usd['low']:.2f} to {usd['high']:.2f} on a long run)."
        )
        if alt:
            msg += f" On {alt['model'].split('/', 1)[1]}: about USD {alt['usd']['expected']:.2f}."
        v.log({**event, "extra_usage": True, "asked": True})
        return say(msg + " Run it?", ask=True)

    if plan == "fixed" and windows.get("five_hour"):
        fh = windows["five_hour"]
        rate = v.keep_rate(est.get("window"))
        if not rate:
            v.log({**event, "learning": True})
            ask = fan or week
            return say(
                f"{who}: about USD {usd['expected']:.2f} list price ({usd['low']:.2f} to {usd['high']:.2f}). "
                f"Still learning what 1% of your window costs, so no share of it yet."
                + week_msg + fan_msg + (" Run it?" if ask else ""),
                ask=ask,
            )
        pr = v.pct_range(usd, rate)
        before = fh["pct"] + earlier_usd / rate
        after = before + pr["expected"]
        left = max(100 - before, 0)
        high = (
            f"more than the {left:.0f}% left" if pr["high"] > left else f"{pr['high']:.0f}%"
        )
        msg = (
            f"{who}: about {pr['expected']:.0f}% of your five-hour window "
            f"({pr['low']:.0f}% to {high} on a long run; USD {usd['expected']:.2f} list price). "
            f"The window is at {fh['pct']:.0f}%"
            + (f", {earlier_usd / rate:.0f}% more from {len(earlier)} subagent(s) just started" if earlier else "")
            + f"; after this about {after:.0f}% (resets {v.when(fh['resets_at'])})."
        )
        if alt:
            msg += f" On {alt['model'].split('/', 1)[1]}: about {alt['usd']['expected'] / rate:.0f}%."
        ask = after > ask_at() or week or fan
        v.log({**event, "pct_before": before, "pct_after": after, "asked": ask, "fan_out": fan_n})
        return say(msg + week_msg + fan_msg + (" Run it?" if ask else ""), ask=ask)

    cap = v.env_float("VERNIER_SPEND_CAP_USD", 0)
    spent = (g or {}).get("cost_usd", 0.0) + earlier_usd
    after = spent + usd["expected"]
    msg = (
        f"{who}: about USD {usd['expected']:.2f} ({usd['low']:.2f} to {usd['high']:.2f}){billed_to()}; "
        f"session so far USD {spent:.2f}, after this about USD {after:.2f}"
        + (f" against your cap USD {cap:.2f}." if cap else ".")
    )
    if alt:
        msg += f" On {alt['model'].split('/', 1)[1]}: about USD {alt['usd']['expected']:.2f}."
    ask = (bool(cap) and after > cap) or week or fan
    v.log({**event, "usd_before": spent, "usd_after": after, "asked": ask, "fan_out": fan_n})
    return say(msg + week_msg + fan_msg + (" Run it?" if ask else ""), ask=ask)


def loop_note(text: str) -> str:
    return text if text.endswith(".") else text + "."


def with_loop(out: dict | None, extra: dict | None) -> dict | None:
    """The subagent check's answer with the review loop's round check added: one message, an ask
    when either asks. A held (denied) call stays as it is."""
    if not extra:
        return out
    hso = (out or {}).get("hookSpecificOutput") or {}
    if hso.get("permissionDecision") == "deny":
        return out
    asked = hso.get("permissionDecision") == "ask"
    prior = hso.get("permissionDecisionReason") or (out or {}).get("systemMessage") or ""
    prior = re.sub(r"^Vernier (?:spend check|forecast)(?: \((?:shadow|dry run), would ask\))?: ", "", prior)
    prior = prior.replace(" Run it?", "")
    msg = " ".join(x for x in (loop_note(extra["message"]), prior) if x)
    ask = asked or extra["ask"]
    return say(msg + (" Go on?" if ask else ""), ask=ask)


def prompt_submit(inp: dict) -> dict | None:
    """UserPromptSubmit: a prompt that runs a review-loop command gets the whole-loop forecast
    (shown, and given to Claude as context so it can say it). A prompt cannot be asked about, so
    over the mark it says so and the first review agent asks."""
    g = v.gauge(inp.get("session_id"), inp.get("transcript_path"))
    try:
        f = loops.on_prompt(inp, g)
    except urllib.error.HTTPError as e:
        v.log({"event": "api_error", "session_id": inp.get("session_id"), "status": e.code})
        return {"systemMessage": f"Vernier review loop forecast skipped: the API answered {e.code}."}
    if not f:
        return None
    text = "Vernier forecast: " + loop_note(f["message"]) + (" Past your ask mark: the first review agent will ask." if f["ask"] else "")
    return {"systemMessage": text, "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}


def with_plan_line(out: dict | None, line: str) -> dict:
    """The prompt's hook answer with the API's line about the plan added to Claude's context."""
    out = out or {}
    h = out.setdefault("hookSpecificOutput", {"hookEventName": "UserPromptSubmit"})
    h["additionalContext"] = (h.get("additionalContext", "") + "\n\n[" + line + "]").strip()
    return out


def main() -> int:
    try:
        inp = json.load(sys.stdin)
    except ValueError:
        return 0
    out = None
    try:
        event = inp.get("hook_event_name")
        if event == "SessionStart":
            out = session_start(inp)
            share.maybe_share(inp.get("session_id"))
        elif event == "UserPromptSubmit":
            out = prompt_submit(inp)
            share.maybe_share(inp.get("session_id"))
            line = share.context_for(inp.get("session_id"))
            if line:
                out = with_plan_line(out, line)
        elif event == "Stop":
            loops.on_stop(inp)
            share.maybe_share(inp.get("session_id"))
        elif event == "SubagentStop":
            share.maybe_share(inp.get("session_id"))
            v.stop_work(inp.get("session_id") or "unknown", v.known_type(inp.get("agent_type")))
            try:
                runs.on_subagent_stop(inp, v.gauge(inp.get("session_id"), inp.get("transcript_path")))
            except Exception as e:  # run records never stop anything
                v.log({"event": "runs_error", "error": f"{type(e).__name__}: {e}"[:300]})
        elif event == "PreToolUse":
            sid = inp.get("session_id") or "unknown"
            call = json.dumps([inp.get("tool_name"), inp.get("tool_input")], sort_keys=True)
            CALL.update(
                session_id=sid,
                call=hashlib.sha256(call.encode()).hexdigest()[:16],
                mode=inp.get("permission_mode") or "",
                prompt_id=inp.get("prompt_id"),
                transcript=inp.get("transcript_path"),
            )
            note = out = None
            if v.first_time(f"statusline:{sid}") and v.ensure_statusline() == "added":
                # installed mid-session: no start hook ran, so the first tool call turns it on
                v.log({"event": "statusline_added", "session_id": sid})
                note = (
                    "Vernier: status line turned on; your plan's usage shows at the bottom "
                    "after the next answer."
                )
            g = v.gauge(inp.get("session_id"), inp.get("transcript_path"))
            if inp.get("agent_id"):  # a tool call made inside a subagent
                out = subagent_calls(inp)
            if out is None and inp.get("tool_name") in SUBAGENT_TOOLS:
                try:
                    extra = loops.on_agent(inp, g)
                except Exception as e:  # the loop check fails open: the subagent check still runs
                    v.log({"event": "loop_error", "error": f"{type(e).__name__}: {e}"[:300]})
                    extra = None
                out = with_loop(subagent(inp, g), extra)
                decision = ((out or {}).get("hookSpecificOutput") or {}).get("permissionDecision")
                if decision == "deny":  # held: it did not start
                    ti = inp.get("tool_input") or {}
                    name = v.known_type(ti.get("subagent_type"))  # as subagent_part names it
                    v.stop_work(sid, name)
                    v.unpend(sid, name)
            elif out is None and g and g.get("windows"):
                out = window_marks(inp, g)
            elif out is None and g:
                out = cap_marks(inp, g)
            if note:
                out = out or {}
                out["systemMessage"] = " ".join(x for x in (note, out.get("systemMessage")) if x)
    except Exception as e:  # fail open: a broken spend check never stops a tool
        v.log({"event": "error", "error": f"{type(e).__name__}: {e}"[:300]})
        out = {"systemMessage": f"Vernier forecast skipped ({type(e).__name__})."}
    if out:
        sys.stdout.write(json.dumps(out) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
