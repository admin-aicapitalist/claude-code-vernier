"""Sharing with the account's report (vernier_share): the windows and one row per model response
go to the Vernier API, never a prompt, answer, tool input, path or project name; nothing at all
without a key or with share_spend off; the API's line about the plan reaches Claude once per
change. Run: uv run --no-project python -m unittest discover tests"""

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
sys.path.insert(0, str(Path(__file__).resolve().parent))
import vernier_breakdown as bd  # noqa: E402
import vernier_hook as hook  # noqa: E402
import vernier_share as share  # noqa: E402
import vernier_spend as v  # noqa: E402
from test_spend import ACCOUNT_VARS, login  # noqa: E402

MARKER = "ZQX-acme-merger"  # stands for anything private: it must never leave the machine
LINE = "Claude plan usage: 5h window 40% (resets 23:00 UTC)."


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(ts))


class ShareTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        env = {
            "VERNIER_STATE_DIR": self.tmp.name + "/state",
            "CLAUDE_CONFIG_DIR": self.tmp.name + "/cc",
            "VERNIER_USAGE_PAGE": "off",
            "VERNIER_API_KEY": "vk_test",
            "VERNIER_API_URL": "http://127.0.0.1:9",
        }
        self.env = mock.patch.dict(os.environ, env, clear=False)
        self.env.start()
        for k in ("VERNIER_SHARE_SPEND", "CLAUDE_PLUGIN_OPTION_SHARE_SPEND", "TZ"):
            os.environ.pop(k, None)
        for k in list(os.environ):
            if k in ACCOUNT_VARS or k.startswith("CLAUDE_CODE_USE_"):
                os.environ.pop(k)
        login(self.tmp.name, "test-account")
        self.project = Path(self.tmp.name) / "cc" / "projects" / f"-home-someone-{MARKER}"
        self.posts = []

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def write_session(self, n=2, sid="sess1abcdef"):
        self.project.mkdir(parents=True, exist_ok=True)
        now = time.time()
        lines = [{"type": "user", "message": {"content": f"prompt about {MARKER}"}, "timestamp": iso(now - 300), "entrypoint": "cli"}]
        for i in range(n):
            lines.append({
                "type": "assistant", "timestamp": iso(now - 200 + i), "entrypoint": "cli", "cwd": f"/home/{MARKER}",
                "message": {
                    "id": f"msg_{sid}_{i}", "model": "claude-opus-5-5",
                    "content": [{"type": "text", "text": f"answer {MARKER}"}, {"type": "tool_use", "name": "Read", "input": {"file_path": f"/home/{MARKER}/x"}}],
                    "usage": {"input_tokens": 10, "cache_read_input_tokens": 5000, "cache_creation_input_tokens": 500, "output_tokens": 300,
                              "cache_creation": {"ephemeral_1h_input_tokens": 100, "ephemeral_5m_input_tokens": 400}},
                },
            })
        (self.project / f"{sid}.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")

    def gauge(self, pct=40.0):
        g = {
            "windows": {"five_hour": {"pct": pct, "resets_at": time.time() + 3600}, "seven_day": {"pct": 30.0, "resets_at": time.time() + 86400}},
            "cost_usd": 1.5, "session_id": "s-live",
        }
        v.write_json(v.account_dir() / "gauge-last.json", g)
        v.write_json(v.state_dir() / "gauge-s-live.json", g)

    def fake_post(self, answer=None, fail_on=None):
        def post(path, body):
            self.posts.append((path, body))
            if fail_on and path == fail_on:
                return None
            return answer if answer is not None else ({"context": LINE} if path.endswith("readings") else {"kept": 1, "flags": []})
        return mock.patch.object(share, "_post", post)

    # ---------- what is sent ----------
    def test_rows_carry_counts_and_labels_never_private_text(self):
        self.write_session()
        self.gauge()
        with self.fake_post():
            self.assertEqual(share.send("s-live"), 2)
        sent = json.dumps(self.posts)
        self.assertNotIn(MARKER, sent)
        self.assertNotIn("someone", sent)
        usage = [b for p, b in self.posts if p == "/v1/meter/usage"][0]
        self.assertEqual(usage["harness"], "claude-code")
        self.assertEqual(usage["account"], v.account()["key"])
        row = usage["rows"][0]
        self.assertEqual(set(row), {"msg_id", "ts", "model", "tokens_in", "cache_write_5m", "cache_write_1h", "cache_read", "tokens_out", "agent", "run", "kind"})
        self.assertEqual((row["tokens_in"], row["cache_write_5m"], row["cache_write_1h"], row["cache_read"]), (10, 400, 100, 5000))
        self.assertEqual((row["agent"], row["run"], row["kind"]), ("main", "sess1abc", "interactive"))

    def test_the_windows_go_first_and_their_line_is_kept(self):
        self.write_session(1)
        self.gauge(62.0)
        with self.fake_post():
            share.send("s-live")
        path, body = self.posts[0]
        self.assertEqual(path, "/v1/meter/readings")
        self.assertEqual({r["window"]: r["pct"] for r in body["readings"]}, {"five_hour": 62.0, "seven_day": 30.0})
        self.assertEqual(len(body["session"]), 16)  # a hash of the session id
        self.assertNotIn("s-live", json.dumps(body))
        self.assertEqual(share.context_for("s1"), LINE)

    def test_a_failed_send_is_sent_again(self):
        self.write_session()
        with self.fake_post(fail_on="/v1/meter/usage"):
            self.assertEqual(share.send(), 0)
        self.assertEqual(v.read_json(v.account_dir() / "share-sent.json", {}), {})
        with self.fake_post():
            self.assertEqual(share.send(), 2)
        self.assertTrue(v.read_json(v.account_dir() / "share-sent.json", {}).get("until"))

    def test_nothing_without_a_key_or_with_sharing_off(self):
        self.write_session()
        for env in ({"VERNIER_SHARE_SPEND": "off"}, {"VERNIER_API_KEY": ""}):
            with mock.patch.dict(os.environ, env), self.fake_post(), mock.patch.object(share.subprocess, "Popen") as popen:
                self.assertEqual(share.send(), 0)
                self.assertFalse(share.maybe_share("s1"))
                self.assertIsNone(share.context_for("s1"))
                self.assertIsNone(share.remote_breakdown("today"))
                popen.assert_not_called()
        self.assertEqual(self.posts, [])

    # ---------- when ----------
    def test_a_send_starts_at_most_every_5_minutes_unless_the_window_moved(self):
        self.gauge(40.0)
        with mock.patch.object(share.subprocess, "Popen") as popen:
            self.assertTrue(share.maybe_share("s1"))
            self.assertFalse(share.maybe_share("s1"))
            self.gauge(41.5)
            self.assertTrue(share.maybe_share("s1"))
            self.assertTrue(share.maybe_share("s1", now=time.time() + 301))
        self.assertEqual(popen.call_count, 3)

    def test_the_line_reaches_claude_once_per_change_and_only_fresh(self):
        v.write_json(v.account_dir() / "meter-context.json", {"text": LINE, "ts": time.time()})
        self.assertEqual(share.context_for("s1"), LINE)
        self.assertIsNone(share.context_for("s1"))
        self.assertEqual(share.context_for("s2"), LINE)
        v.write_json(v.account_dir() / "meter-context.json", {"text": LINE + " x", "ts": time.time() - 3600})
        self.assertIsNone(share.context_for("s3"))

    def test_the_prompt_hook_gives_claude_the_line(self):
        v.write_json(v.account_dir() / "meter-context.json", {"text": LINE, "ts": time.time()})
        out = io.StringIO()
        inp = {"hook_event_name": "UserPromptSubmit", "session_id": "s9", "prompt": "hello"}
        with mock.patch.object(share.subprocess, "Popen"), mock.patch.object(sys, "stdin", io.StringIO(json.dumps(inp))), mock.patch.object(sys, "stdout", out):
            hook.main()
        got = json.loads(out.getvalue())
        self.assertEqual(got["hookSpecificOutput"]["additionalContext"], f"[{LINE}]")

    # ---------- /vernier:spend ----------
    def test_the_spend_report_is_the_accounts_with_every_harness(self):
        row = {"name": "x", "runs": 1, "tokens_in": 1000, "tokens_cached": 0, "tokens_out": 10, "usd": 1.0, "share": 1.0}
        rb = {
            "period_name": "today", "since": time.time() - 3600, "total": {"tokens_in": 1000, "tokens_cached": 0, "tokens_out": 10, "usd": 1.0, "model_responses": 3, "window_pct": None},
            "by_harness": [{**row, "name": "nanoclaw", "usd": 0.6, "share": 0.6}, {**row, "name": "claude-code", "usd": 0.4, "share": 0.4}],
            "by_agent": [{**row, "name": "main"}], "by_run": [{**row, "name": "a1b2c3d4", "kind": "sdk", "group": "main", "harness": "nanoclaw", "agents": {"main": 3}}],
            "by_model": [{**row, "name": "claude-opus-5-5"}], "unpriced_models": [],
            "flags": [{"what": "agent", "name": "main", "kind": None, "today": 1.0, "median": 0.2, "times": 5.0, "days": 4, "unit": "usd", "key": "k", "text": "t"}],
        }
        out = io.StringIO()
        with mock.patch.object(share, "remote_breakdown", return_value=rb), mock.patch.object(sys, "stdout", out):
            self.assertEqual(bd.main(["today"]), 0)
        text = out.getvalue()
        self.assertIn("from every harness on this account (nanoclaw, claude-code)", text)
        self.assertIn("By harness", text)
        self.assertIn("a1b2c3d4 sdk, nanoclaw", text)
        self.assertIn("Flag: main today: $1.00, 5.0x its median day", text)

    def test_the_local_report_without_the_api(self):
        self.write_session()
        out = io.StringIO()
        with mock.patch.object(share, "remote_breakdown", return_value=None), mock.patch.object(bd, "prices", return_value=({}, "no prices")), mock.patch.object(sys, "stdout", out):
            self.assertEqual(bd.main(["today"]), 0)
        self.assertIn("from this machine's Claude Code transcripts", out.getvalue())

    def test_tz_name_is_iana_or_none(self):
        with mock.patch.dict(os.environ, {"TZ": "Europe/Warsaw"}):
            self.assertEqual(share.tz_name(), "Europe/Warsaw")
        got = share.tz_name() if "TZ" not in os.environ else None
        self.assertTrue(got is None or ("/" in got or got == "UTC"))


if __name__ == "__main__":
    unittest.main()
