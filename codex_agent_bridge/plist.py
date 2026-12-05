"""Render LaunchAgent plists from the template."""

from __future__ import annotations

import os
import sys

from codex_agent_bridge.config import (
    ConfigError,
    Settings,
    is_protected_dir,
    is_too_broad,
)
from codex_agent_bridge.doctor import collect_findings
from codex_agent_bridge.engine import ensure_private_dir

CHAT_LABEL = "com.example.codex-agent-bridge.chat"
WEBHOOK_LABEL = "com.example.codex-agent-bridge.webhook"


def render_plist(template: str, values: dict[str, str]) -> str:
    rendered = template
    for key, value in values.items():
        token = f"@@{key}@@"
        if key == "START_INTERVAL":
            if not str(value).isdigit():
                raise ConfigError("start interval must be an integer")
            replacement = str(value)
        else:
            replacement = xml_text(str(value))
        if token not in rendered:
            raise ConfigError(f"template is missing {token}")
        rendered = rendered.replace(token, replacement)
    if "@@" in rendered:
        raise ConfigError("template still has an unreplaced placeholder")
    return rendered


def xml_text(value: str) -> str:
    if any(ord(char) < 32 for char in value):
        raise ConfigError("a plist value contains a control character")
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def prepare_agents(
    settings: Settings,
    *,
    python_bin: str,
    program: str,
    agent_dir: str,
    template_path: str,
    home: str,
) -> list[tuple[str, str]]:
    """Create watch folders under ``home``, write plists, and return actions.

    Each action is ``("load", label)`` or ``("bootout", label)``. A config
    that is not ready raises ``ConfigError`` and does not write plists.
    """
    home_dir = os.path.realpath(os.path.expanduser(home))
    _ensure_runtime_dirs(settings, home_dir)
    findings = collect_findings(settings, home_dir)
    for finding in findings:
        if finding.level == "warning":
            print(f"warning: {finding.message}", file=sys.stderr)
    errors = [item.message for item in findings if item.level == "error"]
    if errors:
        raise ConfigError("\n".join(errors))
    try:
        with open(template_path, encoding="utf-8") as handle:
            template = handle.read()
    except OSError as exc:
        raise ConfigError("could not read the LaunchAgent template") from exc
    os.makedirs(agent_dir, exist_ok=True)
    actions = []
    specs = [
        (
            settings.chat.enabled,
            CHAT_LABEL,
            "chat",
            settings.chat.watch_dir,
            "codex-agent-bridge-chat",
        ),
        (
            settings.webhook.enabled,
            WEBHOOK_LABEL,
            "webhook",
            settings.webhook.watch_dir,
            "codex-agent-bridge-webhook",
        ),
    ]
    for enabled, label, mode, watch_dir, log_stem in specs:
        destination = os.path.join(agent_dir, f"{label}.plist")
        if not enabled:
            if os.path.exists(destination):
                os.remove(destination)
                actions.append(("bootout", label))
            continue
        rendered = render_plist(
            template,
            {
                "LABEL": label,
                "PYTHON": python_bin,
                "PROGRAM": program,
                "MODE": mode,
                "HOME": home_dir,
                "CONFIG_PATH": settings.config_path,
                "WATCH_DIR": watch_dir,
                "START_INTERVAL": str(settings.start_interval_seconds),
                "LOG_OUT": os.path.join(settings.log_dir, f"{log_stem}.out"),
                "LOG_ERR": os.path.join(settings.log_dir, f"{log_stem}.err"),
            },
        )
        temporary = destination + ".tmp"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        try:
            os.write(descriptor, rendered.encode("utf-8"))
        finally:
            os.close(descriptor)
        os.replace(temporary, destination)
        actions.append(("load", label))
    return actions


def _ensure_runtime_dirs(settings: Settings, home: str) -> None:
    folders = [settings.log_dir]
    if settings.chat.enabled:
        folders.extend([settings.chat.watch_dir, settings.chat.queue_dir])
    if settings.webhook.enabled:
        folders.append(settings.webhook.watch_dir)
    for folder in folders:
        real = os.path.realpath(folder)
        if real == home or not real.startswith(home + os.sep):
            continue
        if is_protected_dir(folder, home) or is_too_broad(folder, home):
            continue
        os.makedirs(folder, exist_ok=True)
    state_real = os.path.realpath(settings.state_dir)
    if state_real != home and state_real.startswith(home + os.sep):
        ensure_private_dir(settings.state_dir)
