"""Prefix filter: names, dotfiles, directories, and links that leave the folder."""

from __future__ import annotations

import os
import tempfile
import unittest

from codex_agent_bridge.engine import list_matching_files


class PrefixFilterTest(unittest.TestCase):
    def test_prefix_is_case_insensitive_and_skips_other_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "NOTE_dir"))
            for name in ("NOTE_yes.md", "note_also.md", "OTHER.md", ".NOTE_hidden.md"):
                with open(os.path.join(tmp, name), "w", encoding="utf-8") as handle:
                    handle.write("x")
            found = [name for name, _path in list_matching_files(tmp, "NOTE_")]
            self.assertEqual(found, ["NOTE_yes.md", "note_also.md"])

    def test_symlink_outside_the_watch_folder_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            watch = os.path.join(tmp, "Inbox")
            outside = os.path.join(tmp, "outside.md")
            os.makedirs(watch)
            with open(outside, "w", encoding="utf-8") as handle:
                handle.write("secret-looking")
            os.symlink(outside, os.path.join(watch, "NOTE_link.md"))
            self.assertEqual(list_matching_files(watch, "NOTE_"), [])

    def test_prefix_must_match_the_start_of_the_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "NOTE.md"), "w", encoding="utf-8") as handle:
                handle.write("x")
            self.assertEqual(list_matching_files(tmp, "NOTE_"), [])


if __name__ == "__main__":
    unittest.main()
