"""Shared watcher behavior: filter, hash, stability, lock, cap, retries, alerts."""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import subprocess
import time

from codex_agent_bridge.config import is_protected_dir

WINDOW_SECONDS = 3600.0


class DeliveryError(Exception):
    """A single delivery failed and may be retried."""

    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


class StateError(Exception):
    """Seen-state could not be read. Nothing is delivered in that case."""


def list_matching_files(watch_dir: str, prefix: str) -> list[tuple[str, str]]:
    """Return ``(name, path)`` for non-dot files in ``watch_dir`` whose names match.

    The scan is not recursive. Symlinks that resolve outside ``watch_dir`` are
    ignored so a link cannot pull in a file from somewhere else.
    """
    root = os.path.realpath(watch_dir)
    matches = []
    for name in sorted(os.listdir(watch_dir)):
        if not name or name.startswith("."):
            continue
        if prefix and not name.upper().startswith(prefix.upper()):
            continue
        path = os.path.join(watch_dir, name)
        if not os.path.isfile(path):
            continue
        real = os.path.realpath(path)
        if real != root and not real.startswith(root + os.sep):
            continue
        matches.append((name, path))
    return matches


def name_is_redacted(name: str, keywords: list[str]) -> bool:
    upper = name.upper()
    for keyword in keywords:
        token = keyword.strip().upper()
        if token and token in upper:
            return True
    return False


