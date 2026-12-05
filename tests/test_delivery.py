"""Codex queue and webhook delivery with the real commands mocked."""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from codex_agent_bridge.chat import build_queue_command, run as run_chat
from codex_agent_bridge.config import mode_paths
from codex_agent_bridge.engine import notification_command
from codex_agent_bridge.signing import verify_signature
from codex_agent_bridge.webhook import run as run_webhook
from tests.helpers import load_settings, silence


def _queued(message_id="msg-1"):
    class Completed:
        returncode = 0
        stdout = f"Queued message {message_id}\n"
        stderr = ""

    return Completed()


class DeliveryTest(unittest.TestCase):
    def test_queue_command_never_passes_resume(self):
        argv = build_queue_command(
            "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
            "thread-example",
            "please keep this text --resume out of the flags",
        )
        self.assertEqual(
            argv[:5],
            [
                "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
                "queue",
                "--thread",
                "thread-example",
                "--message",
            ],
        )
        self.assertNotIn("--resume", argv[:5])
        self.assertNotIn("resume", argv[:5])

    def test_chat_push_stores_a_backup_and_accepts_only_queued_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings(tmp)
            run_chat(settings, seed=True, **silence())
            note = os.path.join(settings.chat.watch_dir, "NOTE_hello.md")
            with open(note, "w", encoding="utf-8") as handle:
                handle.write("Hello from the inbox\n")
            calls = []

            def runner(argv):
                calls.append(argv)
                return _queued("msg-42")

            result = run_chat(settings, runner=runner, **silence())
            self.assertEqual(result["delivered"], ["NOTE_hello.md"])
            self.assertEqual(len(calls), 1)
            self.assertIsInstance(calls[0], list)
            self.assertNotIn("--resume", calls[0][:5])
            self.assertIn("Hello from the inbox", calls[0][-1])
            self.assertIn("New note: NOTE_hello.md", calls[0][-1])
            backup = os.path.join(settings.chat.queue_dir, "QUEUE_NOTE_hello.md")
            self.assertTrue(os.path.isfile(backup))
            self.assertEqual(os.stat(backup).st_mode & 0o777, 0o600)
            self.assertNotIn(settings.chat.watch_dir, os.path.dirname(backup))
            index = os.path.join(settings.chat.queue_dir, "QUEUE_INDEX.md")
            with open(index, encoding="utf-8") as handle:
                self.assertIn("msg-42", handle.read())

            calls.clear()

            def reject(argv):
                calls.append(argv)

                class Completed:
                    returncode = 0
                    stdout = "stored somewhere else\n"
                    stderr = ""

                return Completed()

            with open(note, "w", encoding="utf-8") as handle:
                handle.write("changed\n")
            failed = run_chat(settings, runner=reject, **silence())
            self.assertEqual(failed["failed"], ["NOTE_hello.md"])
            self.assertEqual(failed["delivered"], [])

    def test_notification_text_is_an_argument_not_part_of_the_script(self):
        argv = notification_command('hello "quoted"\nline')
        scripts = [argv[index + 1] for index, item in enumerate(argv) if item == "-e"]
        self.assertTrue(all("hello" not in script for script in scripts))
        self.assertEqual(argv[-1], 'hello "quoted" line')
        self.assertIn("Folder watcher", " ".join(scripts))

    def test_webhook_posts_the_signed_body_and_stops_after_three_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings(tmp, webhook={"max_attempts": 3}, notify_cooldown_seconds=600)
            notes = []
            calls = {"n": 0}

            def poster(_url, body, headers, _timeout):
                calls["n"] += 1
                if calls["n"] == 1:
                    self.assertTrue(
                        verify_signature(
                            b"example-secret",
                            body,
                            headers["X-Hub-Signature-256"],
                        )
                    )
                    payload = json.loads(body)
                    self.assertEqual(payload["event"], "new_file")
                    self.assertEqual(payload["content"], "result text")
                    self.assertFalse(payload["truncated"])
                    self.assertNotIn("example-secret", body.decode("utf-8"))
                return 500

            run_webhook(settings, seed=True, **silence())
            with open(os.path.join(settings.webhook.watch_dir, "RESULT_one.md"), "w", encoding="utf-8") as handle:
                handle.write("result text")
            kwargs = {
                "poster": poster,
                "now": lambda: 1_700_000_000.0,
                "emit_notification": notes.append,
                "log": lambda _message: None,
            }
            first = run_webhook(settings, **kwargs)
            second = run_webhook(settings, **kwargs)
            third = run_webhook(settings, **kwargs)
            self.assertEqual(first["failed"], ["RESULT_one.md"])
            self.assertEqual(second["failed"], ["RESULT_one.md"])
            self.assertEqual(third["gave_up"], ["RESULT_one.md"])
            self.assertEqual(calls["n"], 3)
            self.assertEqual(len(notes), 2)
            fourth = run_webhook(settings, **kwargs)
            self.assertEqual(fourth["failed"], [])
            self.assertEqual(calls["n"], 3)

    def test_group_readable_secret_is_not_sent(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings(tmp)
            os.chmod(settings.webhook.secret_file, 0o640)
            run_webhook(settings, seed=True, **silence())
            with open(os.path.join(settings.webhook.watch_dir, "RESULT_one.md"), "w", encoding="utf-8") as handle:
                handle.write("hello")
            calls = []
            result = run_webhook(
                settings,
                poster=lambda *_args: calls.append(_args),
                **silence(),
            )
            self.assertEqual(calls, [])
            self.assertEqual(result["failed"], ["RESULT_one.md"])

    def test_single_instance_lock_skips_the_overlapping_run(self):
        import fcntl

        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings(tmp)
            _state, lock_path, _log = mode_paths(settings, "chat")
            os.makedirs(os.path.dirname(lock_path), exist_ok=True)
            held = open(lock_path, "a", encoding="utf-8")
            try:
                fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                result = run_chat(settings, runner=lambda _argv: _queued(), **silence())
            finally:
                held.close()
            self.assertEqual(result["action"], "busy")
            self.assertEqual(result["delivered"], [])

    def test_truncation_marker_is_visible_in_the_chat_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings(tmp, chat={"max_note_bytes": 8})
            run_chat(settings, seed=True, **silence())
            with open(os.path.join(settings.chat.watch_dir, "NOTE_long.md"), "w", encoding="utf-8") as handle:
                handle.write("hello world")
            captured = {}

            def runner(argv):
                captured["message"] = argv[-1]
                return _queued()

            run_chat(settings, runner=runner, **silence())
            self.assertIn("[note truncated]", captured["message"])
            self.assertNotIn("world", captured["message"])


if __name__ == "__main__":
    unittest.main()
