"""Push a new note into an open Codex desktop chat with ``codex queue``.

``--resume`` is intentionally absent. The ChatGPT app holds the writer lock
for an open thread, so a resume attempt fails with "already has an active
writer". ``codex queue`` only stores the message. The open app drains it.
"""

from __future__ import annotations

import datetime
import os
import re
import subprocess

from codex_agent_bridge import __version__
from codex_agent_bridge.config import (
    ConfigError,
    Settings,
    mode_paths,
    thread_is_placeholder,
)
from codex_agent_bridge.engine import (
    DeliveryError,
    append_private,
    make_logger,
    process_watch,
    read_capped,
)

QUEUE_TIMEOUT = 60
QUEUED_ID = re.compile(r"Queued message\s+(\S+)")


def build_chat_message(
    name: str,
    path: str,
    text: str,
    truncated: bool,
    preamble: str,
    footer: str,
) -> str:
    lines = []
    if preamble.strip():
        lines.append(preamble.rstrip())
    lines.append(f"New note: {name}")
    lines.append(f"Path: {os.path.realpath(path)}")
    lines.append("")
    body = text
    if truncated:
        body += "\n[note truncated]"
    lines.append(body)
    if footer.strip():
        lines.append("")
        lines.append(footer.rstrip())
    return "\n".join(lines) + "\n"


def build_queue_command(codex_bin: str, thread_id: str, message: str) -> list[str]:
    """Argv for a store-only queue push. This never includes ``--resume``."""
    if thread_is_placeholder(thread_id) or thread_id.startswith("-"):
        raise DeliveryError("thread_id", "Set chat.thread_id to the open Codex thread")
    flag_portion = ["queue", "--thread", thread_id, "--message"]
    if "--resume" in flag_portion or "resume" in flag_portion:
        raise DeliveryError("resume_refused", "refusing to pass --resume")
    return [codex_bin, *flag_portion, message]


def parse_queue_output(returncode: int, output: str) -> str:
    text = output or ""
    if returncode != 0 or "Queued message" not in text:
        raise DeliveryError("queue_fail", "codex queue did not accept the message")
    match = QUEUED_ID.search(text)
    return match.group(1) if match else "unknown"


def backup_name(source_name: str, stamp: str | None = None) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", source_name).strip("._") or "note"
    qname = f"QUEUE_{safe}"
    if not qname.lower().endswith(".md"):
        qname += ".md"
    if stamp:
        qname = qname[:-3] + "_" + stamp + ".md"
    return qname


def backup_exists(queue_dir: str, source_name: str) -> bool:
    qname = backup_name(source_name)
    if os.path.exists(os.path.join(queue_dir, qname)):
        return True
    stem = qname[:-3] + "_"
    try:
        names = os.listdir(queue_dir)
    except OSError:
        return False
    return any(name.startswith(stem) and name.endswith(".md") for name in names)


def write_backup(
    queue_dir: str,
    source_name: str,
    source_path: str,
    message_id: str,
    message: str,
    queued_at: str,
) -> str:
    os.makedirs(queue_dir, exist_ok=True)
    qname = backup_name(source_name)
    destination = os.path.join(queue_dir, qname)
    if os.path.exists(destination):
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        qname = backup_name(source_name, stamp)
        destination = os.path.join(queue_dir, qname)
    if os.path.basename(destination) != qname:
        raise DeliveryError("backup_path", "could not write the queue backup")
    if os.path.realpath(os.path.dirname(destination)) != os.path.realpath(queue_dir):
        raise DeliveryError("backup_path", "could not write the queue backup")
    record = (
        f"# Queued from {source_name}\n\n"
        f"- Source: {os.path.realpath(source_path)}\n"
        f"- Queued: {queued_at}\n"
        f"- Mode: pushed with `codex queue` (no --resume)\n"
        f"- Queued message id: {message_id}\n\n"
        f"## Delivered text\n\n{message}\n"
    )
    _write_new(destination, record)
    index_line = f"- {queued_at} | {source_name} | queued message {message_id} | {qname}\n"
    append_private(os.path.join(queue_dir, "QUEUE_INDEX.md"), index_line)
    return destination