def file_digest(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_stable(path: str, seconds: float, sleep=time.sleep) -> bool:
    """True when the file size is unchanged after ``seconds``.

    A file that is still being written, or that disappears, is left for a
    later pass.
    """
    try:
        size = os.path.getsize(path)
    except OSError:
        return False
    sleep(seconds)
    try:
        return os.path.isfile(path) and os.path.getsize(path) == size
    except OSError:
        return False


def read_capped(path: str, limit: int) -> tuple[str, bool]:
    with open(path, "rb") as handle:
        raw = handle.read(limit + 1)
    truncated = len(raw) > limit
    text = raw[:limit].decode("utf-8", errors="replace")
    return text, truncated


def prune_runs(runs, now: float, window: float = WINDOW_SECONDS) -> list[float]:
    kept = []
    for item in runs or []:
        try:
            stamp = float(item)
        except (TypeError, ValueError):
            continue
        if now - stamp < window:
            kept.append(stamp)
    return kept


def cap_blocks(runs, cap: int) -> bool:
    """True when a positive cap is already full. Zero disables the cap."""
    if cap <= 0:
        return False
    return len(runs) >= cap


def fresh_state() -> dict:
    return {
        "files": {},
        "runs": [],
        "fails": {},
        "notifies": {},
        "initialized": False,
    }


def read_state(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        raise StateError(f"state file {path} is not valid JSON") from exc
    except OSError as exc:
        raise StateError(f"could not read state file {path}") from exc
    if not isinstance(data, dict):
        raise StateError(f"state file {path} is not a JSON object")
    state = fresh_state()
    files = data.get("files") or {}
    runs = data.get("runs") or []
    fails = data.get("fails") or {}
    notifies = data.get("notifies") or {}
    if not isinstance(files, dict) or not isinstance(runs, list):
        raise StateError(f"state file {path} has an unexpected shape")
    if not isinstance(fails, dict) or not isinstance(notifies, dict):
        raise StateError(f"state file {path} has an unexpected shape")
    initialized = data.get("initialized", False)
    if not isinstance(initialized, bool):
        raise StateError(f"state file {path} has an unexpected shape")
    try:
        parsed_fails = {str(key): int(value) for key, value in fails.items()}
        parsed_notifies = {str(key): float(value) for key, value in notifies.items()}
    except (TypeError, ValueError) as exc:
        raise StateError(f"state file {path} has an unexpected shape") from exc
    state["files"] = {str(key): str(value) for key, value in files.items()}
    state["runs"] = runs
    state["fails"] = parsed_fails
    state["notifies"] = parsed_notifies
    state["initialized"] = initialized
    return state


def save_state(path: str, state: dict) -> None:
    ensure_private_dir(os.path.dirname(path))
    temporary = path + ".tmp"
    payload = json.dumps(state, indent=1) + "\n"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        handle = os.fdopen(descriptor, "w", encoding="utf-8")
        try:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        finally:
            handle.close()
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def ensure_private_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)
    os.chmod(path, 0o700)


def acquire_lock(path: str):
    """Return an open file holding an exclusive non-blocking lock, or None."""
    ensure_private_dir(os.path.dirname(path))
    handle = open(path, "a", encoding="utf-8")
    try:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return handle


def append_private(path: str, text: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(descriptor, text.encode("utf-8"))
    finally:
        os.close(descriptor)
    os.chmod(path, 0o600)


def make_logger(path: str):
    def log(message: str) -> None:
        stamp = datetime.datetime.now().isoformat(timespec="seconds")
        append_private(path, f"{stamp} {message}\n")

    return log


def notification_command(text: str) -> list[str]:
    """Build an osascript argv. The message is an argument, not part of the script."""
    body = " ".join(text.replace("\r", " ").replace("\n", " ").split())
    if len(body) > 180:
        body = body[:177] + "..."
    return [
        "osascript",
        "-e",
        "on run argv",
        "-e",
        'display notification (item 1 of argv) with title "Folder watcher" sound name "Basso"',
        "-e",
        "end run",
        body,
    ]


def send_notification(text: str, log) -> None:
    try:
        completed = subprocess.run(
            notification_command(text),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        log("notification could not be displayed")
        return
    if completed.returncode != 0:
        log("notification could not be displayed")


def _record_delivery_failure(
    state,
    state_path,
    fail_key,
    name,
    max_attempts,
    exc: DeliveryError,
    mode,
    write,
    notify,
    failure_text,
    gave_up_text,
    result,
) -> None:
    attempts = int(state["fails"].get(fail_key, 0)) + 1
    state["fails"][fail_key] = attempts
    save_state(state_path, state)
    write(f"{mode}: failed {name} attempt {attempts}/{max_attempts}: {exc.reason}")
    notify(name, "delivery_fail", failure_text(name, attempts, max_attempts, exc))
    result["failed"].append(name)
    if attempts >= max_attempts:
        notify(name, "gave_up", gave_up_text(name, attempts, max_attempts))
        result["gave_up"].append(name)


def _empty_result() -> dict:
    return {
        "action": "processed",
        "seeded": 0,
        "delivered": [],
        "skipped_redacted": [],
        "held": [],
        "failed": [],
        "gave_up": [],
        "unstable": [],
    }


def process_watch(
    *,
    mode: str,
    watch_dir: str,
    prefix: str,
    state_path: str,
    lock_path: str,
    redact_keywords: list[str],
    stability_seconds: float,
    max_runs_per_hour: int,
    max_attempts: int,
    notify_cooldown_seconds: float,
    handler,
    failure_text,
    gave_up_text,
    cap_text,
    skip_redacted: bool = False,
    seed: bool = False,
    sleep=time.sleep,
    now=None,
    emit_notification=None,
    log=None,
    protected_home: str | None = None,
) -> dict:
    """Scan ``watch_dir`` once.

    The first run (and an explicit seed) records current files and does not
    deliver them. The lock is taken first so two overlapping runs cannot both
    treat the folder as new.
    """
    clock = now or time.time
    write = log or (lambda _message: None)
    if emit_notification is None:
        emit = lambda text: send_notification(text, write)
    else:
        emit = emit_notification
    result = _empty_result()
    ensure_private_dir(os.path.dirname(state_path))
    lock = acquire_lock(lock_path)
    if lock is None:
        write(f"{mode}: another run is in progress")
        result["action"] = "busy"
        return result
    try:
        state = read_state(state_path) if os.path.exists(state_path) else fresh_state()

        def notify(name: str, reason: str, text: str) -> None:
            record = state.setdefault("notifies", {})
            key = f"{name}|{reason}"
            current = float(clock())
            if key in record and current - float(record[key]) < notify_cooldown_seconds:
                return
            record[key] = current
            for old_key, old_value in list(record.items()):
                try:
                    seen_at = float(old_value)
                except (TypeError, ValueError):
                    del record[old_key]
                    continue
                if current - seen_at >= notify_cooldown_seconds and old_key != key:
                    del record[old_key]
            record[key] = current
            save_state(state_path, state)
            try:
                emit(text)
            except Exception:
                write(f"{mode}: notification could not be displayed for {name}")

        home = protected_home or os.path.expanduser("~")
        if is_protected_dir(watch_dir, home):
            write(f"{mode}: watch folder is in a macOS privacy directory")
            notify(
                watch_dir,
                "protected_dir",
                "The watch folder is inside Documents, Desktop, or Downloads. "
                "Move it somewhere launchd can read.",
            )
            result["action"] = "blocked"
            return result
        try:
            files = list_matching_files(watch_dir, prefix)
        except OSError as exc:
            write(f"{mode}: cannot read the watch folder ({type(exc).__name__})")
            notify(
                watch_dir,
                "watch_unreadable",
                "The watch folder is missing or unreadable.",
            )
            result["action"] = "blocked"
            return result

        if seed or not state.get("initialized"):
            seeded = 0
            for name, path in files:
                try:
                    state["files"][name] = file_digest(path)
                except OSError as exc:
                    write(f"{mode}: could not hash {name} ({type(exc).__name__})")
                    continue
                fail_prefix = name + "\n"
                for key in list(state["fails"]):
                    if key.startswith(fail_prefix):
                        del state["fails"][key]
                seeded += 1
            state["initialized"] = True
            save_state(state_path, state)
            write(f"{mode}: seeded {seeded} existing files")
            result["action"] = "seeded"
            result["seeded"] = seeded
            return result

        for name, path in files:
            try:
                if not is_stable(path, stability_seconds, sleep=sleep):
                    result["unstable"].append(name)
                    continue
                digest = file_digest(path)
            except OSError as exc:
                write(f"{mode}: could not read {name} ({type(exc).__name__})")
                notify(name, "read_error", f"Couldn't read {name}. Will try later.")
                continue
            if state["files"].get(name) == digest:
                continue
            if skip_redacted and name_is_redacted(name, redact_keywords):
                write(
                    f"{mode}: skipped {name} (name matched a redact keyword; contents not sent)"
                )
                state["files"][name] = digest
                save_state(state_path, state)
                result["skipped_redacted"].append(name)
                continue
            fail_key = name + "\n" + digest
            if int(state["fails"].get(fail_key, 0)) >= max_attempts:
                continue
            current = float(clock())
            state["runs"] = prune_runs(state["runs"], current)
            if cap_blocks(state["runs"], max_runs_per_hour):
                write(
                    f"{mode}: rate cap ({max_runs_per_hour}/hour) reached; leaving {name} for later"
                )
                notify(name, "rate_cap", cap_text(name, max_runs_per_hour))
                result["held"].append(name)
                save_state(state_path, state)
                break
            state["runs"].append(current)
            save_state(state_path, state)
            try:
                handler(name, path, name_is_redacted(name, redact_keywords))
            except DeliveryError as exc:
                _record_delivery_failure(
                    state,
                    state_path,
                    fail_key,
                    name,
                    max_attempts,
                    exc,
                    mode,
                    write,
                    notify,
                    failure_text,
                    gave_up_text,
                    result,
                )
                continue
            except Exception:
                _record_delivery_failure(
                    state,
                    state_path,
                    fail_key,
                    name,
                    max_attempts,
                    DeliveryError("delivery_error", "delivery failed"),
                    mode,
                    write,
                    notify,
                    failure_text,
                    gave_up_text,
                    result,
                )
                continue
            state["files"][name] = digest
            save_state(state_path, state)
            result["delivered"].append(name)
            write(f"{mode}: delivered {name}")
        return result
    finally:
        lock.close()
