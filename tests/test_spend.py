"""The spend check's local side, with the API faked. Run: python3 -m unittest discover tests"""

import io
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
import vernier_hook as hook  # noqa: E402
import vernier_spend as v  # noqa: E402


def status(session, pct, cost, resets=2_000_000_000, model="claude-opus-5-5"):
    return {
        "session_id": session,
        "model": {"id": model, "display_name": "Opus"},
        "cost": {"total_cost_usd": cost},
        "rate_limits": {"five_hour": {"used_percentage": pct, "resets_at": resets}},
    }


def fake_estimate(parts, cap_usd=None):
    out = []
    for p in parts:
        k = 0.2 if "sonnet" in p["model"] else 1.0
        out.append({"model": p["model"], "priced": True, "usd": {"low": 1 * k, "expected": 2 * k, "high": 8 * k}})
    return {"parts": out}


class SpendTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        env = {"VERNIER_STATE_DIR": self.tmp.name, "CLAUDE_CONFIG_DIR": self.tmp.name + "/cc"}
        self.env = mock.patch.dict(os.environ, env, clear=False)
        self.env.start()
        for k in ("VERNIER_MODE", "VERNIER_USD_PER_PCT", "VERNIER_SPEND_CAP_USD", "VERNIER_LIMIT_ASK_AT"):
            os.environ.pop(k, None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def run_hook(self, inp):
        out = io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(inp))), mock.patch.object(sys, "stdout", out):
            hook.main()
        return json.loads(out.getvalue()) if out.getvalue() else None

    def agent(self, session="s1", **ti):
        return {"hook_event_name": "PreToolUse", "session_id": session, "tool_name": "Agent",
                "tool_input": {"subagent_type": "Explore", "prompt": "look around", **ti}}

    def test_learns_usd_per_percent_from_the_status_line(self):
        v.save_gauge(status("s1", 10, 1.0), now=time.time() - 60)
        v.save_gauge(status("s1", 14, 3.0))
        rate, n = v.usd_per_pct(v.samples())
        self.assertEqual((rate, n), (0.4, 1))  # USD 2.0 over 4 points, plus one for the rounding

    def test_the_rate_is_the_best_measured_session_not_one_shared_with_other_machines(self):
        rows = [
            # other machines moved this window too: 44 points for USD 5.4
            {"session_id": "a", "resets_at": 1, "ts": 1, "pct": 20, "cost_usd": 0.0},
            {"session_id": "a", "resets_at": 1, "ts": 2, "pct": 64, "cost_usd": 5.4},
            # alone: 3 points for USD 1.6
            {"session_id": "b", "resets_at": 1, "ts": 3, "pct": 67, "cost_usd": 0.0},
            {"session_id": "b", "resets_at": 1, "ts": 4, "pct": 70, "cost_usd": 1.6},
            # capped: the window stops at 100 while the spend goes on
            {"session_id": "c", "resets_at": 2, "ts": 1, "pct": 99, "cost_usd": 0.0},
            {"session_id": "c", "resets_at": 2, "ts": 2, "pct": 100, "cost_usd": 3.0},
        ]
        rate, n = v.usd_per_pct(rows)
        self.assertAlmostEqual(rate, 0.4)  # 1.6 / (3 + 1)
        self.assertEqual(n, 2)

    def write_run(self, n, agent_type, prompt_chars, steps, model="claude-opus-5-5", prompt=""):
        d = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / "p" / f"sess{n}" / "subagents"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"agent-{n}.meta.json").write_text(json.dumps({"agentType": agent_type}))
        text = (prompt + "x" * prompt_chars)[:prompt_chars]
        lines = [{"type": "user", "message": {"role": "user", "content": text}}]
        for s in range(steps):
            usage = {"input_tokens": 10, "cache_read_input_tokens": 15000, "output_tokens": 500}
            lines.append({"type": "assistant", "message": {"id": f"m{s}", "model": model, "usage": usage}})
        t = d / f"agent-{n}.jsonl"
        t.write_text("\n".join(json.dumps(x) for x in lines))
        os.utime(t, (time.time() - 3600, time.time() - 3600))

    def test_steps_come_from_the_prompt_and_this_machines_runs(self):
        part = v.subagent_part({"subagent_type": "Explore", "prompt": "x" * 1000}, "claude-opus-5-5")
        self.assertEqual(part["learned_from"], 0)  # the built-in fit
        short = part["steps"]
        self.assertGreater(v.subagent_part({"subagent_type": "Explore", "prompt": "x" * 3000}, "claude-opus-5-5")["steps"], short)
        for n, (chars, steps) in enumerate([(1000, 4), (1500, 6), (2000, 8), (3000, 12), (4000, 16)]):
            self.write_run(n, "Explore", chars, steps)
        part = v.subagent_part({"subagent_type": "Explore", "prompt": "x" * 2000}, "claude-opus-5-5")
        self.assertEqual(part["learned_from"], 5)
        self.assertTrue(7 <= part["steps"] <= 10)
        self.assertGreaterEqual(part["max_steps"], 2 * part["steps"])
        self.assertEqual(part["output_tokens_per_step"], 500)
        # far outside the prompts seen here: the built-in fit, not an extrapolation
        self.assertEqual(v.subagent_part({"subagent_type": "Explore", "prompt": "x" * 100}, "claude-opus-5-5")["learned_from"], 0)

    def test_history_of_another_thoroughness_is_not_used(self):
        # this machine's Explore runs were "very thorough" sweeps; a "medium" map is not one of them
        for n, chars in enumerate([1800, 2000, 2200, 2500, 3000]):
            self.write_run(n, "Explore", chars, 40, prompt="Thoroughness: very thorough. ")
        thorough = v.subagent_part({"subagent_type": "Explore", "prompt": "very thorough " + "x" * 2000}, "claude-opus-5-5")
        medium = v.subagent_part({"subagent_type": "Explore", "prompt": "Thoroughness: medium. " + "x" * 1000}, "claude-opus-5-5")
        self.assertEqual(thorough["learned_from"], 5)
        self.assertEqual(medium["learned_from"], 0)
        self.assertLess(medium["steps"], 15)

    def test_a_held_call_made_again_is_not_counted_twice(self):
        v.save_gauge(status("s1", 75, 0.2))  # USD 2 at 0.25 per point: 75% -> 83%, past the mark
        os.environ["VERNIER_USD_PER_PCT"] = "0.25"
        try:
            with mock.patch.object(v, "api_estimate", fake_estimate):
                inp = {**self.agent(), "permission_mode": "bypassPermissions"}
                first = self.run_hook(inp)
                self.assertEqual(first["hookSpecificOutput"]["permissionDecision"], "deny")
                self.run_hook(inp)  # the person said yes: the same call again
            self.assertEqual(len(v.pending("s1")), 1)
        finally:
            del os.environ["VERNIER_USD_PER_PCT"]

    def test_a_subagent_setting_wins_over_what_was_learned(self):
        os.environ["VERNIER_SUBAGENT_STEPS"] = "40"
        try:
            self.assertEqual(v.subagent_part({"prompt": "p"}, "claude-opus-5-5")["steps"], 40)
        finally:
            del os.environ["VERNIER_SUBAGENT_STEPS"]

    def test_still_learning_gives_usd_only(self):
        v.save_gauge(status("s1", 10, 1.0))
        with mock.patch.object(v, "api_estimate", fake_estimate):
            out = self.run_hook(self.agent())
        self.assertIn("Still learning", out["systemMessage"])

    def test_fan_out_asks_when_the_window_would_pass_the_mark(self):
        os.environ.update(VERNIER_MODE="enforce", VERNIER_USD_PER_PCT="0.1")
        v.save_gauge(status("s1", 50, 1.0))
        with mock.patch.object(v, "api_estimate", fake_estimate):
            first = self.run_hook(self.agent())  # 50 + 20 = 70: under 80
            second = self.run_hook(self.agent())  # 50 + 20 pending + 20 = 90: ask
        self.assertIn("systemMessage", first)
        d = second["hookSpecificOutput"]
        self.assertEqual(d["permissionDecision"], "ask")
        self.assertIn("about 20% of your five-hour window", d["permissionDecisionReason"])
        self.assertIn("On claude-sonnet-5-5: about 4%", d["permissionDecisionReason"])

    def test_many_subagents_from_one_prompt_ask_after_the_limit(self):
        os.environ.update(VERNIER_USD_PER_PCT="10")  # each subagent well under 1% of the window
        v.save_gauge(status("s1", 10, 1.0))
        outs = []
        with mock.patch.object(v, "api_estimate", fake_estimate):
            for i in range(11):
                inp = {**self.agent(prompt=f"task {i}"), "prompt_id": "p1"}
                outs.append(self.run_hook(inp))
        asked = [i + 1 for i, o in enumerate(outs) if "hookSpecificOutput" in (o or {})]
        self.assertEqual(asked, [6, 11])
        self.assertIn("subagent 6 from this one prompt", outs[5]["hookSpecificOutput"]["permissionDecisionReason"])

    def test_the_weekly_window_past_the_mark_asks_before_every_subagent(self):
        os.environ.update(VERNIER_USD_PER_PCT="10")
        st = status("s1", 10, 1.0)
        st["rate_limits"]["seven_day"] = {"used_percentage": 92, "resets_at": 2_000_100_000}
        v.save_gauge(st)
        with mock.patch.object(v, "api_estimate", fake_estimate):
            out = self.run_hook(self.agent())
        d = out["hookSpecificOutput"]
        self.assertEqual(d["permissionDecision"], "ask")
        self.assertIn("weekly window is at 92%", d["permissionDecisionReason"])

    def test_a_subagent_past_its_tool_call_limit_is_asked_or_told_to_stop(self):
        os.environ.update(VERNIER_LIMIT_SUBAGENT_CALLS="3")
        call = {"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Read",
                "tool_input": {"file_path": "a"}, "agent_id": "a1", "agent_type": "Explore"}
        outs = [self.run_hook(call) for _ in range(4)]
        self.assertFalse([o for o in outs[:3] if "hookSpecificOutput" in (o or {})])
        self.assertEqual(outs[3]["hookSpecificOutput"]["permissionDecision"], "ask")
        held = {**call, "agent_id": "a2", "permission_mode": "bypassPermissions"}
        outs = [self.run_hook(held) for _ in range(4)]
        d = outs[3]["hookSpecificOutput"]
        self.assertEqual(d["permissionDecision"], "deny")
        self.assertIn("return what you have found so far", d["permissionDecisionReason"])

    def test_shadow_mode_never_asks(self):
        os.environ.update(VERNIER_MODE="shadow", VERNIER_USD_PER_PCT="0.1")
        v.save_gauge(status("s1", 75, 1.0))
        with mock.patch.object(v, "api_estimate", fake_estimate):
            out = self.run_hook(self.agent())
        self.assertNotIn("hookSpecificOutput", out)
        self.assertIn("would ask", out["systemMessage"])

    def test_window_mark_asked_once(self):
        os.environ.update(VERNIER_MODE="enforce")
        v.save_gauge(status("s1", 81, 1.0))
        bash = {"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Bash", "tool_input": {}}
        self.assertEqual(self.run_hook(bash)["hookSpecificOutput"]["permissionDecision"], "ask")
        self.assertIsNone(self.run_hook(bash))

    def test_windows_past_the_mark_together_are_one_ask(self):
        os.environ.update(VERNIER_MODE="enforce")
        st = status("s1", 81, 1.0)
        st["rate_limits"]["seven_day"] = {"used_percentage": 85, "resets_at": 2_000_100_000}
        v.save_gauge(st)
        bash = {"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Bash", "tool_input": {}}
        reason = self.run_hook(bash)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("Five-hour window at 81%, 19% left", reason)
        self.assertIn("Weekly window at 85%", reason)
        self.assertIsNone(self.run_hook(bash))

    def test_the_mark_says_whether_the_running_subagents_will_finish(self):
        # The founder's run, Dec 4: three Opus Explore subagents started at 78% (USD 0.28 spent), each
        # estimated USD 1.38 (up to 14.67); the window passed 80% at USD 1.35
        os.environ.update(VERNIER_MODE="enforce", VERNIER_USD_PER_PCT="0.36")
        v.save_gauge(status("s1", 78, 0.28))
        est = lambda parts, cap_usd=None: {"parts": [
            {"model": p["model"], "priced": True, "usd": {"low": 0.47, "expected": 1.38, "high": 14.67}}
            for p in parts]}
        with mock.patch.object(v, "api_estimate", est):
            for _ in range(3):
                self.run_hook(self.agent())
        v.save_gauge(status("s1", 81, 1.35, resets=int(time.time()) + 32 * 60))
        bash = {"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "WebFetch", "tool_input": {}}
        reason = self.run_hook(bash)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("19% left (resets", reason)
        self.assertIn("in 32 min", reason)
        self.assertIn("3 subagent(s), estimated USD 4.14, USD 1.07 spent so far, about 9% of the window to go", reason)
        self.assertIn("Should finish; a long run", reason)

    def test_a_stopped_subagent_is_no_longer_running(self):
        v.start_work("s1", "Explore", {"expected": 1, "high": 2}, 0.0)
        v.start_work("s1", "Explore", {"expected": 1, "high": 2}, 0.0)
        v.stop_work("s1", "Explore")
        self.assertEqual(v.in_flight("s1", 0.5)["n"], 1)

    def test_pay_per_token_cap(self):
        os.environ.update(VERNIER_MODE="enforce", VERNIER_SPEND_CAP_USD="3")
        v.save_gauge({"session_id": "s2", "model": {"id": "claude-opus-5-5"}, "cost": {"total_cost_usd": 2.0}})
        with mock.patch.object(v, "api_estimate", fake_estimate):
            out = self.run_hook(self.agent(session="s2"))
        self.assertIn("against your cap USD 3.00", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_installed_settings_are_read_and_enforce_is_the_default(self):
        os.environ.update(CLAUDE_PLUGIN_OPTION_API_KEY="vk_x", CLAUDE_PLUGIN_OPTION_ASK_AT="70")
        try:
            self.assertEqual(v.env("VERNIER_API_KEY"), "vk_x")
            self.assertEqual(v.env_float("VERNIER_LIMIT_ASK_AT", 80), 70)
            self.assertTrue(hook.enforce())
            self.assertTrue(v.env("VERNIER_API_URL").startswith("https://"))
        finally:
            for k in ("CLAUDE_PLUGIN_OPTION_API_KEY", "CLAUDE_PLUGIN_OPTION_ASK_AT"):
                os.environ.pop(k, None)

    def test_bypass_mode_holds_the_call_and_lets_the_same_call_through_once(self):
        os.environ.update(VERNIER_USD_PER_PCT="0.1")
        v.save_gauge(status("s1", 75, 1.0))
        inp = {**self.agent(), "permission_mode": "bypassPermissions"}
        with mock.patch.object(v, "api_estimate", fake_estimate):
            held = self.run_hook(inp)
            again = self.run_hook(inp)
        d = held["hookSpecificOutput"]
        self.assertEqual(d["permissionDecision"], "deny")
        self.assertIn("Ask the person", d["permissionDecisionReason"])
        self.assertNotIn("hookSpecificOutput", again)
        self.assertIn("you said yes", again["systemMessage"])
        running = [r for r in json.loads((Path(self.tmp.name) / "work.json").read_text()) if not r["done"]]
        self.assertEqual(len(running), 1, "the held call is not counted as running")

    def test_a_held_call_goes_through_only_after_the_person_wrote(self):
        os.environ.update(VERNIER_USD_PER_PCT="0.1")
        v.save_gauge(status("s1", 75, 1.0))
        inp = {**self.agent(), "permission_mode": "bypassPermissions", "prompt_id": "p1"}
        with mock.patch.object(v, "api_estimate", fake_estimate):
            held = self.run_hook(inp)
            unattended = self.run_hook(inp)  # made again with no answer in between
            answered = self.run_hook({**inp, "prompt_id": "p2"})
        self.assertEqual(held["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(unattended["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertNotIn("hookSpecificOutput", answered)

    def test_default_mode_asks_auto_mode_holds(self):
        os.environ.update(VERNIER_USD_PER_PCT="0.1")
        v.save_gauge(status("s1", 75, 1.0))
        for mode, want in (("default", "ask"), ("auto", "deny")):
            with mock.patch.object(v, "api_estimate", fake_estimate):
                out = self.run_hook({**self.agent(session=mode), "permission_mode": mode})
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], want, mode)

    def test_past_100_percent_every_subagent_is_asked_in_usd(self):
        os.environ.update(VERNIER_USD_PER_PCT="0.1")
        v.save_gauge(status("s1", 100, 1.0))
        with mock.patch.object(v, "api_estimate", fake_estimate):
            out = self.run_hook(self.agent())
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("used up", reason)
        self.assertIn("extra usage", reason)
        self.assertIn("USD 2.00", reason)

    def test_no_learning_sample_past_100_percent(self):
        v.save_gauge(status("s1", 99, 1.0), now=time.time() - 60)
        v.save_gauge(status("s1", 100, 3.0), now=time.time() - 30)
        v.save_gauge(status("s1", 100, 9.0))
        pcts = [json.loads(x)["pct"] for x in (Path(self.tmp.name) / "samples.jsonl").read_text().splitlines()]
        self.assertNotIn(100.0, pcts)

    def test_a_broken_api_never_stops_a_tool(self):
        os.environ.update(VERNIER_MODE="enforce")
        v.save_gauge(status("s1", 10, 1.0))
        with mock.patch.object(v, "api_estimate", side_effect=OSError("down")):
            out = self.run_hook(self.agent())
        self.assertEqual(out, {"systemMessage": "Vernier spend check skipped (OSError)."})



class TranscriptModelTest(unittest.TestCase):
    def test_the_session_model_from_the_transcript_when_no_gauge(self):
        with tempfile.TemporaryDirectory() as d:
            t = Path(d) / "t.jsonl"
            lines = [
                {"type": "assistant", "message": {"model": "claude-sonnet-5-5"}},
                {"type": "user", "message": {"content": "x"}},
                {"type": "assistant", "message": {"model": "claude-opus-5-5"}},
            ]
            t.write_text("\n".join(json.dumps(x, separators=(",", ":")) for x in lines))
            self.assertEqual(v.transcript_model(str(t)), "claude-opus-5-5")
            part = v.subagent_part({"prompt": "p"}, v.transcript_model(str(t)))
            self.assertEqual(part["model"], "anthropic/claude-opus-5-5")
        self.assertIsNone(v.transcript_model(None))
        self.assertIsNone(v.transcript_model("/no/such/file"))


class StatuslineTest(unittest.TestCase):
    def test_turned_on_when_none_left_alone_when_someone_elses(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"CLAUDE_CONFIG_DIR": d + "/cc", "VERNIER_STATE_DIR": d + "/st"}
            with mock.patch.dict(os.environ, env):
                Path(d, "cc").mkdir()
                Path(d, "cc", "settings.json").write_text('{"model": "opus"}')
                self.assertEqual(v.ensure_statusline(), "added")
                s = json.loads(Path(d, "cc", "settings.json").read_text())
                self.assertEqual(s["model"], "opus")
                self.assertIn("vernier_statusline.py", s["statusLine"]["command"])
                self.assertEqual(v.ensure_statusline(), "ours")
                Path(d, "cc", "settings.json").write_text('{"statusLine": {"command": "mine"}}')
                self.assertEqual(v.ensure_statusline(), "other")
                s = json.loads(Path(d, "cc", "settings.json").read_text())
                self.assertEqual(s["statusLine"]["command"], "mine")

if __name__ == "__main__":
    unittest.main()
