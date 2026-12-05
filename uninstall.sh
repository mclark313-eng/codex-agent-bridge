#!/bin/bash
# Unload the folder watchers and remove their LaunchAgent plists.
# The config, webhook secret, state, and logs are left in place.

set -euo pipefail

if ! command -v launchctl >/dev/null 2>&1; then
  echo "launchctl is not available. This uninstaller is for macOS." >&2
  exit 1
fi

AGENT_DIR="${HOME}/Library/LaunchAgents"
DOMAIN="gui/$(id -u)"
LABELS=(
  "com.example.codex-agent-bridge.chat"
  "com.example.codex-agent-bridge.webhook"
)

for label in "${LABELS[@]}"; do
  launchctl bootout "${DOMAIN}/${label}" >/dev/null 2>&1 || true
  rm -f "${AGENT_DIR}/${label}.plist"
  echo "Removed ${label}"
done

cat <<'EOF'
The watchers are unloaded.
Config, the webhook secret, state, and logs were left in place.
Delete ~/.config/codex-agent-bridge if you want the config and secret gone.
Delete ~/Library/Application Support/codex-agent-bridge if you want the copy and seen-state gone.
EOF
