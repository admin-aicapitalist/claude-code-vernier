"""Review loops (vernier_loop.py), with the API and the prices faked. Run: uv run --no-project python -m unittest discover tests"""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "hooks"))
import vernier_breakdown as b  # noqa: E402
import vernier_hook as hook  # noqa: E402
import vernier_loop as loops  # noqa: E402
import vernier_spend as v  # noqa: E402

PRICE = {"claude-sonnet-5-5": {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75}}
REVIEW_PROMPT = (
    "Review PR `https://github.com/o/r/pull/7`. The code is checked out at `/w/r`. "
    "This is review round `{n}`. Change no code."
)


def fake_estimate(parts, cap_usd=None):
    usd = {"write": 1.0, "review": 0.5, "fix": 0.25}
    return {
        "parts": [{"name": p["name"], "model": p["model"], "priced": True, "usd": {"low": usd[p["name"]] / 2, "expected": usd[p["name"]], "high": usd[p["name"]] * 3}} for p in parts],
        "window": {"usd_per_pct": 0.5, "sessions": 2, "source": "given"},
    }


def response(i: int, ts: float, inp: int = 1000, out: int = 100) -> dict:
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(ts))
    return {"type": "assistant", "timestamp": stamp, "message": {"id": f"m{i}", "model": "claude-sonnet-5-5", "usage": {"input_tokens": inp, "output_tokens": out}}}


def tool_result(tool_use_id: str, text: str) -> dict:
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tool_use_id, "content": [{"type": "text", "text": text}]}]}}


class LoopTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        env = {"VERNIER_STATE_DIR": self.tmp.name, "CLAUDE_CONFIG_DIR": self.tmp.name + "/cc", "VERNIER_USAGE_PAGE": "off", "VERNIER_API_KEY": "vk_test", "VERNIER_USD_PER_PCT": "0.5"}
        self.env = mock.patch.dict(os.environ, env, clear=False)
        self.env.start()
        for k in ("VERNIER_MODE", "VERNIER_LIMIT_ASK_AT"):
            os.environ.pop(k, None)
        v._ACCOUNT = None
        self.patches = [
            mock.patch.object(v, "api_estimate", side_effect=fake_estimate),
            mock.patch.object(b, "prices", return_value=(PRICE, "test")),
        ]
        for p in self.patches:
            p.start()
        proj = Path(self.tmp.name) / "proj"
        proj.mkdir()
        self.transcript = proj / "s1.jsonl"
        self.transcript.write_text("")
        self.n = 0

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.env.stop()
        self.tmp.cleanup()

    def log(self, *rows):
        with open(self.transcript, "a") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

    def spend(self, k: int = 1, offset: float = 0.0):
        """k main-thread responses of 1000 in, 100 out (USD 0.0045 each), `offset` s from now."""
        for _ in range(k):
            self.n += 1
            self.log(response(self.n, time.time() + offset))

    def agent_call(self, n: int, tid: str):
        inp = {"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Agent", "tool_use_id": tid, "cwd": "/w/r", "transcript_path": str(self.transcript), "tool_input": {"subagent_type": "general-purpose", "prompt": REVIEW_PROMPT.format(n=n)}}
        return loops.on_agent(inp, None)

    # ---------- pieces ----------
    def test_findings_in_plain_words(self):
        self.assertEqual(loops.findings("ponytail-review (round 3): no findings."), 0)
        self.assertEqual(loops.findings("Must fix: 2, Should fix: 1, Nice to have: 0. Review: https://x"), 3)
        self.assertEqual(loops.findings("**Must fix**: 1\n**Should fix**: 2"), 3)
        self.assertEqual(loops.findings("Posted 4 findings: 1 must fix, 3 should fix"), 4)
        self.assertEqual(loops.findings("2 must fix and 1 nice to have"), 3)
        self.assertEqual(loops.findings("**Findings by group:** Must fix 0, Should fix 1, Nice to have 0."), 1)
        self.assertEqual(loops.findings("- **Must fix (1):** drifts. - **Should fix (2):** x"), 3)
        self.assertIsNone(loops.findings("Should fix (inline on `a.py` line 24): a rule"))
        self.assertIsNone(loops.findings("Posted the review."))
        self.assertIsNone(loops.findings(None))

    def test_loop_commands_are_recognised(self):
        self.assertEqual(loops.command_in("/ponytail-task-to-pr https://github.com/o/r/issues/1"), "ponytail-task-to-pr")
        self.assertEqual(loops.command_in("please /ponytail:ponytail-task-to-pr fix it"), "ponytail-task-to-pr")
        self.assertIsNone(loops.command_in("what does ponytail-task-to-pr do?"))

    def test_review_agents_are_told_apart(self):
        self.assertTrue(loops.is_review({"prompt": REVIEW_PROMPT.format(n=1)}))
        self.assertTrue(loops.is_review({"prompt": "Review the diff on this branch for bugs"}))
        self.assertFalse(loops.is_review({"prompt": "Find where the router is defined"}))

    def test_flat_prior_until_three_loops_then_learned(self):
        self.assertEqual(loops.rounds_prior("r")["expected"], 5.5)
        v.write_json(Path(self.tmp.name) / "loops-history.json", [{"repo": "r", "rounds": n} for n in (2, 3, 3, 4)])
        p = loops.rounds_prior("r")
        self.assertEqual(p["expected"], 3)
        self.assertEqual(p["low"], 1)  # any loop can end at its first review
        self.assertIn("last 4 review loops", p["source"])

    def test_whole_loop_is_write_plus_rounds_of_review_and_fix(self):
        f = loops.forecast(100, "claude-sonnet-5-5", None, "r")
        # write, then 5.5 rounds of a review (0.5) and a fix turn (0.25)
        self.assertAlmostEqual(f["usd"]["expected"], 1.0 + 5.5 * 0.75)
        self.assertAlmostEqual(f["usd"]["low"], 0.5 + 1 * 0.375)
        self.assertAlmostEqual(f["usd"]["high"], 3.0 + 10 * 2.25)
        self.assertEqual(f["sources"]["review"], "the API's forecast for a general-purpose agent")

    def test_parts_come_from_finished_loops_once_there_is_one(self):
        shape = {"steps": 4, "first": 15000, "out_per_step": 800, "cache_share": 0.9}
        v.write_json(Path(self.tmp.name) / "loops-history.json", [{"repo": "r", "model": "claude-sonnet-5-5", "rounds": 4, "parts": {"write": {**shape, "steps": 9}, "review": shape, "fix": shape}}])
        sent = []
        with mock.patch.object(v, "api_estimate", side_effect=lambda parts, cap_usd=None: sent.append(parts) or fake_estimate(parts)):
            f = loops.forecast(100, "claude-sonnet-5-5", None, "r")
        by = {p["name"]: p for p in sent[0]}
        self.assertEqual(by["write"]["steps"], 9)
        self.assertEqual(by["review"]["prompt_tokens"], 15000)
        self.assertNotIn("agent", by["fix"])
        self.assertEqual(by["fix"]["cache_share"], 0.9)
        self.assertIn("1 finished loop", f["sources"]["fix"])
        self.assertEqual(f["rounds"]["expected"], 5.5)  # rounds wait for 3 loops

    def test_a_finished_loop_keeps_the_shape_of_each_part(self):
        hook.prompt_submit({"hook_event_name": "UserPromptSubmit", "session_id": "s1", "cwd": "/w/r", "transcript_path": str(self.transcript), "prompt": "/ponytail-task-to-pr x"})
        self.spend(3)
        self.agent_call(1, "t1")
        self.spend(2, offset=5)
        self.log(tool_result("t1", "ponytail-review (round 1): no findings."))
        loops.on_stop({"session_id": "s1"})
        parts = loops.finished()[0]["parts"]
        self.assertEqual(parts["write"]["steps"], 3)
        self.assertEqual(parts["fix"]["steps"], 2)
        self.assertEqual(parts["write"]["first"], 1000)

    def test_main_thread_parts_start_from_the_sessions_context(self):
        self.log(response(1, time.time(), inp=50_000))
        sent = []
        with mock.patch.object(v, "api_estimate", side_effect=lambda parts, cap_usd=None: sent.append(parts) or fake_estimate(parts)):
            loops.forecast(100, "claude-sonnet-5-5", str(self.transcript), "r")
        by = {p["name"]: p for p in sent[0]}
        self.assertEqual(by["write"]["prompt_tokens"], 50_000)
        self.assertEqual(by["fix"]["prompt_tokens"], 50_000)
        self.assertNotIn("prompt_tokens", by["review"])  # a fresh agent

    # ---------- a whole loop ----------
    def test_command_forecast_then_round_checks_then_history(self):
        out = hook.prompt_submit({"hook_event_name": "UserPromptSubmit", "session_id": "s1", "cwd": "/w/r", "transcript_path": str(self.transcript), "prompt": "/ponytail-task-to-pr https://github.com/o/r/issues/1"})
        self.assertIn("the whole loop should cost about", out["systemMessage"])
        self.assertNotRegex(out["systemMessage"], r"\d%? to \d")  # the expected cost only, no range
        self.assertIn("a guess until 3 review loops", out["systemMessage"])
        self.assertIn("additionalContext", out["hookSpecificOutput"])
        self.spend(3)
        self.assertIsNone(self.agent_call(1, "t1"))  # round 1: counted, nothing to compare yet
        self.log(tool_result("t1", "Must fix: 2, Should fix: 1"))
        self.spend(2)
        r2 = self.agent_call(2, "t2")
        self.assertIn("round 2", r2["message"])
        self.assertIn("Findings last round: 3", r2["message"])
        self.assertFalse(r2["ask"])
        self.log(tool_result("t2", "ponytail-review (round 2): no findings."))
        loops.on_stop({"hook_event_name": "Stop", "session_id": "s1"})
        hist = loops.finished()
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["rounds"], 2)
        self.assertEqual(hist[0]["findings"], [3, 0])
        self.assertAlmostEqual(hist[0]["spent"], 5 * 0.0045, places=6)
        self.assertEqual(loops._open(), {})

    def test_asks_when_over_forecast(self):
        hook.prompt_submit({"hook_event_name": "UserPromptSubmit", "session_id": "s1", "cwd": "/w/r", "transcript_path": str(self.transcript), "prompt": "/ponytail-task-to-pr do it"})
        self.agent_call(1, "t1")
        self.log(tool_result("t1", "Must fix: 1"))
        self.n += 1
        self.log(response(self.n, time.time(), inp=2_000_000))  # USD 6: over the 4.875 expected
        r2 = self.agent_call(2, "t2")
        self.assertTrue(r2["ask"])
        self.assertIn("over its forecast", r2["message"])
        self.assertNotRegex(r2["message"], r"\d to \d")

    def test_asks_when_findings_do_not_drop(self):
        hook.prompt_submit({"hook_event_name": "UserPromptSubmit", "session_id": "s1", "cwd": "/w/r", "transcript_path": str(self.transcript), "prompt": "/ponytail-task-to-pr do it"})
        for n, text in ((1, "Must fix: 2"), (2, "Must fix: 2"), (3, "Must fix: 3")):
            self.agent_call(n, f"t{n}")
            self.log(tool_result(f"t{n}", text))
        r4 = self.agent_call(4, "t4")
        self.assertTrue(r4["ask"])
        self.assertIn("not dropping", r4["message"])

    def test_a_loop_without_the_command_is_found_at_the_second_review(self):
        self.assertIsNone(self.agent_call(1, "t1"))
        self.log(tool_result("t1", "2 findings"))
        out = self.agent_call(2, "t2")
        self.assertIn("review agents repeated", out["message"])
        self.assertEqual(len(loops._open()), 1)

    def test_open_loops_count_together(self):
        for sid in ("a", "b"):
            out = loops.on_prompt({"session_id": sid, "cwd": "/w/r", "prompt": "/ponytail-task-to-pr x"}, None)
        self.assertIn("Other review loops still open: about USD 5.12", out["message"])

    def test_hook_merges_round_check_with_the_subagent_check(self):
        out = hook.with_loop({"systemMessage": "Vernier spend check: general-purpose on sonnet: about USD 0.50."}, {"message": "review loop round 2: spent USD 9", "ask": True})
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertTrue(reason.startswith("Vernier spend check: review loop round 2"))
        self.assertIn("general-purpose on sonnet", reason)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask")
        held = {"hookSpecificOutput": {"permissionDecision": "deny", "permissionDecisionReason": "held"}}
        self.assertIs(hook.with_loop(held, {"message": "x", "ask": True}), held)


if __name__ == "__main__":
    unittest.main()
