"""HMAC-SHA256 signing of the exact request body."""

from __future__ import annotations

import unittest

from codex_agent_bridge.signing import sign_body, verify_signature

# Precomputed out of band for secret b"example-secret" and the body below.
_BODY = b'{"event":"new_file","filename":"NOTE_hello.md"}'
_KNOWN = "sha256=11222ad4c5aa2caf9b0a92a1f77ce721976ed377a003ada71e7fb6c1054f1c33"


class HmacTest(unittest.TestCase):
    def test_known_vector(self):
        signature = sign_body(b"example-secret", _BODY)
        self.assertEqual(signature, _KNOWN)
        self.assertTrue(verify_signature(b"example-secret", _BODY, _KNOWN))

    def test_signature_changes_when_the_body_changes(self):
        first = sign_body(b"example-secret", b"{}")
        second = sign_body(b"example-secret", b'{"a":1}')
        self.assertNotEqual(first, second)
        self.assertTrue(first.startswith("sha256="))
        self.assertEqual(len(first), len("sha256=") + 64)

    def test_verifier_rejects_a_mismatched_header(self):
        signature = sign_body(b"example-secret", _BODY)
        flipped = signature[:-1] + ("0" if signature[-1] != "0" else "1")
        self.assertFalse(verify_signature(b"example-secret", _BODY, flipped))
        self.assertFalse(verify_signature(b"example-secret", _BODY, "sha256=nope"))
        self.assertFalse(verify_signature(b"", _BODY, signature))

    def test_empty_secret_is_rejected(self):
        with self.assertRaises(ValueError):
            sign_body(b"", _BODY)


if __name__ == "__main__":
    unittest.main()
