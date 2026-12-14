"""The spend check's local side, with the API faked. Run: uv run --no-project python -m unittest discover tests"""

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
    w = v.window_body()  # the API's answer: the rate given, or none learned yet
    rate = w.get("usd_per_pct")
    return {"parts": out, "window": {"usd_per_pct": rate, "sessions": 0, "source": "given" if rate else "not yet learned"}}


ACCOUNT_VARS = (
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_ACCOUNT_UUID",
    "CLAUDE_CODE_ORGANIZATION_UUID", "CLAUDE_CODE_USER_EMAIL", "CLAUDE_CODE_SUBSCRIPTION_TYPE",
    "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_PROJECT_DIR",
)


def login(tmp: str, account: str, org_type: str = "claude_max", rejected=(), approved=()) -> None:
    """A stored claude.ai login (and answers about an API key) in the test's config folder."""
    cc = Path(tmp) / "cc"
    cc.mkdir(exist_ok=True)
    conf = {"oauthAccount": {"accountUuid": account, "organizationType": org_type}, "customApiKeyResponses": {"rejected": list(rejected), "approved": list(approved)}}
    (cc / ".claude.json").write_text(json.dumps(conf))
    v._ACCOUNT = None


class SpendTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        env = {"VERNIER_STATE_DIR": self.tmp.name, "CLAUDE_CONFIG_DIR": self.tmp.name + "/cc", "VERNIER_USAGE_PAGE": "off", "VERNIER_API_KEY": "vk_test"}
        self.env = mock.patch.dict(os.environ, env, clear=False)
        self.env.start()
        for k in ("VERNIER_MODE", "VERNIER_USD_PER_PCT", "VERNIER_SPEND_CAP_USD", "VERNIER_LIMIT_ASK_AT"):
            os.environ.pop(k, None)
        for k in list(os.environ):  # the account comes only from what each test sets
            if k in ACCOUNT_VARS or k.startswith("CLAUDE_CODE_USE_"):
                os.environ.pop(k)
        login(self.tmp.name, "test-account")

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

    def test_without_a_vernier_key_it_says_what_is_lost_and_how_to_fix_it(self):
        os.environ.pop("VERNIER_API_KEY", None)
        os.environ.pop("CLAUDE_PLUGIN_OPTION_API_KEY", None)
        start = self.run_hook({"hook_event_name": "SessionStart", "session_id": "s1"})["systemMessage"]
        for words in ("no Vernier key is set", "not forecast", "Still working without it", "/signup", "/plugin configure vernier@vernier"):
            self.assertIn(words, start)
        with mock.patch.object(v, "api_estimate", side_effect=AssertionError("no call without a key")):
            first = self.run_hook(self.agent())
            again = self.run_hook(self.agent())
        self.assertIn("no Vernier key is set", first["systemMessage"])
        self.assertIsNone(again)  # said once per session

    def test_without_a_key_a_used_up_window_still_asks_before_every_subagent(self):
        os.environ.pop("VERNIER_API_KEY", None)
        st = status("s1", 0, 1.0)
        st["rate_limits"]["seven_day"] = {"used_percentage": 100, "resets_at": 2_000_000_000}
        v.save_gauge(st)
        with mock.patch.object(v, "api_estimate", side_effect=AssertionError("no call without a key")):
            first = self.run_hook(self.agent())
            again = self.run_hook(self.agent())
        for out in (first, again):
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask")
            self.assertIn("used up", out["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertIn("/signup", first["hookSpecificOutput"]["permissionDecisionReason"])

    def test_sends_each_sessions_window_move_and_spend(self):
        v.save_gauge(status("s1", 10, 1.0), now=time.time() - 60)
        v.save_gauge(status("s1", 14, 3.0))
        v.save_gauge(status("s2", 99, 0.0), now=time.time() - 60)
        v.save_gauge(status("s2", 100, 3.0))  # capped: the window stops at 100 while spend goes on
        self.assertEqual(v.window_body(), {"segments": [{"points": 4.0, "usd": 2.0}]})
        os.environ["VERNIER_USD_PER_PCT"] = "0.3"
        try:
            self.assertEqual(v.window_body(), {"usd_per_pct": 0.3})
        finally:
            del os.environ["VERNIER_USD_PER_PCT"]

    def test_the_usage_page_is_read_on_the_plan_login(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-test", "CLAUDE_CODE_USE_VERTEX": "1", "HOME": "/h"}):
            env = v.plan_env()
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertNotIn("CLAUDE_CODE_USE_VERTEX", env)
        self.assertEqual(env["HOME"], "/h")

    def test_reads_the_usage_page(self):
        tui = "Current week (all models)\n100% used\nUsage credits\n43% used\n$389.11 / $900.00 spent \u00b7 Resets Jan 1"
        text = "Current week (all models): 3% used \u00b7 resets Dec 11\nCurrent week (Fable): 54% used \u00b7 resets Dec 11"
        self.assertEqual(v.parse_usage(tui)["credits"], {"spent": 389.11, "limit": 900.0})
        self.assertEqual(v.parse_usage(text), {"credits": None, "weeks": {"Fable": 54.0}})
        self.assertEqual(v.parse_usage("$1,250.50 / $2,000 spent")["credits"], {"spent": 1250.5, "limit": 2000.0})

    def test_the_status_line_shows_credits_when_a_window_is_used_up(self):
        import subprocess
        v.write_json(v.account_dir() / "usage.json", {"ts": time.time(), "credits": {"spent": 389.11, "limit": 900.0}, "weeks": {}})
        v.write_json(v.account_dir() / "usage-started.json", {"ts": time.time()})  # no background read here
        st = status("s1", 0, 10.0)
        st["rate_limits"]["seven_day"] = {"used_percentage": 100, "resets_at": 2_000_100_000}
        out = subprocess.run(
            [sys.executable, str(ROOT / "statusline" / "vernier_statusline.py")],
            input=json.dumps(st), capture_output=True, text=True, env=os.environ, timeout=20,
        )
        self.assertIn("extra usage USD 389.11 of 900 (in use; this session ~USD 0.00)", out.stdout)
        st["cost"]["total_cost_usd"] = 12.5
        out = subprocess.run(
            [sys.executable, str(ROOT / "statusline" / "vernier_statusline.py")],
            input=json.dumps(st), capture_output=True, text=True, env=os.environ, timeout=20,
        )
        self.assertIn("this session ~USD 2.50", out.stdout)

    def test_a_per_model_week_used_up_counts(self):
        import subprocess
        v.write_json(v.account_dir() / "usage.json", {"ts": time.time(), "credits": {"spent": 5.0, "limit": 100.0}, "weeks": {"Fable": 100.0}})
        out = subprocess.run(
            [sys.executable, str(ROOT / "statusline" / "vernier_statusline.py")],
            input=json.dumps(status("s1", 10, 1.0)), capture_output=True, text=True, env=os.environ, timeout=20,
        )
        self.assertIn("extra usage USD 5.00 of 100 (in use", out.stdout)
        st = status("s2", 10, 1.0)
        st["rate_limits"]["spend_limit"] = {"used_percentage": 40, "used_usd": 40.0, "limit_usd": 100.0}
        out = subprocess.run(
            [sys.executable, str(ROOT / "statusline" / "vernier_statusline.py")],
            input=json.dumps(st), capture_output=True, text=True, env=os.environ, timeout=20,
        )
        self.assertIn("spend USD 40.00 of 100", out.stdout)

    def test_a_borrowed_window_past_its_reset_is_dropped(self):
        st = status("s1", 50, 1.0, resets=time.time() - 60)
        st["rate_limits"]["seven_day"] = {"used_percentage": 100, "resets_at": time.time() + 86400}
        v.save_gauge(st)
        self.assertEqual(sorted(v.gauge("s2")["windows"]), ["seven_day"])

    def test_the_status_line_prints(self):
        import subprocess
        st = status("s1", 12, 1.0)
        out = subprocess.run(
            [sys.executable, str(ROOT / "statusline" / "vernier_statusline.py")],
            input=json.dumps(st), capture_output=True, text=True, env=os.environ, timeout=20,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("5h 12%", out.stdout)
        self.assertIn("learning 1%", out.stdout)
        v.keep_rate({"usd_per_pct": 0.4, "sessions": 2, "source": "learned"})
        out = subprocess.run(
            [sys.executable, str(ROOT / "statusline" / "vernier_statusline.py")],
            input=json.dumps(st), capture_output=True, text=True, env=os.environ, timeout=20,
        )
        self.assertIn("1% ~ USD 0.40", out.stdout)

    def test_keeps_the_rate_the_api_learned(self):
        self.assertEqual(v.known_rate(), (None, ""))
        v.keep_rate({"usd_per_pct": 0.4, "sessions": 2, "source": "learned"})
        self.assertEqual(v.known_rate(), (0.4, "learned from 2 session(s)"))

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

    def test_no_task_text_reaches_the_api(self):
        secret = "MARKER-acme-merger-plan"
        for ti in ({"description": secret, "prompt": secret}, {"subagent_type": "Explore", "description": secret, "prompt": secret}):
            part = v.subagent_part(ti, "claude-opus-5-5")
            self.assertNotIn(secret, json.dumps(part))
            self.assertEqual(part["name"], ti.get("subagent_type", "general-purpose"))

    def test_the_api_gets_what_is_known_not_a_forecast(self):
        part = v.subagent_part({"subagent_type": "Explore", "prompt": "Thoroughness: medium. " + "x" * 978}, "claude-opus-5-5")
        self.assertEqual(part["agent"], {"type": "Explore", "prompt_chars": 1000, "thoroughness": "medium", "history": {"runs": 0}})
        self.assertNotIn("steps", part)  # the forecast is the API's
        for n, (chars, steps) in enumerate([(1000, 4), (1500, 6), (2000, 8)]):
            self.write_run(n, "Explore", chars, steps, prompt="medium ")
        h = v.subagent_part({"subagent_type": "Explore", "prompt": "medium " + "x" * 2000}, "claude-opus-5-5")["agent"]["history"]
        self.assertEqual((h["runs"], h["median_steps"], h["output_tokens_per_step"]), (3, 6, 500))

    def test_history_of_another_thoroughness_is_not_sent(self):
        # this machine's Explore runs were "very thorough" sweeps; a "medium" map is not one of them
        for n, chars in enumerate([1800, 2000, 2200]):
            self.write_run(n, "Explore", chars, 40, prompt="Thoroughness: very thorough. ")
        thorough = v.subagent_part({"subagent_type": "Explore", "prompt": "very thorough " + "x" * 2000}, "claude-opus-5-5")
        medium = v.subagent_part({"subagent_type": "Explore", "prompt": "Thoroughness: medium. " + "x" * 1000}, "claude-opus-5-5")
        self.assertEqual(thorough["agent"]["history"]["runs"], 3)
        self.assertEqual(medium["agent"]["history"], {"runs": 0})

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

    def test_a_subagent_past_its_limit_stays_stopped(self):
        # Dec 6, on 0.7.5: refused at call 4 (limit 3), the subagent went on and calls 5 and 6 ran
        os.environ.update(VERNIER_LIMIT_SUBAGENT_CALLS="3")
        parent = Path(self.tmp.name) / "s1.jsonl"
        log = Path(self.tmp.name) / "s1" / "subagents" / "agent-a1.jsonl"
        log.parent.mkdir(parents=True)
        log.write_text("")

        def result(uid, text, error=None):
            row = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": uid, "content": text, "is_error": error}]}}
            with log.open("a") as f:
                f.write(json.dumps(row) + "\n")

        def call(i, mode="default", agent="a1"):
            inp = {"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Read",
                   "tool_input": {"file_path": f"f{i}"}, "agent_id": agent, "agent_type": "general-purpose",
                   "tool_use_id": f"t{i}", "transcript_path": str(parent), "permission_mode": mode}
            out = self.run_hook(inp) or {}
            return (out.get("hookSpecificOutput") or {}).get("permissionDecision", "go")

        got = [call(i) for i in (1, 2, 3)]
        got.append(call(4))
        result("t4", "The person said no.", True)  # a no, in a permission tool's words
        got.append(call(5))
        result("t5", "file 5")  # yes
        got += [call(6), call(7)]
        got.append(call(8))
        self.assertEqual(got, ["go", "go", "go", "ask", "ask", "go", "go", "ask"])
        auto = [call(i, "auto", "a2") for i in range(1, 8)]
        self.assertEqual(auto, ["go", "go", "go", "deny", "deny", "deny", "deny"])

    def test_dry_run_mode_never_asks(self):
        os.environ.update(VERNIER_MODE="dry-run", VERNIER_USD_PER_PCT="0.1")
        v.save_gauge(status("s1", 75, 1.0))
        with mock.patch.object(v, "api_estimate", fake_estimate):
            out = self.run_hook(self.agent())
        self.assertNotIn("hookSpecificOutput", out)
        self.assertIn("Vernier forecast (dry run, would ask)", out["systemMessage"])

    def test_live_mode_is_enforce(self):
        os.environ.update(VERNIER_MODE="live")
        self.assertTrue(hook.enforce())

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
        os.environ.pop("VERNIER_API_KEY", None)  # the installed setting counts when no variable is set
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
        self.assertIn("you said go", again["systemMessage"])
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

    def test_a_turn_nobody_typed_does_not_lift_a_hold(self):
        os.environ.update(VERNIER_USD_PER_PCT="0.1")
        v.save_gauge(status("s1", 75, 1.0))
        log = Path(self.tmp.name) / "session.jsonl"
        rows = [
            {"type": "user", "promptId": "p1", "turnOrigin": "human"},
            {"type": "user", "promptId": "p2", "turnOrigin": "scheduled"},
            {"type": "user", "promptId": "p3", "turnOrigin": "task_notification"},
            {"type": "user", "promptId": "p4", "turnOrigin": "human"},
        ]
        log.write_text("".join(json.dumps(r) + "\n" for r in rows))
        inp = {**self.agent(), "permission_mode": "bypassPermissions", "transcript_path": str(log)}
        with mock.patch.object(v, "api_estimate", fake_estimate):
            outs = [self.run_hook({**inp, "prompt_id": p}) for p in ("p1", "p2", "p3", "p4")]
        held = ["hookSpecificOutput" in o and o["hookSpecificOutput"]["permissionDecision"] == "deny" for o in outs]
        self.assertEqual(held, [True, True, True, False])  # a /loop firing, a task ending: still held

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
        pcts = [json.loads(x)["pct"] for x in (v.account_dir() / "samples.jsonl").read_text().splitlines()]
        self.assertNotIn(100.0, pcts)

    def test_a_broken_api_never_stops_a_tool(self):
        os.environ.update(VERNIER_MODE="enforce")
        v.save_gauge(status("s1", 10, 1.0))
        with mock.patch.object(v, "api_estimate", side_effect=OSError("down")):
            out = self.run_hook(self.agent())
        self.assertEqual(out, {"systemMessage": "Vernier forecast skipped (OSError)."})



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
