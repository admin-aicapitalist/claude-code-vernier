"""Review loops: a whole-loop forecast before the loop starts, and a check at every round.

A review loop is code written once, then reviewed by a fresh agent and fixed, round after round,
until a reviewer finds nothing (Ponytail's /ponytail-task-to-pr: up to 10 rounds, unattended).
The subagent check sees one reviewer at a time; this sees the loop.

- Start: a prompt that runs a known loop command (LOOP_COMMANDS), or, for any other loop, the
  second review agent in one session on the same PR or branch (then the forecast is for the rest).
- Forecast: the write turn, plus rounds x (one review agent + one fix turn on the main thread),
  priced by POST /v1/spend/estimate. The rounds are learned from this machine's finished loops
  (median, 10th and 90th percentile); until LOOP_HISTORY_MIN loops have finished, a flat prior
  over 1 to 10 rounds, said so.
- Each round from the second: what the loop has spent so far (read from the session's own
  transcripts, so it works in `claude -p` too, where no status line runs), the forecast for the
  rest, and the findings this round against the last. It asks when the loop has spent more than
  its expected forecast, or when the findings did not drop for two rounds.
- Several loops open at once (in one session or several) count together against the window.
- At the end (a reviewer found nothing, or the session stopped) the loop is kept in
  loops-history.json: its rounds and its cost per part, for the next forecast.

Standard library only. State: loops.json (open loops), loops-history.json (finished ones).
"""

from __future__ import annotations

import json
import re
import statistics
import time
from pathlib import Path

import vernier_spend as v

LOOP_COMMANDS = ("ponytail-task-to-pr",)  # slash commands that run a write-review-fix loop
MAX_ROUNDS = 10  # Ponytail's own limit; the flat prior's top
LOOP_HISTORY_MIN = 3  # finished loops before the rounds are learned, not the flat prior
OPEN_S = 6 * 3600  # an open loop with no word for this long is dropped
REVIEW = re.compile(r"\breview\b", re.I)
TARGET = re.compile(r"(?:pull request|\bPR\b|/pull/\d+|\bbranch\b|\bdiff\b)", re.I)
PR_URL = re.compile(r"https://github\.com/[^/\s`'\"]+/[^/\s`'\"]+/pull/\d+")
ROUND = re.compile(r"\bround\s*`?(\d+)", re.I)


# ---------- state ----------
def _open() -> dict:
    now = time.time()
    rows = v.read_json(v.state_dir() / "loops.json", {})
    return {k: r for k, r in rows.items() if now - r.get("seen", r["ts"]) <= OPEN_S}


def _save(rows: dict) -> None:
    v.write_json(v.state_dir() / "loops.json", rows)


def finished() -> list[dict]:
    return v.read_json(v.state_dir() / "loops-history.json", [])


# ---------- what was spent ----------
def spent_since(transcript: str | None, since: float) -> float | None:
    """List-price USD of the session's model responses since `since`: the main thread and every
    subagent it ran (their logs sit beside it). None when it cannot be priced."""
    if not transcript:
        return None
    import vernier_breakdown as b

    table, _ = b.prices()
    if not table:
        return None
    main = Path(transcript)
    files = [main] + sorted((main.parent / main.stem / "subagents").glob("agent-*.jsonl"))
    total, seen = 0.0, set()
    for f in files:
        try:
            rows = b.read_file(f)["rows"]
        except OSError:
            continue
        for r in rows:
            if r[b.TS] + 1 < since or r[b.ID] in seen:
                continue
            seen.add(r[b.ID])
            total += b.usd(r, table) or 0.0
    return total


def last_context_tokens(transcript: str | None) -> int | None:
    """The size of the main thread's last request (input, cache write and cache read): what a turn
    on the main thread sends at least, from here on."""
    if not transcript:
        return None
    import vernier_breakdown as b

    try:
        rows = b.read_file(Path(transcript))["rows"]
    except OSError:
        return None
    if not rows:
        return None
    r = rows[-1]
    return int(r[b.IN] + r[b.CW5] + r[b.CW1] + r[b.CR])


