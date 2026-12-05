"""Load the user config. The webhook secret is never read from this file."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from urllib.parse import urlparse

DEFAULT_CODEX_BIN = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"
DEFAULT_PREAMBLE = "[Automatic delivery from a folder watcher]"
DEFAULT_FOOTER = (
    "Please read this note and reply in this chat with a short summary, "
    "proposed actions, and open questions. Do not change files or start work "
    "until you are asked to in this chat."
)
PLACEHOLDER_THREAD = "YOUR_THREAD_ID"
PLACEHOLDER_URL = "https://example.com/webhook"
FORBIDDEN_KEYS = {
    "secret",
    "webhook_secret",
    "signing_secret",
    "hmac_secret",
    "password",
    "token",
}
MAX_BODY_BYTES = 2 * 1024 * 1024


class ConfigError(Exception):
    """The config file is missing, unreadable, or invalid."""


@dataclass
class ChatSettings:
    enabled: bool
    watch_dir: str
    queue_dir: str
    prefix: str
    thread_id: str
    codex_bin: str
    max_note_bytes: int
    max_runs_per_hour: int
    max_attempts: int
    preamble: str
    footer: str


@dataclass
class WebhookSettings:
    enabled: bool
    watch_dir: str
    prefix: str
    url: str
    secret_file: str
    folder_label: str
    max_content_bytes: int
    max_runs_per_hour: int
    max_attempts: int


@dataclass
class Settings:
    chat: ChatSettings
    webhook: WebhookSettings
    redact_keywords: list[str]
    stability_seconds: float
    notify_cooldown_seconds: float
    state_dir: str
    log_dir: str
    start_interval_seconds: int
    config_path: str


def default_config_path() -> str:
    override = os.environ.get("CODEX_AGENT_BRIDGE_CONFIG")
    if override:
        return os.path.expanduser(override)
    return os.path.join(os.path.expanduser("~"), ".config", "codex-agent-bridge", "config.json")


def load_config(path: str | None = None) -> Settings:
    config_path = os.path.abspath(os.path.expanduser(path or default_config_path()))
    try:
        with open(config_path, "rb") as handle:
            raw_bytes = handle.read()
    except OSError as exc:
        raise ConfigError(f"could not read config file {config_path}") from exc
    text = raw_bytes.decode("utf-8-sig")
    data = _parse_config_text(config_path, text)
    if not isinstance(data, dict):
        raise ConfigError("config file must be a JSON or TOML object")
    _reject_inline_secrets(data, "config")
    chat_raw = _section(data, "chat")
    webhook_raw = _section(data, "webhook")
    chat = _load_chat(chat_raw)
    webhook = _load_webhook(webhook_raw)
    keywords = _string_list(data.get("redact_keywords", ["CODES"]), "redact_keywords")
    stability = _number(data.get("stability_seconds", 2), "stability_seconds")
    if stability < 0 or stability > 30:
        raise ConfigError("stability_seconds must be between 0 and 30")
    cooldown = _number(data.get("notify_cooldown_seconds", 600), "notify_cooldown_seconds")
    if cooldown < 0 or cooldown > 86400:
        raise ConfigError("notify_cooldown_seconds must be between 0 and 86400")
    interval = _integer(data.get("start_interval_seconds", 300), "start_interval_seconds")
    if interval < 30 or interval > 86400:
        raise ConfigError("start_interval_seconds must be between 30 and 86400")
    state_dir = _expand_path(
        data.get("state_dir") or "~/Library/Application Support/codex-agent-bridge/state",
        "state_dir",
    )
    log_dir = _expand_path(data.get("log_dir") or "~/Library/Logs", "log_dir")
    return Settings(
        chat=chat,
        webhook=webhook,
        redact_keywords=keywords,
        stability_seconds=float(stability),
        notify_cooldown_seconds=float(cooldown),
        state_dir=state_dir,
        log_dir=log_dir,
        start_interval_seconds=interval,
        config_path=config_path,
    )


def mode_paths(settings: Settings, mode: str) -> tuple[str, str, str]:
    state_path = os.path.join(settings.state_dir, f"{mode}.json")
    lock_path = os.path.join(settings.state_dir, f"{mode}.lock")
    log_path = os.path.join(settings.log_dir, f"codex-agent-bridge-{mode}.log")
    return state_path, lock_path, log_path


def thread_is_placeholder(thread_id: str) -> bool:
    return thread_id.strip() in {"", PLACEHOLDER_THREAD}


def webhook_is_placeholder(url: str) -> bool:
    parsed = urlparse(url)
    if url.rstrip("/") == PLACEHOLDER_URL:
        return True
    return (parsed.hostname or "").lower() in {"example.com", "example.org"}


def same_or_nested(parent: str, child: str) -> bool:
    parent_real = os.path.realpath(parent)
    child_real = os.path.realpath(child)
    return child_real == parent_real or child_real.startswith(parent_real + os.sep)


def is_protected_dir(path: str, home: str) -> bool:
    """True when ``path`` is inside Documents, Desktop, or Downloads."""
    real = os.path.realpath(path)
    for name in ("Documents", "Desktop", "Downloads"):
        root = os.path.realpath(os.path.join(home, name))
        if real == root or real.startswith(root + os.sep):
            return True
    return False


def is_too_broad(path: str, home: str) -> bool:
    real = os.path.realpath(path)
    home_real = os.path.realpath(home)
    broad = {home_real}
    for candidate in ("/", "/tmp", "/var", "/private"):
        broad.add(candidate)
        broad.add(os.path.realpath(candidate))
    parent = os.path.dirname(home_real)
    if parent and parent != "/":
        broad.add(parent)
    return real in broad


def _parse_config_text(path: str, text: str):
    if path.endswith(".toml"):
        try:
            import tomllib
        except ImportError as exc:
            raise ConfigError(
                "TOML config needs Python 3.11 or newer. Use a .json config file instead."
            ) from exc
        try:
            return tomllib.loads(text)
        except Exception as exc:
            raise ConfigError(f"could not parse TOML config {path}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"could not parse JSON config {path}") from exc


def _reject_inline_secrets(value, where: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in FORBIDDEN_KEYS:
                raise ConfigError(
                    f"{where}.{key} is not allowed. Store the webhook secret in a file "
                    "and set webhook.secret_file to that path."
                )
            _reject_inline_secrets(item, f"{where}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _reject_inline_secrets(item, f"{where}[{index}]")


def _section(data: dict, name: str) -> dict:
    value = data.get(name, {})
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{name} must be a table")
    return value


def _load_chat(raw: dict) -> ChatSettings:
    enabled = _bool(raw.get("enabled", True), "chat.enabled")
    watch_dir = _expand_path(raw.get("watch_dir", "~/Inbox"), "chat.watch_dir")
    queue_dir = _expand_path(raw.get("queue_dir", "~/Queue"), "chat.queue_dir")
    prefix = _prefix(raw.get("prefix", "NOTE_"), "chat.prefix")
    thread_id = _plain_string(raw.get("thread_id", PLACEHOLDER_THREAD), "chat.thread_id")
    if any(char in thread_id for char in "\r\n\x00") or thread_id.startswith("-"):
        raise ConfigError("chat.thread_id must be a thread UUID or an exact session name")
    codex_bin = _expand_path(raw.get("codex_bin", DEFAULT_CODEX_BIN), "chat.codex_bin")
    max_note = _integer(raw.get("max_note_bytes", 60 * 1024), "chat.max_note_bytes")
    _check_body_limit(max_note, "chat.max_note_bytes")
    return ChatSettings(
        enabled=enabled,
        watch_dir=watch_dir,
        queue_dir=queue_dir,
        prefix=prefix,
        thread_id=thread_id,
        codex_bin=codex_bin,
        max_note_bytes=max_note,
        max_runs_per_hour=_cap(raw.get("max_runs_per_hour", 15), "chat.max_runs_per_hour"),
        max_attempts=_attempts(raw.get("max_attempts", 3), "chat.max_attempts"),
        preamble=_plain_string(raw.get("preamble", DEFAULT_PREAMBLE), "chat.preamble"),
        footer=_plain_string(raw.get("footer", DEFAULT_FOOTER), "chat.footer"),
    )


def _load_webhook(raw: dict) -> WebhookSettings:
    enabled = _bool(raw.get("enabled", True), "webhook.enabled")
    watch_dir = _expand_path(raw.get("watch_dir", "~/Outbox"), "webhook.watch_dir")
    prefix = _prefix(raw.get("prefix", "RESULT_"), "webhook.prefix")
    url = _plain_string(raw.get("url", PLACEHOLDER_URL), "webhook.url")
    _validate_url(url)
    secret_file = _expand_path(
        raw.get("secret_file", "~/.config/codex-agent-bridge/webhook.secret"),
        "webhook.secret_file",
    )
    label = _plain_string(raw.get("folder_label", ""), "webhook.folder_label").strip()
    if not label:
        label = os.path.basename(watch_dir.rstrip(os.sep)) or "Outbox"
    max_content = _integer(raw.get("max_content_bytes", 200 * 1024), "webhook.max_content_bytes")
    _check_body_limit(max_content, "webhook.max_content_bytes")
    return WebhookSettings(
        enabled=enabled,
        watch_dir=watch_dir,
        prefix=prefix,
        url=url,
        secret_file=secret_file,
        folder_label=label,
        max_content_bytes=max_content,
        max_runs_per_hour=_cap(raw.get("max_runs_per_hour", 15), "webhook.max_runs_per_hour"),
        max_attempts=_attempts(raw.get("max_attempts", 3), "webhook.max_attempts"),
    )


def _validate_url(url: str) -> None:
    if any(char in url for char in "\r\n\x00 \t"):
        raise ConfigError("webhook.url must be a single https URL")
    parsed = urlparse(url)
    if parsed.username or parsed.password:
        raise ConfigError("Put the webhook secret in secret_file, not in webhook.url")
    host = (parsed.hostname or "").lower()
    local = host in {"localhost", "127.0.0.1"}
    if parsed.scheme == "https" and host:
        return
    if parsed.scheme == "http" and local:
        return
    raise ConfigError("webhook.url must be https, or http on localhost for a local test")


def _expand_path(value, field: str) -> str:
    text = _plain_string(value, field).strip()
    expanded = os.path.expanduser(text)
    if not os.path.isabs(expanded):
        raise ConfigError(f"{field} must be an absolute path or start with ~")
    return os.path.abspath(expanded)


def _prefix(value, field: str) -> str:
    text = _plain_string(value, field).strip()
    if not text or "/" in text or text.startswith(".") or "\x00" in text:
        raise ConfigError(f"{field} must be a file-name prefix such as NOTE_")
    return text


def _plain_string(value, field: str) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{field} must be a string")
    return value


def _bool(value, field: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{field} must be true or false")
    return value


def _integer(value, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{field} must be an integer")
    return value


def _number(value, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{field} must be a number")
    return float(value)


def _cap(value, field: str) -> int:
    number = _integer(value, field)
    if number < 0 or number > 10000:
        raise ConfigError(f"{field} must be 0 (unlimited) or a positive integer")
    return number


def _attempts(value, field: str) -> int:
    number = _integer(value, field)
    if number < 1 or number > 20:
        raise ConfigError(f"{field} must be between 1 and 20")
    return number


def _check_body_limit(number: int, field: str) -> None:
    if number < 1 or number > MAX_BODY_BYTES:
        raise ConfigError(f"{field} must be between 1 and {MAX_BODY_BYTES} bytes")


def _string_list(value, field: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ConfigError(f"{field} must be a list of strings")
    cleaned = []
    for item in value:
        token = item.strip()
        if token:
            cleaned.append(token)
    return cleaned
