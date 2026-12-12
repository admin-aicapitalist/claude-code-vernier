"""The MCP server: the handshake, the tool list, a tool call with the API faked, and its settings.
Run: uv run --no-project python -m unittest discover tests"""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp"))
import vernier_mcp as m  # noqa: E402


def call(method, params=None, mid=1):
    return m.handle({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})


class McpTest(unittest.TestCase):
    def test_handshake_and_tools(self):
        init = call("initialize", {"protocolVersion": "2025-06-18"})["result"]
        self.assertEqual(init["serverInfo"]["name"], "vernier")
        self.assertIsNone(m.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        names = [t["name"] for t in call("tools/list")["result"]["tools"]]
        self.assertEqual(set(names), set(m.HANDLERS))

    def test_account_call_and_errors_as_text(self):
        with mock.patch.object(m, "get", return_value={"plan": "free"}) as get:
            r = call("tools/call", {"name": "vernier_account", "arguments": {}})["result"]
        get.assert_called_once_with("/v1/account")
        self.assertFalse(r["isError"])
        self.assertIn('"free"', r["content"][0]["text"])
        with mock.patch.object(m, "get", side_effect=RuntimeError("no key")):
            r = call("tools/call", {"name": "vernier_account"})["result"]
        self.assertTrue(r["isError"])
        self.assertEqual(call("nope")["error"]["code"], -32601)

    def test_recent_verdicts_rows(self):
        out = {
            "receipts": [
                {
                    "created_at": "t",
                    "agent": "bot",
                    "tool": "run_sql",
                    "verdict": "BLOCK",
                    "violations": [{"atom": "a", "message": "contains DROP TABLE"}, "x/y"],
                }
            ],
            "summary": {"verdicts": 1},
        }
        with mock.patch.object(m, "get", return_value=out):
            rows = m.recent({"limit": 500})["verdicts"]
        self.assertEqual(rows[0]["why"], ["contains DROP TABLE", "x/y"])

    def test_settings_skip_unfilled_placeholders(self):
        env = {"VERNIER_API_KEY": "${user_config.api_key}", "CLAUDE_PLUGIN_OPTION_API_KEY": "vk_1"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(m.setting("VERNIER_API_KEY"), "vk_1")
            self.assertTrue(m.setting("VERNIER_API_URL").startswith("https://"))


if __name__ == "__main__":
    unittest.main()
