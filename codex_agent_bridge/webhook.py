"""POST a new file to an AI agent webhook, signed with HMAC-SHA256."""

from __future__ import annotations

import datetime
import json
import os
import urllib.error
import urllib.request

from codex_agent_bridge import __version__
from codex_agent_bridge.config import (
    ConfigError,
    Settings,
    mode_paths,
    webhook_is_placeholder,
)
from codex_agent_bridge.engine import (
    DeliveryError,
    make_logger,
    process_watch,
    read_capped,
)
from codex_agent_bridge.signing import sign_body

WEBHOOK_TIMEOUT = 30
MAX_SECRET_BYTES = 4096


def check_secret_file(path: str) -> str | None:
    if os.path.islink(path):
        return "Use a regular file for the webhook secret, with chmod 600."
    if not os.path.isfile(path):
        return f"webhook secret file is missing: {path}"
    if os.stat(path).st_mode & 0o077:
        return f"webhook secret file is readable by others. Run chmod 600 on {path}"
    return None


def read_secret(path: str) -> bytes:
    problem = check_secret_file(path)
    if problem:
        raise DeliveryError("secret_file", problem)
    try:
        with open(path, "rb") as handle:
            secret = handle.read(MAX_SECRET_BYTES + 1)
    except OSError:
        raise DeliveryError("secret_file", "webhook secret file could not be read") from None
    secret = secret.strip()
    if not secret or len(secret) > MAX_SECRET_BYTES:
        raise DeliveryError("secret_file", "webhook secret file is empty or unexpectedly large")
    return secret


def build_payload(
    *,
    folder_label: str,
    name: str,
    path: str,
    modified: str,
    content: str | None,
    truncated: bool,
    redacted: bool,
) -> dict:
    payload = {
        "event": "new_file",
        "filename": name,
        "folder": folder_label,
        "modified": modified,
        "path": os.path.realpath(path),
        "redacted": redacted,
    }
    if redacted:
        return payload
    payload["content"] = content if content is not None else ""
    payload["truncated"] = truncated
    return payload


def encode_payload(payload: dict) -> bytes:
    """Stable bytes that are both signed and posted."""
    return json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def default_poster(url: str, body: bytes, headers: dict, timeout: int) -> int:
    request = urllib.request.Request(url, data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status)
    except urllib.error.HTTPError as exc:
        return int(exc.code)
    except (urllib.error.URLError, TimeoutError, OSError):
        raise DeliveryError("webhook_network", "webhook request failed") from None


def run(
    settings: Settings,
    *,
    seed: bool = False,
    sleep=None,
    now=None,
    poster=None,
    emit_notification=None,
    log=None,
):
    if not settings.webhook.enabled:
        (log or (lambda _message: None))("webhook: disabled")
        return {
            "action": "disabled",
            "seeded": 0,
            "delivered": [],
            "skipped_redacted": [],
            "held": [],
            "failed": [],
            "gave_up": [],
            "unstable": [],
        }
    if not seed and webhook_is_placeholder(settings.webhook.url):
        raise ConfigError("Set webhook.url to your agent webhook before delivering.")
    state_path, lock_path, log_path = mode_paths(settings, "webhook")
    write = log or make_logger(log_path)
    if not seed:
        write(f"webhook: codex-agent-bridge {__version__}")
    send = poster or default_poster

    def handler(name: str, path: str, redacted: bool) -> None:
        modified = datetime.datetime.fromtimestamp(
            os.path.getmtime(path)
        ).astimezone().isoformat(timespec="seconds")
        if redacted:
            content, truncated = None, False
        else:
            content, truncated = read_capped(path, settings.webhook.max_content_bytes)
        payload = build_payload(
            folder_label=settings.webhook.folder_label,
            name=name,
            path=path,
            modified=modified,
            content=content,
            truncated=truncated,
            redacted=redacted,
        )
        body = encode_payload(payload)
        secret = read_secret(settings.webhook.secret_file)
        signature = sign_body(secret, body)
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "codex-agent-bridge",
            "X-Hub-Signature-256": signature,
        }
        status = send(settings.webhook.url, body, headers, WEBHOOK_TIMEOUT)
        if not isinstance(status, int) or not 200 <= status < 300:
            code = status if isinstance(status, int) else "error"
            raise DeliveryError(f"webhook_http_{code}", f"webhook returned HTTP {code}")
        write(f"webhook: sent {name} -> HTTP {status}")

    def failure_text(name, attempts, maximum, exc: DeliveryError) -> str:
        return (
            f"Couldn't send {name} to the webhook ({exc.detail}). "
            f"Will retry ({attempts}/{maximum})."
        )

    def gave_up_text(name, attempts, maximum) -> str:
        return (
            f"Couldn't send {name} to the webhook. "
            f"Gave up after {attempts} of {maximum} tries. Check the log."
        )

    def cap_text(name, cap) -> str:
        return (
            f"Held {name}. Reached the {cap} deliveries per hour cap. Will try later."
        )

    kwargs = {
        "mode": "webhook",
        "watch_dir": settings.webhook.watch_dir,
        "prefix": settings.webhook.prefix,
        "state_path": state_path,
        "lock_path": lock_path,
        "redact_keywords": settings.redact_keywords,
        "stability_seconds": settings.stability_seconds,
        "max_runs_per_hour": settings.webhook.max_runs_per_hour,
        "max_attempts": settings.webhook.max_attempts,
        "notify_cooldown_seconds": settings.notify_cooldown_seconds,
        "handler": handler,
        "failure_text": failure_text,
        "gave_up_text": gave_up_text,
        "cap_text": cap_text,
        "skip_redacted": False,
        "seed": seed,
        "now": now,
        "emit_notification": emit_notification,
        "log": write,
    }
    if sleep is not None:
        kwargs["sleep"] = sleep
    return process_watch(**kwargs)
