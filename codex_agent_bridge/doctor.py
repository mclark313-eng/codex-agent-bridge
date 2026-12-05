"""Check that a config is ready before launchd is loaded."""

from __future__ import annotations

import os
from dataclasses import dataclass

from codex_agent_bridge.config import (
    PLACEHOLDER_THREAD,
    Settings,
    is_protected_dir,
    is_too_broad,
    same_or_nested,
    thread_is_placeholder,
    webhook_is_placeholder,
)
from codex_agent_bridge.webhook import check_secret_file


@dataclass
class Finding:
    level: str
    message: str


def collect_findings(settings: Settings, home: str | None = None) -> list[Finding]:
    home_dir = os.path.realpath(os.path.expanduser(home or "~"))
    findings: list[Finding] = []
    if settings.chat.enabled:
        findings.extend(_watch_findings("chat", settings.chat.watch_dir, home_dir))
        if thread_is_placeholder(settings.chat.thread_id):
            findings.append(
                Finding(
                    "error",
                    f"chat.thread_id is still {PLACEHOLDER_THREAD}. Set it to the UUID "
                    "or exact name of the open Codex thread.",
                )
            )
        if not os.path.isfile(settings.chat.codex_bin) or not os.access(
            settings.chat.codex_bin, os.X_OK
        ):
            findings.append(
                Finding(
                    "error",
                    "codex binary was not found or is not executable: "
                    f"{settings.chat.codex_bin}",
                )
            )
        if same_or_nested(settings.chat.watch_dir, settings.chat.queue_dir):
            findings.append(
                Finding(
                    "error",
                    "chat.queue_dir is inside the chat watch folder. "
                    "Use a separate queue folder.",
                )
            )
        if not os.path.isdir(settings.chat.queue_dir):
            findings.append(
                Finding("error", f"queue folder does not exist: {settings.chat.queue_dir}")
            )
    if settings.webhook.enabled:
        findings.extend(_watch_findings("webhook", settings.webhook.watch_dir, home_dir))
        if webhook_is_placeholder(settings.webhook.url):
            findings.append(
                Finding(
                    "error",
                    "webhook.url is still an example address. Set it to your agent webhook.",
                )
            )
        problem = check_secret_file(settings.webhook.secret_file)
        if problem:
            findings.append(Finding("error", problem))
    if settings.chat.enabled and settings.webhook.enabled:
        if same_or_nested(settings.chat.queue_dir, settings.webhook.watch_dir) or same_or_nested(
            settings.webhook.watch_dir, settings.chat.queue_dir
        ):
            findings.append(
                Finding(
                    "error",
                    "The queue folder and the webhook watch folder overlap, so a "
                    "backup record could be posted back to the agent.",
                )
            )
        if os.path.realpath(settings.chat.watch_dir) == os.path.realpath(settings.webhook.watch_dir):
            findings.append(
                Finding(
                    "warning",
                    "The chat and webhook watchers use the same folder. "
                    "Keep their prefixes different so one delivery cannot wake the other.",
                )
            )
    for label, folder in (
        ("state_dir", settings.state_dir),
        ("log_dir", settings.log_dir),
    ):
        if is_too_broad(folder, home_dir):
            findings.append(Finding("error", f"{label} is too broad: {folder}"))
    return findings


def _watch_findings(mode: str, folder: str, home: str) -> list[Finding]:
    findings = []
    if is_too_broad(folder, home):
        findings.append(Finding("error", f"{mode} watch folder is too broad: {folder}"))
        return findings
    if is_protected_dir(folder, home):
        findings.append(
            Finding(
                "error",
                f"{mode} watch folder is inside Documents, Desktop, or Downloads. "
                "Move it outside those folders so launchd can read it.",
            )
        )
    if not os.path.isdir(folder):
        findings.append(Finding("error", f"{mode} watch folder does not exist: {folder}"))
    return findings
