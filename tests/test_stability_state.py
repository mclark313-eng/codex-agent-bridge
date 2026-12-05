"""Stability check, seen-state, and the first-run seed."""

from __future__ import annotations

import os
import tempfile
import unittest

from codex_agent_bridge.chat import run as run_chat
from codex_agent_bridge.engine import file_digest, is_stable, read_state
from codex_agent_bridge.config import mode_paths
from tests.helpers import load_settings, silence


def _queued(message_id="msg-1"):
    class Completed:
        returncode = 0
        stdout = f"Queued message {message_id}\n"
        stderr = ""

    return Completed()


class StabilityAndStateTest(unittest.TestCase):
    def test_stable_file_waits_and_compares_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "NOTE_a.md")
            with open(path, "wb") as handle:
                handle.write(b"abc")
            calls = []

            def sleep(seconds):
                calls.append(seconds)

            self.assertTrue(is_stable(path, 2, sleep=sleep))
            self.assertEqual(calls, [2])

    def test_growing_file_is_not_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "NOTE_a.md")
            with open(path, "wb") as handle:
                handle.write(b"abc")

            def sleep(_seconds):
                with open(path, "ab") as handle:
                    handle.write(b"def")

            self.assertFalse(is_stable(path, 2, sleep=sleep))

    def test_missing_file_is_not_stable(self):
        self.assertFalse(is_stable(os.path.join("missing-dir", "NOTE_a.md"), 0, sleep=lambda _s: None))

    def test_first_run_seeds_and_a_later_change_is_delivered_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings(tmp)
            note = os.path.join(settings.chat.watch_dir, "NOTE_hello.md")
            with open(note, "w", encoding="utf-8") as handle:
                handle.write("already here")
            calls = []

            def runner(argv):
                calls.append(argv)
                return _queued()

            first = run_chat(settings, runner=runner, **silence())
            self.assertEqual(first["action"], "seeded")
            self.assertEqual(first["seeded"], 1)
            self.assertEqual(calls, [])
            state_path, _lock, _log = mode_paths(settings, "chat")
            self.assertEqual(read_state(state_path)["files"]["NOTE_hello.md"], file_digest(note))
            self.assertEqual(os.stat(state_path).st_mode & 0o777, 0o600)

            second = run_chat(settings, runner=runner, **silence())
            self.assertEqual(second["delivered"], [])
            self.assertEqual(calls, [])

            with open(note, "w", encoding="utf-8") as handle:
                handle.write("updated body")
            third = run_chat(settings, runner=runner, **silence())
            self.assertEqual(third["delivered"], ["NOTE_hello.md"])
            self.assertEqual(len(calls), 1)
            fourth = run_chat(settings, runner=runner, **silence())
            self.assertEqual(fourth["delivered"], [])
            self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
