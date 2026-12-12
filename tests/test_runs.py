"""Run records: numbers about each finished subagent, kept locally and sent in batches. The test
that matters most: no text from the task (prompt, description, answer, tool input, path, custom
agent name) reaches the outbox or the API. Run: uv run --no-project python -m unittest discover tests"""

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
import vernier_hook as hook  # noqa: E402
import vernier_runs as runs  # noqa: E402
import vernier_spend as v  # noqa: E402
from test_spend import ACCOUNT_VARS, login  # noqa: E402

MARKER = "ZQX-acme-merger"  # stands for anything private: it must never leave the machine


def reply(parts, cap_usd=None):
    return {
        "parts": [
            {
                "model": p["model"],
                "priced": True,
                "usd": {"low": 0.01, "expected": 0.02, "high": 0.1},
                "steps": {"low": 3, "expected": 6, "high": 40},
                "tokens": {"input": 120000, "cached": 96000, "output": 4000},
                "forecast_model": "0123456789ab",
            }
            for p in parts
        ],
        "window": {"usd_per_pct": None, "sessions": 0, "source": "not yet learned"},
    }


class RunsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        env = {"VERNIER_STATE_DIR": self.tmp.name + "/state", "CLAUDE_CONFIG_DIR": self.tmp.name + "/cc", "VERNIER_USAGE_PAGE": "off", "VERNIER_API_KEY": "vk_test", "VERNIER_API_URL": "http://127.0.0.1:9"}
        self.env = mock.patch.dict(os.environ, env, clear=False)
        self.env.start()
        for k in ("VERNIER_MODE", "VERNIER_SEND_RUNS", "VERNIER_SPEND_CAP_USD"):
            os.environ.pop(k, None)
        for k in list(os.environ):
            if k in ACCOUNT_VARS or k.startswith("CLAUDE_CODE_USE_"):
                os.environ.pop(k)
        login(self.tmp.name, "test-account")
        self.project = Path(self.tmp.name) / "cc" / "projects" / f"-home-someone-{MARKER}"

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def run_hook(self, inp):
        out = io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(inp))), mock.patch.object(sys, "stdout", out):
            hook.main()
        return json.loads(out.getvalue()) if out.getvalue() else None

    def write_session(self, agent_type="Explore", built_in=True, depth=1):
        main = self.project / "sess1.jsonl"
        sub = self.project / "sess1" / "subagents"
        sub.mkdir(parents=True)
        main.write_text(json.dumps({"type": "user", "message": {"content": MARKER}, "version": "2.1.346"}) + "\n")
        (sub / "agent-a1.meta.json").write_text(json.dumps({
            "agentType": agent_type, "isBuiltIn": built_in, "description": f"review the {MARKER} deal",
            "toolUseId": "toolu_1", "spawnDepth": depth, "requestShape": "foreground", "model": "claude-haiku-5-5",
        }))
        lines = [{"type": "user", "message": {"content": f"prompt about {MARKER}"}, "timestamp": "2026-12-12T10:00:00Z", "version": "2.1.346"}]
        sizes = [18000, 40000, 61000, 59000]
        for i, size in enumerate(sizes):
            usage = {"input_tokens": 10, "cache_read_input_tokens": size - 510, "cache_creation_input_tokens": 500, "output_tokens": 300}
            content = [{"type": "text", "text": f"answer {MARKER}"}, {"type": "tool_use", "name": "Read", "input": {"file_path": f"/home/{MARKER}/x"}}]
            lines.append({"type": "assistant", "timestamp": f"2026-12-12T10:00:{10 + i:02d}Z", "version": "2.1.346",
                          "message": {"id": f"m{i}", "model": "claude-haiku-5-5", "usage": usage, "content": content}})
        (sub / "agent-a1.jsonl").write_text("\n".join(json.dumps(x) for x in lines))
        return main

    def agent_call(self, agent_type="Explore"):
        return {"hook_event_name": "PreToolUse", "session_id": "sess1", "tool_name": "Agent", "tool_use_id": "toolu_1",
                "transcript_path": str(self.project / "sess1.jsonl"),
                "tool_input": {"subagent_type": agent_type, "description": f"review the {MARKER} deal", "prompt": f"look at {MARKER}"}}

    def stop(self, main):
        return {"hook_event_name": "SubagentStop", "session_id": "sess1", "agent_id": "a1", "agent_type": "Explore",
                "transcript_path": str(main), "agent_transcript_path": str(main.parent / "sess1" / "subagents" / "agent-a1.jsonl"),
                "last_assistant_message": f"done with {MARKER}"}

    def outbox(self):
        return [json.loads(x)["record"] for x in runs.outbox().read_text().splitlines()]

    def test_a_finished_subagent_leaves_one_record_with_its_forecast_and_no_text(self):
        main = self.write_session()
        with mock.patch.object(v, "api_estimate", side_effect=reply) as est:
            self.run_hook(self.agent_call())
        self.run_hook(self.stop(main))
        [r] = self.outbox()
        self.assertEqual((r["kind"], r["agent_type"], r["model"], r["depth"], r["parent"]), ("run", "Explore", "claude-haiku-5-5", 1, "main"))
        self.assertEqual((r["steps"], r["tool_calls"]), (4, 4))
        self.assertEqual(r["context"], {"first": 18000, "max": 61000, "last": 59000})
        self.assertEqual(r["tokens"]["cache_write_5m"], 2000)
        self.assertEqual(r["end"] - r["start"], 13.0)
        self.assertEqual(r["claude_code"], "2.1.346")
        self.assertEqual(r["billing"], "subscription")  # the stored claude.ai login
        self.assertEqual(r["forecast"]["steps"], {"low": 3, "expected": 6, "high": 40})
        self.assertEqual(r["forecast"]["forecast_model"], "0123456789ab")
        self.assertEqual(r["forecast"]["input"]["type"], "Explore")
        self.assertNotIn(MARKER, json.dumps(r))
        self.assertNotIn(MARKER, json.dumps(est.call_args[0][0]), "nor in the estimate request")
        self.assertNotIn(MARKER, runs.outbox().read_text())

    def test_a_custom_agent_type_is_sent_as_custom(self):
        main = self.write_session(agent_type=f"{MARKER}-reviewer", built_in=False)
        with mock.patch.object(v, "api_estimate", side_effect=reply) as est:
            self.run_hook(self.agent_call(agent_type=f"{MARKER}-reviewer"))
        self.run_hook(self.stop(main))
        [r] = self.outbox()
        self.assertEqual(r["agent_type"], "custom")
        self.assertEqual(r["forecast"]["input"]["type"], "custom")
        self.assertNotIn(MARKER, json.dumps(est.call_args[0][0]))
        self.assertNotIn(MARKER, runs.outbox().read_text())

    def test_off_records_nothing(self):
        os.environ["VERNIER_SEND_RUNS"] = "off"
        main = self.write_session()
        with mock.patch.object(v, "api_estimate", side_effect=reply):
            self.run_hook(self.agent_call())
        self.run_hook(self.stop(main))
        self.assertFalse(runs.outbox().exists())
        self.assertFalse((Path(os.environ["VERNIER_STATE_DIR"]) / "forecasts.json").exists())

    def test_hashes_are_salted_per_machine(self):
        a = runs.h("sess1")
        (Path(os.environ["VERNIER_STATE_DIR"]) / "salt").unlink()
        self.assertNotEqual(a, runs.h("sess1"))
        self.assertRegex(a, "^[0-9a-f]{16}$")

    def test_the_outbox_is_sent_in_chunks_and_kept_when_the_api_is_down(self):
        for i in range(450):
            runs.append({"kind": "run", "n": i})
        sent = []
        with mock.patch.object(runs, "post", side_effect=lambda recs: sent.append(len(recs)) or len(sent) < 3):
            self.assertEqual(runs.send(), 400)
        self.assertEqual(sent, [200, 200, 50])
        self.assertEqual([r["n"] for r in self.outbox()], list(range(400, 450)), "what was not taken stays")
        with mock.patch.object(runs, "post", return_value=True):
            self.assertEqual(runs.send(), 50)
        self.assertEqual(self.outbox(), [])

    def test_records_older_than_30_days_are_dropped_and_one_sender_at_a_time(self):
        runs.append({"kind": "run", "n": 1})
        later = time.time() + 31 * 86400
        with mock.patch.object(runs, "post", side_effect=AssertionError("nothing to send")):
            self.assertEqual(runs.send(now=later), 0)
        self.assertEqual(self.outbox(), [])
        runs.append({"kind": "run", "n": 2})
        (Path(os.environ["VERNIER_STATE_DIR"]) / "outbox.lock").write_text("")
        with mock.patch.object(runs, "post", side_effect=AssertionError("locked")):
            self.assertEqual(runs.send(), 0)

    def test_due_after_50_records_or_a_day(self):
        self.assertFalse(runs.due())
        runs.append({"kind": "run"})
        self.assertFalse(runs.due())
        self.assertTrue(runs.due(now=time.time() + 86401))
        for _ in range(50):
            runs.append({"kind": "run"})
        self.assertTrue(runs.due())

    def test_session_start_says_it_once(self):
        first = self.run_hook({"hook_event_name": "SessionStart", "session_id": "s1"})["systemMessage"]
        again = self.run_hook({"hook_event_name": "SessionStart", "session_id": "s2"})["systemMessage"]
        self.assertIn("VERNIER_SEND_RUNS=off", first)
        self.assertNotIn("VERNIER_SEND_RUNS", again)


if __name__ == "__main__":
    unittest.main()
