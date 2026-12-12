"""Spend per agent, per run and per model, from fake transcripts. Run: uv run --no-project python -m unittest discover tests"""

from __future__ import annotations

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
sys.path.insert(0, str(ROOT / "mcp"))
import vernier_breakdown as b  # noqa: E402
import vernier_spend as v  # noqa: E402

# USD per million tokens; opus 4/20, haiku 1/5, cache read a tenth of input, 5m cache write 1.25x
PRICES = {
    "claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_read": 0.4, "cache_write": 5.0},
    "claude-haiku-5-5": {"input": 1.0, "output": 5.0, "cache_read": 0.1, "cache_write": 1.25},
}


def noon(days_ago: int = 0) -> float:
    t = time.localtime(time.time() - days_ago * 86400)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 12, 0, 0, 0, 0, -1))


def iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(ts))


class BreakdownTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        env = {"VERNIER_STATE_DIR": self.tmp.name, "CLAUDE_CONFIG_DIR": self.tmp.name + "/cc", "VERNIER_API_KEY": "", "VERNIER_API_URL": "http://127.0.0.1:9"}
        self.env = mock.patch.dict(os.environ, env, clear=False)
        self.env.start()
        for k in ("VERNIER_HISTORY_DIR", "VERNIER_SPEND_FLAG_X", "CLAUDE_PLUGIN_OPTION_API_KEY", "VERNIER_USD_PER_PCT"):
            os.environ.pop(k, None)
        v._ACCOUNT = None
        self.projects = Path(self.tmp.name) / "cc" / "projects" / "-home-me-repo"
        self.projects.mkdir(parents=True)
        self.n = 0

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def prices(self):
        v.write_json(Path(self.tmp.name) / "list-prices-v2.json", {"ts": time.time(), "prices": PRICES})

    def write(self, path: Path, entry: str, msgs: list[tuple], meta: dict | None = None) -> None:
        """msgs: (ts, model, input, cache write, cache read, output[, 1h cache write]); each
        message is written twice (Claude Code logs one record per content block)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [{"type": "user", "entrypoint": entry, "message": {"role": "user", "content": "go"}}]
        for m in msgs:
            self.n += 1
            ts, model, inp, cw, cr, out = m[:6]
            usage = {"input_tokens": inp, "cache_creation_input_tokens": cw, "cache_read_input_tokens": cr, "output_tokens": out}
            if len(m) > 6:
                usage["cache_creation"] = {"ephemeral_5m_input_tokens": cw - m[6], "ephemeral_1h_input_tokens": m[6]}
            rec = {"type": "assistant", "entrypoint": entry, "timestamp": iso(ts), "message": {"id": f"msg_{self.n}", "model": model, "usage": usage}}
            lines += [rec, rec]
        path.write_text("\n".join(json.dumps(x) for x in lines) + "\n")
        if meta is not None:
            path.with_name(path.stem + ".meta.json").write_text(json.dumps(meta))

    def two_runs(self, t: float) -> None:
        """Run A: an interactive session that waited for an Explore subagent. Run B: a claude -p
        job that started a general-purpose subagent in the background."""
        op, hk = "claude-opus-5-5", "claude-haiku-5-5"
        self.write(self.projects / "sessA.jsonl", "cli", [(t, op, 1000, 0, 100_000, 2000), (t + 60, op, 500, 10_000, 100_000, 1000)])
        self.write(self.projects / "sessA" / "subagents" / "agent-x1.jsonl", "cli", [(t + 10, hk, 2000, 0, 50_000, 3000)], {"agentType": "Explore"})
        self.write(self.projects / "sessB.jsonl", "sdk-cli", [(t + 120, op, 3000, 0, 0, 500)])
        self.write(
            self.projects / "sessB" / "subagents" / "agent-y1.jsonl", "sdk-cli",
            [(t + 130, op, 100, 20_000, 30_000, 4000, 20_000)], {"agentType": "general-purpose", "requestShape": "background"},
        )

    def test_each_table_adds_up_to_the_total(self):
        self.prices()
        self.two_runs(noon())
        r = b.breakdown("today", now=noon() + 3600)
        total = r["total"]
        for table in ("by_agent", "by_run", "by_model"):
            rows = r[table]
            self.assertAlmostEqual(sum(x["usd"] for x in rows), total["usd"], places=6, msg=table)
            for k in ("tokens_in", "tokens_cached", "tokens_out"):
                self.assertEqual(sum(x[k] for x in rows), total[k], msg=f"{table} {k}")
        self.assertEqual({x["name"] for x in r["by_agent"]}, {"main", "Explore", "general-purpose"})
        kinds = {x["name"]: x["kind"] for x in r["by_run"]}
        self.assertEqual(kinds, {"sessA": "interactive", "sessB": "claude -p", "sessB/y1": "background"})
        a = next(x for x in r["by_run"] if x["name"] == "sessA")
        self.assertEqual(a["agents"], {"main": 2, "Explore": 1})  # the subagent it waited for is part of the run
        self.assertEqual(total["model_responses"], 5)  # each message once, though logged twice

    def test_prices_follow_the_list_and_a_one_hour_cache_write_costs_twice_the_input(self):
        self.prices()
        self.two_runs(noon())
        r = b.breakdown("today", now=noon() + 3600)
        gp = next(x for x in r["by_agent"] if x["name"] == "general-purpose")
        # 100 in, 20k one-hour cache write (2 x 4), 30k cache read (0.4), 4k out (20)
        self.assertAlmostEqual(gp["usd"], (100 * 4 + 20_000 * 8 + 30_000 * 0.4 + 4000 * 20) / 1e6, places=9)
        ex = next(x for x in r["by_agent"] if x["name"] == "Explore")
        self.assertAlmostEqual(ex["usd"], (2000 * 1 + 50_000 * 0.1 + 3000 * 5) / 1e6, places=9)

    def test_the_period_keeps_only_its_own_responses(self):
        self.prices()
        self.two_runs(noon(2))
        self.write(self.projects / "sessC.jsonl", "cli", [(noon(), "claude-opus-5-5", 100, 0, 0, 100)])
        today = b.breakdown("today", now=noon() + 3600)
        week = b.breakdown("7d", now=noon() + 3600)
        self.assertEqual(today["total"]["model_responses"], 1)
        self.assertEqual(week["total"]["model_responses"], 6)

    def test_tokens_only_without_prices(self):
        self.two_runs(noon())
        r = b.breakdown("today", now=noon() + 3600)
        self.assertIsNone(r["total"]["usd"])
        self.assertIn("no Vernier API key", r["prices"])
        self.assertIn("Tokens only", b.text(r))
        self.assertEqual(sum(x["tokens_out"] for x in r["by_agent"]), r["total"]["tokens_out"])

    def test_a_dated_model_id_finds_its_price(self):
        self.assertEqual(b.price_of("claude-haiku-5-5-20261001", PRICES), PRICES["claude-haiku-5-5"])
        self.assertIsNone(b.price_of("claude-unknown-9", PRICES))

    def explore_days(self, today_tokens_out: int) -> None:
        for d in (1, 2, 3, 4):
            self.write(self.projects / f"old{d}" / "subagents" / "agent-e.jsonl", "cli", [(noon(d), "claude-opus-5-5", 0, 0, 0, 10_000)], {"agentType": "Explore"})
            self.write(self.projects / f"old{d}.jsonl", "cli", [(noon(d), "claude-opus-5-5", 0, 0, 0, 10_000)])
        self.write(self.projects / "new" / "subagents" / "agent-e.jsonl", "cli", [(noon(), "claude-opus-5-5", 0, 0, 0, today_tokens_out)], {"agentType": "Explore"})
        self.write(self.projects / "new.jsonl", "cli", [(noon(), "claude-opus-5-5", 0, 0, 0, 10_000)])
        for p in self.projects.rglob("*.jsonl"):
            os.utime(p, (noon() + 60, noon() + 60))

    def test_the_flag_fires_at_twice_its_usual_day(self):
        self.prices()
        self.explore_days(25_000)
        r = b.breakdown("today", now=noon() + 3600)
        f = [x for x in r["flags"] if x["what"] == "agent"]
        self.assertEqual([(x["name"], x["times"], x["days"]) for x in f], [("Explore", 2.5, 4)])
        self.assertIn("Explore today: $0.50, 2.5x its median day ($0.20 over 4 earlier days)", b.text(r))

    def test_no_flag_below_twice(self):
        self.prices()
        self.explore_days(15_000)
        r = b.breakdown("today", now=noon() + 3600)
        self.assertEqual([x for x in r["flags"] if x["what"] == "agent"], [])
        os.environ["VERNIER_SPEND_FLAG_X"] = "1.4"
        r = b.breakdown("today", now=noon() + 3600)
        self.assertEqual([x["name"] for x in r["flags"] if x["what"] == "agent"], ["Explore"])

    def test_the_mcp_tool_and_the_session_start(self):
        import vernier_hook as hook
        import vernier_mcp as m

        self.prices()
        self.explore_days(25_000)
        with mock.patch.object(b.time, "time", return_value=noon() + 3600):
            out = m.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "vernier_spend_breakdown", "arguments": {"period": "today"}}})
            text = out["result"]["content"][0]["text"]
            self.assertFalse(out["result"]["isError"])
            self.assertIn("By agent", json.loads(text)["text"])
            msg = hook.session_start({"session_id": "s1"})["systemMessage"]
        self.assertIn("spend flag: Explore today", msg)
        bad = m.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "vernier_spend_breakdown", "arguments": {"period": "fortnight"}}})
        self.assertTrue(bad["result"]["isError"])


if __name__ == "__main__":
    unittest.main()


class TierTest(unittest.TestCase):
    """Claude Haiku 5.5 costs 5x above 100k tokens a request: in both shapes the API may serve."""

    def test_models_dev_shape(self):
        row = {"model": "claude-haiku-5-5", "input": 0.1, "output": 0.5, "cache_read": 0.01, "cache_write": 0.125, "tiers": {},
               "extra": {"tiers": [{"input": 0.5, "output": 2.5, "cache_read": 0.05, "cache_write": 0.625, "tier": {"type": "context", "size": 100000}}]}}
        pr = {k: row[k] for k in ("input", "output", "cache_read", "cache_write")}
        pr.update(b.tiers_of(row))
        table = {"claude-haiku-5-5": pr}
        small = ["m1", 0, "claude-haiku-5-5", 90_000, 0, 0, 0, 1000]
        large = ["m2", 0, "claude-haiku-5-5", 10_000, 0, 0, 100_000, 1000]
        self.assertAlmostEqual(b.usd(small, table), (90_000 * 0.1 + 1000 * 0.5) / 1e6)
        self.assertAlmostEqual(b.usd(large, table), (10_000 * 0.5 + 100_000 * 0.05 + 1000 * 2.5) / 1e6)

    def test_genai_prices_shape(self):
        row = {"input": 5, "output": 25, "tiers": {"input_mtok": [{"start": 200000, "price": 10}]}}
        self.assertEqual(b.tiers_of(row), {"tiers": [{"start": 200000, "input": 10.0}]})

    def test_sonnet_has_no_tier(self):
        table = {"claude-sonnet-5-5": {"input": 2.0, "output": 10.0, "cache_read": 0.1, "cache_write": 2.5}}
        r = ["m3", 0, "claude-sonnet-5-5", 10, 1000, 2000, 300_000, 500]
        # 1h cache write at twice the input price
        self.assertAlmostEqual(b.usd(r, table), (10 * 2 + 1000 * 2.5 + 2000 * 4 + 300_000 * 0.1 + 500 * 10) / 1e6)
