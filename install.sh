#!/bin/bash
# Install the folder watchers as per-user LaunchAgents.
# Re-run this after pulling updates. It copies the program, rewrites the
# plists from templates, and reloads the agents.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="${HOME}/.config/codex-agent-bridge"
CONFIG_PATH="${CODEX_AGENT_BRIDGE_CONFIG:-${CONFIG_DIR}/config.json}"
INSTALL_DIR="${HOME}/Library/Application Support/codex-agent-bridge"
AGENT_DIR="${HOME}/Library/LaunchAgents"
TEMPLATE="${ROOT}/templates/launchagent.plist.template"

usage() {
  cat <<'EOF'
Usage: ./install.sh [install|seed|test]
  install   copy the tool, render LaunchAgents from the template, and load them
  seed      mark files already in the watch folders as seen
  test      check the config, secret file mode, folders, and codex binary
EOF
}

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is required" >&2
  exit 1
fi
PYTHON="$(command -v python3)"

"$PYTHON" - <<'PY'
import sys
if sys.version_info < (3, 9):
    raise SystemExit("python3 3.9 or newer is required")
PY

cmd="${1:-install}"

run_tool() {
  if [[ -x "${INSTALL_DIR}/codex-agent-bridge" ]]; then
    CODEX_AGENT_BRIDGE_CONFIG="$CONFIG_PATH" "$PYTHON" "${INSTALL_DIR}/codex-agent-bridge" "$@"
  else
    CODEX_AGENT_BRIDGE_CONFIG="$CONFIG_PATH" PYTHONPATH="$ROOT" "$PYTHON" -m codex_agent_bridge "$@"
  fi
}

copy_program() {
  mkdir -p "$INSTALL_DIR"
  rm -rf "${INSTALL_DIR}/codex_agent_bridge"
  cp -R "${ROOT}/codex_agent_bridge" "${INSTALL_DIR}/codex_agent_bridge"
  "$PYTHON" - "${INSTALL_DIR}/codex_agent_bridge" <<'PY'
import pathlib, shutil, sys
root = pathlib.Path(sys.argv[1])
for path in list(root.rglob("__pycache__")):
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
PY
  cp "${ROOT}/bin/codex-agent-bridge" "${INSTALL_DIR}/codex-agent-bridge"
  chmod 755 "${INSTALL_DIR}/codex-agent-bridge"
}

ensure_config() {
  mkdir -p "$CONFIG_DIR"
  chmod 700 "$CONFIG_DIR" || true
  if [[ ! -f "$CONFIG_PATH" ]]; then
    cp "${ROOT}/config.example.json" "$CONFIG_PATH"
    chmod 600 "$CONFIG_PATH"
    cat <<EOF
Wrote ${CONFIG_PATH}
Edit the folders, prefixes, thread id, and webhook URL.
Create the webhook secret file (mode 600), then run ./install.sh again.
EOF
    exit 0
  fi
}

install_agents() {
  if ! command -v launchctl >/dev/null 2>&1; then
    echo "launchctl is not available. Install on the Mac that should watch the folders." >&2
    exit 1
  fi
  ensure_config
  copy_program
  local manifest
  manifest="$(mktemp)"
  # shellcheck disable=SC2064
  trap "rm -f '$manifest'" EXIT
  CODEX_AGENT_BRIDGE_CONFIG="$CONFIG_PATH" PYTHONPATH="$INSTALL_DIR" \
    "$PYTHON" -m codex_agent_bridge prepare-install \
      --python "$PYTHON" \
      --program "${INSTALL_DIR}/codex-agent-bridge" \
      --agent-dir "$AGENT_DIR" \
      --template "$TEMPLATE" \
      --home "$HOME" >"$manifest"
  local uid domain action label
  uid="$(id -u)"
  domain="gui/${uid}"
  while read -r action label; do
    [[ -z "${action:-}" ]] && continue
    local plist="${AGENT_DIR}/${label}.plist"
    if [[ "$action" == "load" ]]; then
      launchctl bootout "${domain}/${label}" >/dev/null 2>&1 || true
      launchctl bootstrap "$domain" "$plist"
      echo "Loaded ${label}"
    elif [[ "$action" == "bootout" ]]; then
      launchctl bootout "${domain}/${label}" >/dev/null 2>&1 || true
      echo "Unloaded ${label}"
    else
      echo "Unexpected installer action: ${action}" >&2
      exit 1
    fi
  done <"$manifest"
}

case "$cmd" in
  install)
    install_agents
    ;;
  seed)
    run_tool seed all
    ;;
  test)
    if [[ ! -f "$CONFIG_PATH" ]]; then
      echo "No config at ${CONFIG_PATH}. Copy config.example.json there and edit it." >&2
      exit 1
    fi
    PYTHONPATH="$ROOT" CODEX_AGENT_BRIDGE_CONFIG="$CONFIG_PATH" \
      "$PYTHON" -m codex_agent_bridge test
    ;;
  -h|--help|help)
    usage
    ;;
  *)
    usage >&2
    exit 2
    ;;
esac
