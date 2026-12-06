"""Which account a Claude Code session runs on, and how it is billed. Standard library only.

Many accounts can be in use on one computer at once: a terminal on a team plan, the Desktop app on
a personal plan, `claude -p` scripts on an API key, a second login under CLAUDE_CONFIG_DIR, a cloud
provider or a company gateway. Everything the plugin learns about a plan (its windows, what 1% of
a window costs, the /usage page) belongs to one account and is kept under that account's key, so
nothing one account says is ever shown for another. How the account is told apart, and what was
seen on real sessions, is in docs/accounts.md.

`who()` reads only the session's environment and Claude Code's own files; it runs no command
(`claude auth status` ignores a rejected API key, and from a Desktop session it answers for the
terminal's login: both seen Dec 6). Hooks and the status line are started by the session, so they
carry its environment.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

CLOUD = {"CLAUDE_CODE_USE_BEDROCK": "bedrock", "CLAUDE_CODE_USE_VERTEX": "vertex", "CLAUDE_CODE_USE_FOUNDRY": "foundry"}
CLOUD_PLACE = ("AWS_REGION", "AWS_PROFILE", "ANTHROPIC_VERTEX_PROJECT_ID", "CLOUD_ML_REGION", "ANTHROPIC_FOUNDRY_RESOURCE")
PLAN_NAMES = {"claude_team": "team", "claude_max": "max", "claude_pro": "pro", "claude_enterprise": "enterprise"}
LABELS = {"api": "API key", "cloud": "cloud", "gateway": "gateway"}


def digest(*parts: str) -> str:
    """12 hex characters: enough to tell accounts apart, never the value itself."""
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:12]


def config_dir(env: dict) -> Path:
    return Path(env["CLAUDE_CONFIG_DIR"]) if env.get("CLAUDE_CONFIG_DIR") else Path.home() / ".claude"


def global_config(env: dict) -> dict:
    """Claude Code's own state file: the stored login (oauthAccount) and the answers given about an
    API key found in the environment (customApiKeyResponses, by the key's last 20 characters)."""
    p = config_dir(env) / ".claude.json" if env.get("CLAUDE_CONFIG_DIR") else Path.home() / ".claude.json"
    try:
        data = json.loads(p.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def has_key_helper(env: dict, cwd: str | None) -> bool:
    """An apiKeyHelper in the user's or the project's settings: Claude Code then bills that key."""
    files = [config_dir(env) / "settings.json"]
    if cwd:
        files += [Path(cwd) / ".claude" / "settings.json", Path(cwd) / ".claude" / "settings.local.json"]
    for f in files:
        try:
            if json.loads(f.read_text()).get("apiKeyHelper"):
                return True
        except (OSError, ValueError, AttributeError):
            pass
    return False


def login_account(env: dict | None = None) -> dict | None:
    """The claude.ai login Claude Code keeps for this config folder (what `claude -p /usage` reads)."""
    env = os.environ if env is None else env
    a = global_config(env).get("oauthAccount") or {}
    if not a.get("accountUuid"):
        return None
    plan = PLAN_NAMES.get(a.get("organizationType") or "", (a.get("organizationType") or "").replace("claude_", "") or None)
    return {"key": digest("account", a["accountUuid"]), "plan": plan, "extra_usage": a.get("hasExtraUsageEnabled")}


def who(env: dict | None = None, cwd: str | None = None) -> dict:
    """The account and billing of the session whose environment this is. First match wins, in the
    order Claude Code itself uses (cloud, gateway token, API key, key helper, OAuth token, login),
    with two things Claude Code does that its precedence list does not say: the Desktop app passes
    its own account (and ignores ANTHROPIC_API_KEY), and an API key the person rejected in an
    interactive session is not used, while `claude -p` uses it anyway.

    Returns key (None: cannot tell, nothing is shared), billing (subscription, api, cloud,
    gateway, unknown), label (for the status line), plan (team, max, ... when known), source."""
    env = os.environ if env is None else env
    cwd = cwd or env.get("CLAUDE_PROJECT_DIR")
    entry = env.get("CLAUDE_CODE_ENTRYPOINT") or ""
    base = {"entrypoint": entry}

    for var, provider in CLOUD.items():
        if env.get(var) and env[var] not in ("0", "false"):
            place = [env.get(k, "") for k in CLOUD_PLACE]
            return {**base, "key": digest("cloud", provider, *place), "billing": "cloud", "label": f"cloud ({provider})", "plan": None, "source": provider}
    if env.get("ANTHROPIC_AUTH_TOKEN"):
        return {**base, "key": digest("gateway", env.get("ANTHROPIC_BASE_URL", ""), env["ANTHROPIC_AUTH_TOKEN"]), "billing": "gateway", "label": "gateway", "plan": None, "source": "auth_token"}
    if env.get("CLAUDE_CODE_ACCOUNT_UUID"):  # the Desktop app (or another host) says which account
        plan = env.get("CLAUDE_CODE_SUBSCRIPTION_TYPE")
        return {**base, "key": digest("account", env["CLAUDE_CODE_ACCOUNT_UUID"]), "billing": "subscription", "label": f"plan {plan}" if plan else "plan", "plan": plan, "source": "host"}
    key = env.get("ANTHROPIC_API_KEY")
    if key:
        answers = global_config(env).get("customApiKeyResponses") or {}
        rejected = key[-20:] in (answers.get("rejected") or [])
        if entry == "sdk-cli" or not rejected:  # `claude -p` uses the key even when rejected
            return {**base, "key": digest("api_key", key[-20:]), "billing": "api", "label": "API key", "plan": None, "source": "api_key"}
    if has_key_helper(env, cwd):
        return {**base, "key": digest("api_key_helper", str(config_dir(env)), cwd or ""), "billing": "api", "label": "API key", "plan": None, "source": "api_key_helper"}
    if env.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return {**base, "key": digest("oauth_token", env["CLAUDE_CODE_OAUTH_TOKEN"]), "billing": "subscription", "label": "plan", "plan": None, "source": "oauth_token"}
    login = login_account(env)
    if login:
        return {**base, "key": login["key"], "billing": "subscription", "label": f"plan {login['plan']}" if login["plan"] else "plan", "plan": login["plan"], "source": "login", "extra_usage": login["extra_usage"]}
    return {**base, "key": None, "billing": "unknown", "label": "", "plan": None, "source": "none"}
