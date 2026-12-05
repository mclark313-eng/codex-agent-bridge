"""Rolling-hour delivery cap."""

from __future__ import annotations

import os
import tempfile
import unittest

from codex_agent_bridge.chat import run as run_chat
from codex_agent_bridge.config import mode_paths
from codex_agent_bridge.engine import cap_blocks, prune_runs, read_state, save_state
from tests.helpers import load_settings, silence


def _queued():
    class Completed:
        returncode = 0
        stdout = "Queued message msg-1\n"
        stderr = ""

    return Completed()


class CapTest(unittest.TestCase):
    def test_prune_drops_timestamps_outside_the_hour(self):
        now = 10_000.0
        kept = prune_runs([now - 3600, now - 3599, now - 10, "bad"], now)
        self.assertEqual(kept, [now - 3599, now - 10])

    def test_zero_cap_means_unlimited(self):
        self.assertFalse(cap_blocks([1, 2, 3], 0))
        self.assertTrue(cap_blocks([1, 2], 2))
        self.assertFalse(cap_blocks([1], 2))

    def test_third_file_is_held_when_the_cap_is_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings(tmp, chat={"max_runs_per_hour": 2})
            run_chat(settings, seed=True, **silence())
            for name in ("NOTE_a.md", "NOTE_b.md", "NOTE_c.md"):
                with open(os.path.join(settings.chat.watch_dir, name), "w", encoding="utf-8") as handle:
                    handle.write(name)
            calls = []

            def runner(argv):
                calls.append(argv)
                return _queued()

            result = run_chat(
                settings,
                runner=runner,
                now=lambda: 1_700_000_000.0,
                **silence(),
            )
            self.assertEqual(result["delivered"], ["NOTE_a.md", "NOTE_b.md"])
            self.assertEqual(result["held"], ["NOTE_c.md"])
            self.assertEqual(len(calls), 2)
            state_path, _lock, _log = mode_paths(settings, "chat")
            state = read_state(state_path)
            self.assertNotIn("NOTE_c.md", state["files"])
            self.assertEqual(len(state["runs"]), 2)

    def test_old_runs_fall_out_of_the_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings(tmp, chat={"max_runs_per_hour": 1})
            run_chat(settings, seed=True, **silence())
            state_path, _lock, _log = mode_paths(settings, "chat")
            state = read_state(state_path)
            state["runs"] = [1_000.0]
            save_state(state_path, state)
            with open(os.path.join(settings.chat.watch_dir, "NOTE_new.md"), "w", encoding="utf-8") as handle:
                handle.write("new")
            result = run_chat(
                settings,
                runner=lambda _argv: _queued(),
                now=lambda: 5_000.0,
                **silence(),
            )
            self.assertEqual(result["delivered"], ["NOTE_new.md"])
            self.assertEqual(result["held"], [])


if __name__ == "__main__":
    unittest.main()
