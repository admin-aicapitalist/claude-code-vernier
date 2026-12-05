#!/usr/bin/env bash
# Try the plugin in a fresh Claude Code session against a local Vernier API (a checkout of the
# API repo, VERNIER_API_REPO; today's prices), without touching your settings or staging. Everything it starts stops
# when Claude Code exits.
#
#   dev/try-local.sh                       # asks (enforce, the default)
#   VERNIER_MODE=shadow dev/try-local.sh   # notes only
#   VERNIER_SPEND_CAP_USD=5 dev/try-local.sh -- --model sonnet
set -euo pipefail
PLUGIN="$(cd "$(dirname "$0")/.." && pwd)"
API_REPO="${VERNIER_API_REPO:-$HOME/Documents/projects/vernier-campaign}"
PORT="${VERNIER_LOCAL_PORT:-8787}"
STATE="${VERNIER_STATE_DIR:-$HOME/.vernier/claude-code}"
mkdir -p "$STATE"

KEY="vk_local_$(python3 -c 'import secrets; print(secrets.token_hex(12))')"
export VERNIER_API_KEYS="$KEY" VERNIER_API_KEY="$KEY" VERNIER_API_URL="http://127.0.0.1:$PORT"
export VERNIER_ENV=local VERNIER_STATE_DIR="$STATE"

uv run --directory "$API_REPO" vernier-api migrate > "$STATE/migrate.log" 2>&1
if [ ! -f "$STATE/prices-refreshed" ] || [ -n "$(find "$STATE/prices-refreshed" -mmin +1440)" ]; then
  echo "refreshing prices ..."
  uv run --directory "$API_REPO" vernier-api prices refresh > "$STATE/prices-refresh.log" 2>&1
  touch "$STATE/prices-refreshed"
fi

uv run --directory "$API_REPO" vernier-api serve --port "$PORT" > "$STATE/api.log" 2>&1 &
API_PID=$!
trap 'kill $API_PID 2>/dev/null || true' EXIT
for _ in $(seq 50); do
  curl -sf "http://127.0.0.1:$PORT/healthz" > /dev/null && break
  sleep 0.2
done
curl -sf "http://127.0.0.1:$PORT/healthz" > /dev/null || { echo "API did not start, see $STATE/api.log"; exit 1; }

cat > "$STATE/settings.json" <<JSON
{"statusLine": {"type": "command", "command": "python3 $PLUGIN/statusline/vernier_statusline.py"}}
JSON
[ "${1:-}" = "--" ] && shift
claude --plugin-dir "$PLUGIN" --settings "$STATE/settings.json" "$@"
