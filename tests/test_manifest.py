"""The plugin manifest: the Vernier key is optional (the hooks, status line and local tools work
without it; the key only adds what needs the API)."""

import json
import unittest
from pathlib import Path

MANIFEST = Path(__file__).resolve().parent.parent / ".claude-plugin" / "plugin.json"


class ManifestTest(unittest.TestCase):
    def test_the_api_key_is_optional(self):
        key = json.loads(MANIFEST.read_text())["userConfig"]["api_key"]
        self.assertFalse(key.get("required", False))
        self.assertTrue(key["sensitive"])
        self.assertIn("Optional", key["description"])


if __name__ == "__main__":
    unittest.main()