def tool_result_text(transcript: str | None, tool_use_id: str | None) -> str | None:
    """What a tool call (a review agent) answered, from the main thread's log."""
    if not transcript or not tool_use_id:
        return None
    try:
        lines = Path(transcript).read_text(errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if tool_use_id not in line or '"tool_result"' not in line:
            continue
        try:
            content = (json.loads(line).get("message") or {}).get("content")
        except ValueError:
            continue
        for blk in content if isinstance(content, list) else []:
            if isinstance(blk, dict) and blk.get("type") == "tool_result" and blk.get("tool_use_id") == tool_use_id:
                c = blk.get("content")
                if isinstance(c, list):
                    return "\n".join(str(x.get("text", "")) for x in c if isinstance(x, dict))
                return str(c or "")
    return None


def agent_file(transcript: str | None, tool_use_id: str | None) -> Path | None:
    """The log of the subagent a tool call started: its .meta.json names the call (toolUseId)."""
    if not transcript or not tool_use_id:
        return None
    main = Path(transcript)
    for meta in (main.parent / main.stem / "subagents").glob("agent-*.meta.json"):
        if v.read_json(meta, {}).get("toolUseId") == tool_use_id:
            return meta.with_name(meta.name[: -len(".meta.json")] + ".jsonl")
    return None


def answer_text(transcript: str | None, tool_use_id: str | None) -> str | None:
    """What a review agent answered. A background agent (Ponytail's reviewers run so) answers in
    its own log, later than the call's result (which only says it started): its last text, when
    it has finished; else the call's result in the main thread."""
    f = agent_file(transcript, tool_use_id)
    if f:
        meta = v.read_json(f.with_name(f.stem + ".meta.json"), {})
        last = None
        try:
            for line in f.read_text(errors="replace").splitlines():
                if '"text"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if d.get("type") == "assistant":
                    for blk in (d.get("message") or {}).get("content") or []:
                        if isinstance(blk, dict) and blk.get("type") == "text" and blk.get("text", "").strip():
                            last = blk["text"]
        except OSError:
            last = None
        if meta.get("requestShape") == "background":
            return last if meta.get("finished") else None
        if last:
            return last
    return tool_result_text(transcript, tool_use_id)


def findings(text: str | None) -> int | None:
    """How many findings a reviewer reported, from its answer in plain words: "no findings",
    "3 findings", "Must fix: 2, Should fix: 1", "2 must fix". Counts by group win over a total;
    None when it does not say."""
    if text is None:
        return None
    t = text.replace("*", "")
    groups = {}
    for name in ("must", "should", "nice"):
        word = {"must": r"must[ -]fix", "should": r"should[ -]fix", "nice": r"nice[ -]to[ -]have"}[name]
        m = (
            re.search(r"(\d+)[ \t]+" + word, t, re.I)  # "2 must fix"
            or re.search(word + r"[ \t]*(?:\([^)]*\))?[ \t]*[:=][ \t]*(\d+)", t, re.I)  # "Must fix: 2"
            or re.search(word + r"[ \t]*[,(]?[ \t]*(\d+)\b", t, re.I)  # "Must fix 0, Should fix 1", "Must fix (1)"
        )
        if m:
            groups[name] = int(m.group(1))
    if groups:
        return sum(groups.values())
    m = re.search(r"(\d+)[ \t]+(?:findings?|issues?)\b", t, re.I) or re.search(r"\bfindings?[ \t]*[:=][ \t]*(\d+)", t, re.I)
    if m:
        return int(m.group(1))
    if re.search(r"\b(no findings|nothing (?:left|found|to fix))\b", t, re.I):
        return 0
    return None


# ---------- the forecast ----------
def rounds_prior(repo: str | None) -> dict:
    """Expected rounds: from this machine's finished loops (the same repo first, when there are
    enough), else a flat prior over 1 to MAX_ROUNDS."""
    rows = [r for r in finished() if r.get("rounds")]
    same = [r for r in rows if repo and r.get("repo") == repo]
    use = same if len(same) >= LOOP_HISTORY_MIN else rows
    if len(use) < LOOP_HISTORY_MIN:
        return {"low": 1, "expected": (1 + MAX_ROUNDS) / 2, "high": MAX_ROUNDS, "source": f"a guess until {LOOP_HISTORY_MIN} review loops have finished on this machine"}
    n = sorted(r["rounds"] for r in use)
    q = statistics.quantiles(n, n=10, method="inclusive") if len(n) > 1 else [n[0]] * 9
    # the low end is always one round: any loop can end at its first review
    return {"low": 1, "expected": statistics.median(n), "high": min(MAX_ROUNDS, max(q[-1], statistics.median(n))), "source": f"as your last {len(n)} review loops on this machine needed"}


LOOP_PART_MIN = 1  # finished loops before a part's steps and sizes are this machine's own
PARTS = ("write", "review", "fix")


def learned_part(kind: str, model: str) -> dict | None:
    """A part's steps and sizes per run (median) on this machine's finished loops: the same model
    first, else any (steps travel across models better than dollars)."""
    rows = [r for r in finished() if ((r.get("parts") or {}).get(kind) or {}).get("steps")]
    same = [r for r in rows if r.get("model") == model]
    use = same if len(same) >= LOOP_PART_MIN else rows
    if len(use) < LOOP_PART_MIN:
        return None
    ps = [r["parts"][kind] for r in use]
    return {
        "steps": max(1, round(statistics.median(p["steps"] for p in ps))),
        "prompt_tokens": round(statistics.median(p["first"] for p in ps)),
        "output_tokens_per_step": round(statistics.median(p["out_per_step"] for p in ps)),
        "cache_share": round(statistics.median(cs), 3) if (cs := [p["cache_share"] for p in ps if p.get("cache_share") is not None]) else None,
        "source": f"{len(use)} finished loop(s) on this machine",
    }


def machine_agents(model: str) -> dict | None:
    """This machine's general-purpose subagent runs on the model (median steps and sizes), the
    cold start before any loop has finished. The API's own step forecast leaves the machine's
    median steps out (by design of its frozen model), so they are sent as the steps."""
    h = v.history_summary("general-purpose", model, None)
    if h.get("runs", 0) < v.HISTORY_MIN or not h.get("median_steps"):
        return None
    return {
        "steps": max(1, round(h["median_steps"])),
        "prompt_tokens": h.get("first_request_tokens"),
        "output_tokens_per_step": h.get("output_tokens_per_step"),
        "source": f"this machine's last {h['runs']} general-purpose runs on {model}",
    }


def parts(task_chars: int, review_chars: int, model: str, context: int | None) -> tuple[list[dict], dict]:
    """The three parts sent to the estimate, one run each: the write turn, one review agent and
    one fix turn. Steps and sizes come from this machine's finished loops, else from its
    general-purpose runs, else the API forecasts them from the prompt (the task as the person wrote
    it, not the loop command's instructions). The main thread's parts start from the session's
    context at least. Returns the parts and where each came from."""
    out, sources = [], {}
    cold = machine_agents(model)
    for kind in PARTS:
        part = {"name": kind, "model": f"anthropic/{model}"}
        known = learned_part(kind, model) or cold
        if known and known.get("prompt_tokens") and known.get("output_tokens_per_step"):
            part.update({k: known[k] for k in ("steps", "prompt_tokens", "output_tokens_per_step")})
            if known.get("cache_share") is not None:
                part["cache_share"] = known["cache_share"]
            sources[kind] = known["source"]
        else:
            chars = task_chars if kind == "write" else review_chars
            part["agent"] = {"type": "general-purpose", "prompt_chars": max(chars, 1), "thoroughness": None, "history": {"runs": 0}}
            sources[kind] = "the API's forecast for a general-purpose agent"
        if context and kind != "review" and part.get("prompt_tokens", 0) < context:
            part["prompt_tokens"] = context  # the main thread sends its whole conversation
        out.append(part)
    return out, sources


def combine(per: dict, rounds: dict) -> dict:
    """The loop's low, expected and high USD: the write turn, then each round a review agent and
    the fix turn after it (the last one: the report)."""
    out = {}
    for k in ("low", "expected", "high"):
        out[k] = per["write"][k] + rounds[k] * (per["review"][k] + per["fix"][k])
    return out


def forecast(task_chars: int, model: str, transcript: str | None, repo: str | None, review_chars: int = 1500) -> dict:
    """The whole loop before it starts: USD low, expected and high, the rounds, and the per-part
    numbers (one run each) as the API priced them."""
    ps, sources = parts(task_chars, review_chars, model, last_context_tokens(transcript))
    est = v.api_estimate(ps)
    per = {}
    for p in est["parts"]:
        if not p.get("priced"):
            raise LookupError(f"no price for {model}")
        per[p["name"]] = dict(p["usd"])
    rounds = rounds_prior(repo)
    return {"usd": combine(per, rounds), "rounds": rounds, "per": per, "sources": sources, "window": est.get("window")}


# ---------- messages ----------
def usd(x: float) -> str:
    """Three decimals under USD 0.10 (a Haiku loop costs cents), else two."""
    return f"{x:.3f}" if abs(x) < 0.1 else f"{x:.2f}"


def money(u: dict) -> str:
    return f"about USD {usd(u['expected'])} at list price"


def pct(x: float) -> str:
    """A share of the window: one decimal under 10%, so a small loop does not read as 0%."""
    return f"{x:.1f}%" if x < 10 else f"{x:.0f}%"


def share(u: dict, rate: float | None) -> str:
    if not rate:
        return ""
    return f"about {pct(u['expected'] / rate)} of your five-hour window, "


def others_left(key: str, rate: float | None) -> float:
    """What the other open loops (any session) are still expected to spend, in USD."""
    return sum(max(r["forecast"]["expected"] - r.get("spent", 0.0), 0.0) for k, r in _open().items() if k != key and r.get("forecast"))


# ---------- events ----------
def command_in(prompt: str) -> str | None:
    for c in LOOP_COMMANDS:
        if re.search(r"(?:^|\s)/(?:[\w-]+:)?" + re.escape(c) + r"\b", prompt or ""):
            return c
    return None


def repo_of(cwd: str | None) -> str | None:
    return Path(cwd).name if cwd else None


def on_prompt(inp: dict, g: dict | None) -> dict | None:
    """UserPromptSubmit: a prompt that runs a loop command gets the whole-loop forecast."""
    prompt = str(inp.get("prompt") or "")
    cmd = command_in(prompt)
    if not cmd:
        return None
    sid = inp.get("session_id") or "unknown"
    model = (g or {}).get("model") or v.transcript_model(inp.get("transcript_path")) or v.model_id(v.env("VERNIER_LOOP_MODEL")) or "claude-sonnet-5-5"
    key = f"{sid}:{time.time():.0f}"
    return start(key, sid, inp, prompt, model, g, cmd, round_now=0)


def start(key: str, sid: str, inp: dict, task: str, model: str, g: dict | None, how: str, round_now: int) -> dict | None:
    if not v.env("VERNIER_API_KEY"):
        return None
    repo = repo_of(inp.get("cwd"))
    f = forecast(len(task), model, inp.get("transcript_path"), repo)
    rate = v.keep_rate(f.get("window")) or v.known_rate()[0]
    now = time.time()
    loop = {
        "ts": now, "seen": now, "session_id": sid, "repo": repo, "how": how, "model": model,
        "transcript": inp.get("transcript_path"), "target": None, "forecast": f["usd"],
        "rounds_forecast": f["rounds"], "per": f["per"], "rounds": [], "spent": 0.0,
        "start_round": round_now,
    }
    rows = _open()
    rows[key] = loop
    _save(rows)
    v.start_work(sid, "review loop", f["usd"], (g or {}).get("cost_usd", 0.0))
    event = {"event": "loop_forecast", "session_id": sid, "loop": key, "repo": repo, "how": how, "model": model, "usd": f["usd"], "rounds": f["rounds"], "per": f["per"], "sources": f["sources"], "usd_per_pct": rate}
    r = f["rounds"]
    msg = (
        f"review loop ({how}) on {model}: the whole loop should cost {share(f['usd'], rate)}{money(f['usd'])}. "
        f"It writes the code, then runs about {r['expected']:g} review rounds ({r['source']}); "
        f"each round is a review agent (about USD {usd(f['per']['review']['expected'])}) and a fix "
        f"(about USD {usd(f['per']['fix']['expected'])})."
    )
    other = others_left(key, rate)
    if other:
        msg += f" Other review loops still open: about USD {usd(other)} more."
    fh = ((g or {}).get("windows") or {}).get("five_hour")
    ask = False
    if fh and rate:
        after = fh["pct"] + (f["usd"]["expected"] + other) / rate
        msg += f" The window is at {fh['pct']:.0f}%; after the loop about {after:.0f}%."
        ask = after > v.env_float("VERNIER_LIMIT_ASK_AT", 80)
    v.log({**event, "message": msg, "asked": ask})
    return {"message": msg, "ask": ask}


def is_review(ti: dict) -> bool:
    prompt = str(ti.get("prompt") or "")
    return bool(REVIEW.search(prompt) and TARGET.search(prompt)) or str(ti.get("subagent_type") or "").endswith("review")


def target_of(prompt: str, cwd: str | None) -> str:
    m = PR_URL.search(prompt)
    return m.group(0) if m else f"branch:{cwd or ''}"


def on_agent(inp: dict, g: dict | None) -> dict | None:
    """PreToolUse on a review agent: count the round; from the second, check the loop."""
    ti = inp.get("tool_input") or {}
    if not is_review(ti):
        return None
    sid = inp.get("session_id") or "unknown"
    prompt = str(ti.get("prompt") or "")
    target = target_of(prompt, inp.get("cwd"))
    rows = _open()
    mine = [k for k, r in rows.items() if r["session_id"] == sid and r.get("target") in (None, target)]
    m = ROUND.search(prompt)
    if not mine:
        seen = v.tally("review-targets", f"{sid}:{target}", inp.get("tool_use_id") or prompt[:200])
        if seen < 2 and not (m and int(m.group(1)) >= 2):
            return None  # one review is not a loop yet
        model = (g or {}).get("model") or v.transcript_model(inp.get("transcript_path")) or "claude-sonnet-5-5"
        key = f"{sid}:{time.time():.0f}"
        out = start(key, sid, inp, prompt, model, g, "review agents repeated on one target", round_now=max(seen - 1, 0))
        rows = _open()
        if key not in rows:
            return out
        rows[key]["target"] = target
        rows[key]["rounds"].append({"n": seen, "ts": time.time(), "tool_use_id": inp.get("tool_use_id"), "findings": None})
        _save(rows)
        return out
    key = mine[-1]
    loop = rows[key]
    loop["target"] = target
    n = int(m.group(1)) if m else len(loop["rounds"]) + 1
    if loop["rounds"] and loop["rounds"][-1]["n"] == n:  # the same round asked again (a held call)
        return None
    for r in loop["rounds"]:
        if r.get("findings") is None:
            r["findings"] = findings(answer_text(loop["transcript"], r.get("tool_use_id")))
    spent = spent_since(loop["transcript"], loop["ts"])
    if spent is not None:
        loop["spent"] = spent
    loop["rounds"].append({"n": n, "ts": time.time(), "tool_use_id": inp.get("tool_use_id"), "findings": None, "spent_before": loop["spent"]})
    loop["seen"] = time.time()
    rows[key] = loop
    _save(rows)
    if len(loop["rounds"]) < 2:
        v.log({"event": "loop_round", "session_id": sid, "loop": key, "round": n, "spent": loop["spent"]})
        return None
    return round_check(key, loop, n, g)


def round_check(key: str, loop: dict, n: int, g: dict | None) -> dict:
    f, done = loop["forecast"], [r for r in loop["rounds"][:-1]]
    counts = [r["findings"] for r in done if r.get("findings") is not None]
    per_round = loop["per"]["review"]["expected"] + loop["per"]["fix"]["expected"]
    rounds_done = n - 1
    if rounds_done >= 1 and loop["spent"] > 0 and len(done) >= 1:
        first = done[0].get("spent_before") or 0.0
        per_round = max((loop["spent"] - first) / max(len(done), 1), per_round * 0.25)
    exp_left_rounds = max(loop["rounds_forecast"]["expected"] - rounds_done, 1.0)
    if counts and counts[-1] == 0:
        exp_left_rounds = 1.0
    left = exp_left_rounds * per_round
    rate = v.known_rate()[0]
    trend = ""
    stalled = False
    if len(counts) >= 2:
        trend = f" Findings by round: {', '.join(str(c) for c in counts)}."
        stalled = len(counts) >= 3 and counts[-1] >= counts[-2] >= counts[-3] and counts[-1] > 0
    elif counts:
        trend = f" Findings last round: {counts[-1]}."
    over = loop["spent"] > f["expected"]
    used = f" ({pct(loop['spent'] / rate)} of the window)" if rate else ""
    msg = (
        f"review loop round {n}: USD {usd(loop['spent'])} spent so far{used}, against a forecast of "
        f"about USD {usd(f['expected'])} for the whole loop. About USD {usd(left)} more expected "
        f"({exp_left_rounds:g} more round(s) at about USD {usd(per_round)} each)." + trend
    )
    if over:
        msg += " The loop is over its forecast."
    if stalled:
        msg += " The findings are not dropping."
    v.log({"event": "loop_round", "session_id": loop["session_id"], "loop": key, "round": n, "spent": loop["spent"], "left": left, "findings": counts, "over": over, "stalled": stalled, "message": msg})
    return {"message": msg, "ask": over or stalled}


def on_stop(inp: dict) -> None:
    """Stop: the session's main thread finished a turn. A loop whose last reviewer found nothing,
    or that has run its rounds, is done: kept in the history with what it cost."""
    sid = inp.get("session_id") or "unknown"
    rows = _open()
    changed, ended = False, 0
    for key in [k for k, r in rows.items() if r["session_id"] == sid]:
        loop = rows[key]
        for r in loop["rounds"]:
            if r.get("findings") is None:
                r["findings"] = findings(answer_text(loop["transcript"], r.get("tool_use_id")))
        last = loop["rounds"][-1]["findings"] if loop["rounds"] else None
        spent = spent_since(loop["transcript"], loop["ts"])
        if spent is not None:
            loop["spent"] = spent
        if not loop["rounds"]:
            continue  # the turn ended before the first review: the loop has not begun
        if last == 0 or len(loop["rounds"]) >= MAX_ROUNDS:
            finish(key, loop)
            del rows[key]
            ended += 1
        else:
            rows[key] = loop
        changed = True
    if changed:
        _save(rows)
    for _ in range(ended):
        v.stop_work(sid, "review loop")


def finish(key: str, loop: dict) -> None:
    """Keep a finished loop: its rounds, findings, cost, and per part (write, review, fix) the
    steps and sizes of one run, for the next forecast."""
    split = split_cost(loop)
    row = {"ts": time.time(), "repo": loop["repo"], "model": loop["model"], "how": loop["how"], "rounds": len(loop["rounds"]) + loop.get("start_round", 0), "spent": loop["spent"], "forecast": loop["forecast"], "usd": split.get("usd", {}), "parts": split.get("parts", {}), "findings": [r.get("findings") for r in loop["rounds"]]}
    hist = finished()[-199:] + [row]
    v.write_json(v.state_dir() / "loops-history.json", hist)
    v.log({"event": "loop_end", "session_id": loop["session_id"], "loop": key, **{k: row[k] for k in ("rounds", "spent", "forecast", "usd", "parts", "findings")}})
    if split.get("main_tokens"):
        try:
            import vernier_runs

            vernier_runs.loop_record(key, loop, split["main_tokens"], v.gauge(loop["session_id"], loop.get("transcript")))
        except Exception as e:  # run records never stop the loop check
            v.log({"event": "runs_error", "error": f"{type(e).__name__}: {e}"[:300]})


def _turns(rows: list, cuts: list[float]) -> list[list]:
    """Main-thread responses split at each review agent's start: the write turn, then a fix turn
    per round."""
    out = [[] for _ in range(len(cuts) + 1)]
    for r in rows:
        out[sum(1 for c in cuts if r[1] >= c)].append(r)
    return out


def _shape(runs: list[list]) -> dict | None:
    """Median steps, first request size and output per step over runs (lists of responses)."""
    import vernier_breakdown as b

    runs = [r for r in runs if r]
    if not runs:
        return None
    return {
        "steps": statistics.median(len(r) for r in runs),
        "first": statistics.median(r[0][b.IN] + r[0][b.CW5] + r[0][b.CW1] + r[0][b.CR] for r in runs),
        "out_per_step": statistics.median(sum(x[b.OUT] for x in r) / len(r) for r in runs),
        # the share of input read from the cache (the API assumes 80% until told)
        "cache_share": statistics.median(sum(x[b.CR] for x in r) / max(sum(x[b.IN] + x[b.CW5] + x[b.CW1] + x[b.CR] for x in r), 1) for r in runs),
        "runs": len(runs),
    }


def split_cost(loop: dict) -> dict:
    """What the loop cost per part, and the shape of one run of each part: the write turn (main
    thread before the first review), the review agents (their own logs), the fix turns (main
    thread after each review starts; helper agents counted in their turn's cost)."""
    import vernier_breakdown as b

    table, _ = b.prices()
    t = loop.get("transcript")
    if not t or not loop["rounds"]:
        return {}
    main = Path(t)
    cuts = [r["ts"] for r in loop["rounds"]]
    try:
        rows = [r for r in b.read_file(main)["rows"] if r[b.TS] + 1 >= loop["ts"]]
    except OSError:
        return {}
    turns = _turns(rows, cuts)
    reviewers = {r.get("tool_use_id") for r in loop["rounds"]}
    reviews, helpers = [], []
    for f in sorted((main.parent / main.stem / "subagents").glob("agent-*.jsonl")):
        meta = v.read_json(f.with_name(f.stem + ".meta.json"), {})
        try:
            sub = b.read_file(f)["rows"]
        except OSError:
            continue
        if not sub or sub[0][b.TS] + 1 < loop["ts"]:
            continue
        (reviews if meta.get("toolUseId") in reviewers else helpers).append(sub)

    def cost(rs: list) -> float:
        return sum(b.usd(r, table) or 0.0 for r in rs) if table else 0.0

    n = len(loop["rounds"])
    usd = {
        "write": cost(turns[0]),
        "review": sum(cost(r) for r in reviews) / max(len(reviews), 1),
        "fix": (sum(cost(t) for t in turns[1:]) + sum(cost(h) for h in helpers)) / n,
    }
    main_rows = [r for t in turns for r in t]
    main_tokens = {
        "input": sum(r[b.IN] for r in main_rows),
        "cache_read": sum(r[b.CR] for r in main_rows),
        "cache_write_5m": sum(r[b.CW5] for r in main_rows),
        "cache_write_1h": sum(r[b.CW1] for r in main_rows),
        "output": sum(r[b.OUT] for r in main_rows),
    }
    return {"usd": usd, "parts": {"write": _shape(turns[:1]), "review": _shape(reviews), "fix": _shape(turns[1:])}, "main_tokens": main_tokens}