def default_runner(argv: list[str]):
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=QUEUE_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise DeliveryError("queue_timeout", "codex queue timed out") from None
    except OSError:
        raise DeliveryError("queue_exec", "codex queue could not be started") from None


def run(
    settings: Settings,
    *,
    seed: bool = False,
    sleep=None,
    now=None,
    runner=None,
    emit_notification=None,
    log=None,
):
    if not settings.chat.enabled:
        (log or (lambda _message: None))("chat: disabled")
        result = {
            "action": "disabled",
            "seeded": 0,
            "delivered": [],
            "skipped_redacted": [],
            "held": [],
            "failed": [],
            "gave_up": [],
            "unstable": [],
        }
        return result
    if not seed and thread_is_placeholder(settings.chat.thread_id):
        raise ConfigError(
            "Set chat.thread_id to the UUID or exact name of the open Codex thread."
        )
    state_path, lock_path, log_path = mode_paths(settings, "chat")
    write = log or make_logger(log_path)
    if not seed:
        write(f"chat: codex-agent-bridge {__version__}")
    execute = runner or default_runner

    def handler(name: str, path: str, _redacted: bool) -> None:
        text, truncated = read_capped(path, settings.chat.max_note_bytes)
        message = build_chat_message(
            name,
            path,
            text,
            truncated,
            settings.chat.preamble,
            settings.chat.footer,
        )
        argv = build_queue_command(settings.chat.codex_bin, settings.chat.thread_id, message)
        completed = execute(argv)
        output = (completed.stdout or "") + "\n" + (completed.stderr or "")
        message_id = parse_queue_output(completed.returncode, output)
        queued_at = datetime.datetime.now().isoformat(timespec="seconds")
        try:
            backup = write_backup(
                settings.chat.queue_dir,
                name,
                path,
                message_id,
                message,
                queued_at,
            )
        except (DeliveryError, OSError):
            write(f"chat: queued {name} but could not write the backup record")
            backup = ""
        write(f"chat: queued {name} message {message_id} -> {backup}")

    def failure_text(name, attempts, maximum, exc: DeliveryError) -> str:
        return (
            f"Couldn't push {name} into the Codex chat ({exc.detail}). "
            f"Will retry ({attempts}/{maximum})."
        )

    def gave_up_text(name, attempts, maximum) -> str:
        if backup_exists(settings.chat.queue_dir, name):
            where = "A copy is in the queue folder."
        else:
            where = "Check the log."
        return (
            f"Couldn't push {name} into the Codex chat. "
            f"Gave up after {attempts} of {maximum} tries. {where}"
        )

    def cap_text(name, cap) -> str:
        return (
            f"Held {name}. Reached the {cap} deliveries per hour cap. Will try later."
        )

    kwargs = {
        "mode": "chat",
        "watch_dir": settings.chat.watch_dir,
        "prefix": settings.chat.prefix,
        "state_path": state_path,
        "lock_path": lock_path,
        "redact_keywords": settings.redact_keywords,
        "stability_seconds": settings.stability_seconds,
        "max_runs_per_hour": settings.chat.max_runs_per_hour,
        "max_attempts": settings.chat.max_attempts,
        "notify_cooldown_seconds": settings.notify_cooldown_seconds,
        "handler": handler,
        "failure_text": failure_text,
        "gave_up_text": gave_up_text,
        "cap_text": cap_text,
        "skip_redacted": True,
        "seed": seed,
        "now": now,
        "emit_notification": emit_notification,
        "log": write,
    }
    if sleep is not None:
        kwargs["sleep"] = sleep
    return process_watch(**kwargs)


def _write_new(path: str, text: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(descriptor, text.encode("utf-8"))
    finally:
        os.close(descriptor)
    os.chmod(path, 0o600)
