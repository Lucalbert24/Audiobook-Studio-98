"""Focused regression tests for F10 diagnostic privacy redaction."""

from __future__ import annotations

import unittest
from pathlib import Path

from studio98.api import service_error
from studio98.text import redact_diagnostic


class _CodedError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class F10DiagnosticPrivacyTests(unittest.TestCase):
    def test_redact_diagnostic_strips_launch_fragment_and_tokens(self):
        raw = "Failed to open http://127.0.0.1:54321/launch#super-secret-fragment token=abc123def bearer:xyz987"
        safe = redact_diagnostic(raw)
        self.assertNotIn("super-secret-fragment", safe)
        self.assertNotIn("abc123def", safe)
        self.assertNotIn("xyz987", safe)
        self.assertIn("#[redacted]", safe)
        self.assertIn("token=[redacted]", safe)
        self.assertIn("bearer=[redacted]", safe)

    def test_redact_diagnostic_replaces_user_home_paths_and_bounds_length(self):
        raw = "Error at /Users/alice/Library/Application Support/Studio98 Public/hosts.json " + ("x" * 500)
        safe = redact_diagnostic(raw, max_len=120)
        self.assertNotIn("/Users/alice", safe)
        self.assertIn("~/Library/Application Support/Studio98 Public/hosts.json", safe)
        self.assertLessEqual(len(safe), 120)
        self.assertTrue(safe.endswith("…"))

    def test_service_error_redacts_coded_and_value_errors(self):
        err = _CodedError("invalid_request", "Bad path /Users/bob/book.epub with secret=topsecret")
        api_err = service_error(err)
        self.assertEqual(api_err.code, "invalid_request")
        self.assertNotIn("/Users/bob", str(api_err))
        self.assertNotIn("topsecret", str(api_err))

        val_err = service_error(ValueError("Token=my-token at http://127.0.0.1:9999/launch#frag123"))
        self.assertEqual(val_err.code, "invalid_argument")
        self.assertNotIn("my-token", str(val_err))
        self.assertNotIn("frag123", str(val_err))

    def test_swift_diagnostic_report_omits_launch_url_and_private_paths(self):
        swift_src = Path("macos/AudiobookStudio98/Sources/BrokerSupervisor.swift").read_text(encoding="utf-8")
        self.assertIn("let launchURLReady: Bool", swift_src)
        self.assertIn("let studioHomeConfigured: Bool", swift_src)
        self.assertIn("let controllerPythonSource: String", swift_src)
        self.assertNotIn("let launchURL: String?", swift_src)
        self.assertNotIn("let studioHome: String", swift_src)
        self.assertNotIn("let controllerPythonPath: String", swift_src)
        self.assertNotIn("launchURL: launchURL?.absoluteString", swift_src)


if __name__ == "__main__":
    unittest.main()
