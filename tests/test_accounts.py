"""Which account a session runs on and how it is billed (vernier_account.who), and that nothing one
account's sessions learn is ever used for another account. Configurations seen on real machines
(Dec 6) are marked so."""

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
import vernier_account as acct  # noqa: E402
import vernier_spend as v  # noqa: E402

KEY = "sk-ant-api03-" + "x" * 60 + "TAILOFTHEKEY12345678"  # a made-up key; its last 20 characters matter


class Who(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cc = Path(self.tmp.name) / "cc"
        self.cc.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def env(self, login=None, rejected=(), approved=(), **extra):
        conf = {"customApiKeyResponses": {"rejected": list(rejected), "approved": list(approved)}}
        if login:
            conf["oauthAccount"] = {"accountUuid": login, "organizationType": "claude_team", "hasExtraUsageEnabled": True}
        (self.cc / ".claude.json").write_text(json.dumps(conf))
        return {"CLAUDE_CONFIG_DIR": str(self.cc), **extra}

    def test_terminal_on_the_stored_login(self):
        a = acct.who(self.env(login="team-uuid", CLAUDE_CODE_ENTRYPOINT="cli"))
        self.assertEqual((a["billing"], a["source"], a["label"]), ("subscription", "login", "plan team"))
        self.assertEqual(a["key"], acct.digest("account", "team-uuid"))

    def test_terminal_with_a_rejected_api_key_is_on_the_plan(self):
        # the founder's Mac: ANTHROPIC_API_KEY in ~/.zshrc, rejected; the session bills the team plan
        a = acct.who(self.env(login="team-uuid", rejected=[KEY[-20:]], ANTHROPIC_API_KEY=KEY, CLAUDE_CODE_ENTRYPOINT="cli"))
        self.assertEqual((a["billing"], a["source"]), ("subscription", "login"))

    def test_claude_p_uses_the_key_even_when_rejected(self):
        # `claude -p /usage` on the same Mac showed the API key's page (Dec 5)
        a = acct.who(self.env(login="team-uuid", rejected=[KEY[-20:]], ANTHROPIC_API_KEY=KEY, CLAUDE_CODE_ENTRYPOINT="sdk-cli"))
        self.assertEqual((a["billing"], a["label"]), ("api", "API key"))

    def test_an_approved_api_key_bills_the_key(self):
        a = acct.who(self.env(login="team-uuid", approved=[KEY[-20:]], ANTHROPIC_API_KEY=KEY, CLAUDE_CODE_ENTRYPOINT="cli"))
        self.assertEqual(a["billing"], "api")
        self.assertEqual(a["key"], acct.digest("api_key", KEY[-20:]))
        self.assertNotIn(KEY[-20:], json.dumps(a))  # never the key itself

    def test_desktop_on_another_account_than_the_login(self):
        # the founder's Mac: Desktop on his personal Max plan, the stored login the team account
        a = acct.who(self.env(login="team-uuid", CLAUDE_CODE_ENTRYPOINT="claude-desktop", CLAUDE_CODE_ACCOUNT_UUID="personal-uuid"))
        self.assertEqual((a["billing"], a["source"]), ("subscription", "host"))
        self.assertEqual(a["key"], acct.digest("account", "personal-uuid"))
        self.assertNotEqual(a["key"], acct.login_account(self.env(login="team-uuid"))["key"])

    def test_desktop_on_the_same_account_as_the_login_shares_it(self):
        a = acct.who(self.env(login="team-uuid", CLAUDE_CODE_ENTRYPOINT="claude-desktop", CLAUDE_CODE_ACCOUNT_UUID="team-uuid"))
        self.assertEqual(a["key"], acct.login_account(self.env(login="team-uuid"))["key"])

    def test_desktop_ignores_an_api_key_in_the_environment(self):
        a = acct.who(self.env(ANTHROPIC_API_KEY=KEY, CLAUDE_CODE_ACCOUNT_UUID="personal-uuid", CLAUDE_CODE_ENTRYPOINT="claude-desktop"))
        self.assertEqual(a["billing"], "subscription")

    def test_a_second_config_folder_is_a_second_login(self):
        other = Path(self.tmp.name) / "cc2"
        other.mkdir()
        (other / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": "second-uuid"}}))
        a = acct.who(self.env(login="team-uuid"))
        b = acct.who({"CLAUDE_CONFIG_DIR": str(other)})
        self.assertNotEqual(a["key"], b["key"])

    def test_an_oauth_token_is_its_own_account(self):
        a = acct.who(self.env(login="team-uuid", CLAUDE_CODE_OAUTH_TOKEN="sk-ant-oat01-made-up"))
        self.assertEqual((a["billing"], a["source"]), ("subscription", "oauth_token"))
        self.assertNotEqual(a["key"], acct.digest("account", "team-uuid"))

    def test_cloud_and_gateway(self):
        bedrock = acct.who(self.env(login="team-uuid", CLAUDE_CODE_USE_BEDROCK="1", AWS_REGION="eu-west-1"))
        vertex = acct.who(self.env(CLAUDE_CODE_USE_VERTEX="1", ANTHROPIC_VERTEX_PROJECT_ID="p"))
        gateway = acct.who(self.env(ANTHROPIC_AUTH_TOKEN="t", ANTHROPIC_BASE_URL="https://gw.example"))
        self.assertEqual((bedrock["billing"], bedrock["label"]), ("cloud", "cloud (bedrock)"))
        self.assertEqual(vertex["billing"], "cloud")
        self.assertEqual(gateway["billing"], "gateway")
        self.assertEqual(len({bedrock["key"], vertex["key"], gateway["key"]}), 3)

    def test_a_key_helper_bills_a_key(self):
        (self.cc / "settings.json").write_text(json.dumps({"apiKeyHelper": "/bin/echo k"}))
        self.assertEqual(acct.who(self.env(login="team-uuid"))["billing"], "api")

    def test_nothing_known(self):
        a = acct.who(self.env())
        self.assertEqual((a["key"], a["billing"]), (None, "unknown"))


class NothingCrossesAccounts(unittest.TestCase):
    """Two accounts on one computer, sharing the plugin's state folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cc = Path(self.tmp.name) / "cc"
        self.cc.mkdir()
        (self.cc / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": "team-uuid", "organizationType": "claude_team"}}))
        clean = {k: x for k, x in os.environ.items() if not k.startswith(("CLAUDE_CODE_", "ANTHROPIC_", "VERNIER_"))}
        self.patch = mock.patch.dict(os.environ, {**clean, "VERNIER_STATE_DIR": self.tmp.name, "CLAUDE_CONFIG_DIR": str(self.cc), "VERNIER_USAGE_PAGE": "off"}, clear=True)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def as_(self, **env):
        for k in [k for k in os.environ if k.startswith(("CLAUDE_CODE_", "ANTHROPIC_"))]:
            os.environ.pop(k)
        os.environ.update(env)
        v._ACCOUNT = None

    def status(self, session, five, week, cost=1.0):
        return {"session_id": session, "model": {"id": "claude-opus-5-5"}, "cost": {"total_cost_usd": cost},
                "rate_limits": {"five_hour": {"used_percentage": five, "resets_at": time.time() + 3600},
                                "seven_day": {"used_percentage": week, "resets_at": time.time() + 86400}}}

    def test_the_founders_mac(self):
        # the team account's terminal: week used up, a rate learned, the /usage page read
        self.as_(CLAUDE_CODE_ENTRYPOINT="cli")
        v.save_gauge(self.status("team-1", 10, 100, 1.0))
        v.save_gauge(self.status("team-1", 20, 100, 3.0))
        v.keep_rate({"usd_per_pct": 0.5, "sessions": 1, "source": "learned"})
        v.write_json(v.account_dir() / "usage.json", {"ts": time.time(), "credits": None, "weeks": {"Fable": 100.0}})
        self.assertEqual(v.gauge("team-2")["windows"]["seven_day"]["pct"], 100)  # same account: shared

        # a Desktop session on the personal account: sees none of it
        self.as_(CLAUDE_CODE_ENTRYPOINT="claude-desktop", CLAUDE_CODE_ACCOUNT_UUID="personal-uuid")
        self.assertIsNone(v.gauge("desktop-1"))
        self.assertEqual(v.known_rate(), (None, ""))
        self.assertEqual(v.samples(), [])
        self.assertEqual(v.usage_page(), {})
        self.assertFalse(v.reads_usage_page())  # /usage would answer for the team login

        # the same Desktop app on the team account: shares it
        self.as_(CLAUDE_CODE_ENTRYPOINT="claude-desktop", CLAUDE_CODE_ACCOUNT_UUID="team-uuid")
        self.assertEqual(v.gauge("desktop-2")["windows"]["seven_day"]["pct"], 100)
        self.assertEqual(v.known_rate()[0], 0.5)

    def test_an_api_key_session_never_gets_plan_windows(self):
        self.as_(CLAUDE_CODE_ENTRYPOINT="cli")
        v.save_gauge(self.status("team-1", 10, 100))
        self.as_(CLAUDE_CODE_ENTRYPOINT="sdk-cli", ANTHROPIC_API_KEY=KEY)
        self.assertIsNone(v.gauge("script-1"))
        self.assertEqual(v.account()["billing"], "api")

    def test_an_unknown_account_borrows_nothing(self):
        (self.cc / ".claude.json").write_text("{}")
        self.as_()
        v.save_gauge(self.status("x-1", 10, 50))
        self.assertIsNone(v.account_dir())
        self.assertIsNone(v.gauge("x-2"))

    def test_every_log_row_says_which_account(self):
        self.as_(CLAUDE_CODE_ENTRYPOINT="claude-desktop", CLAUDE_CODE_ACCOUNT_UUID="personal-uuid")
        v.log({"event": "test"})
        row = json.loads((Path(self.tmp.name) / "log.jsonl").read_text().splitlines()[-1])
        self.assertEqual((row["account"], row["billing"]), (acct.digest("account", "personal-uuid"), "subscription"))


if __name__ == "__main__":
    unittest.main()
