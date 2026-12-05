"""Shared fixtures for the unit tests. No network and no desktop app."""

from __future__ import annotations

import json
import os

from codex_agent_bridge.config import load_config


def write_config(tmp: str, **updates) -> str:
    inbox = os.path.join(tmp, "Inbox")
    outbox = os.path.join(tmp, "Outbox")
    queue = os.path.join(tmp, "Queue")
    for folder in (inbox, outbox, queue):
        os.makedirs(folder, exist_ok=True)
    secret = os.path.join(tmp, "webhook.secret")
    if not os.path.exists(secret):
        descriptor = os.open(secret, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(descriptor, b"example-secret\n")
        finally:
            os.close(descriptor)
    config = {
        "chat": {
            "enabled": True,
            "watch_dir": inbox,
            "queue_dir": queue,
            "prefix": "NOTE_",
            "thread_id": "thread-example",
            "codex_bin": "/usr/bin/true",
            "max_note_bytes": 1024,
            "max_runs_per_hour": 15,
            "max_attempts": 3,
        },
        "webhook": {
            "enabled": True,
            "watch_dir": outbox,
            "prefix": "RESULT_",
            "url": "https://hooks.example.test/webhook",
            "secret_file": secret,
            "folder_label": "Outbox",
            "max_content_bytes": 1024,
            "max_runs_per_hour": 15,
            "max_attempts": 3,
        },
        "redact_keywords": ["CODES"],
        "stability_seconds": 0,
        "notify_cooldown_seconds": 600,
        "state_dir": os.path.join(tmp, "state"),
        "log_dir": os.path.join(tmp, "logs"),
        "start_interval_seconds": 300,
    }
    _merge(config, updates)
    path = os.path.join(tmp, "config.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(config, handle)
    return path


def load_settings(tmp: str, **updates):
    return load_config(write_config(tmp, **updates))


def silence():
    return {"emit_notification": lambda _text: None, "log": lambda _message: None}


def _merge(base: dict, updates: dict) -> None:
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
