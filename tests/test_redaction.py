"""Redact keywords withhold file contents."""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from codex_agent_bridge.chat import run as run_chat
from codex_agent_bridge.engine import name_is_redacted
from codex_agent_bridge.signing import verify_signature
from codex_agent_bridge.webhook import build_payload, run as run_webhook
from tests.helpers import load_settings, silence


class RedactionTest(unittest.TestCase):
    def test_keyword_match_is_case_insensitive(self):
        self.assertTrue(name_is_redacted("my CODES file.md", ["CODES"]))
        self.assertTrue(name_is_redacted("notes-codes.md", ["codes"]))
        self.assertFalse(name_is_redacted("NOTE_hello.md", ["CODES"]))
        self.assertTrue(name_is_redacted("NOTE_SECRET.md", ["secret", "CODES"]))

    def test_redacted_webhook_payload_has_no_content(self):
        payload = build_payload(
            folder_label="Outbox",
            name="RESULT_CODES.md",
            path="RESULT_CODES.md",
            modified="2026-01-01T00:00:00+00:00",
            content="should not travel",
            truncated=True,
            redacted=True,
        )
        self.assertTrue(payload["redacted"])
        self.assertNotIn("content", payload)
        self.assertNotIn("truncated", payload)

    def test_chat_skips_a_redacted_name_without_calling_codex(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings(tmp)
            calls = []
            run_chat(settings, seed=True, **silence())
            path = os.path.join(settings.chat.watch_dir, "NOTE_CODES.md")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("do not send this body")
            result = run_chat(settings, runner=lambda argv: calls.append(argv), **silence())
            self.assertEqual(calls, [])
            self.assertEqual(result["skipped_redacted"], ["NOTE_CODES.md"])
            self.assertEqual(result["delivered"], [])

    def test_webhook_sends_metadata_only_for_a_redacted_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings(tmp)
            captured = {}

            def poster(url, body, headers, timeout):
                captured["url"] = url
                captured["body"] = body
                captured["headers"] = headers
                return 200

            run_webhook(settings, seed=True, **silence())
            path = os.path.join(settings.webhook.watch_dir, "RESULT_CODES.md")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("do not send this body")
            result = run_webhook(settings, poster=poster, **silence())
            self.assertEqual(result["delivered"], ["RESULT_CODES.md"])
            payload = json.loads(captured["body"])
            self.assertTrue(payload["redacted"])
            self.assertNotIn("content", payload)
            self.assertNotIn(b"do not send this body", captured["body"])
            self.assertNotIn(b"example-secret", captured["body"])
            self.assertTrue(
                verify_signature(
                    b"example-secret",
                    captured["body"],
                    captured["headers"]["X-Hub-Signature-256"],
                )
            )


if __name__ == "__main__":
    unittest.main()
