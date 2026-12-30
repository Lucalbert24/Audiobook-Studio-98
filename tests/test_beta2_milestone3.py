"""Focused regression tests for Beta 2 Milestone 3 (F07, F08, F15)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from studio98.provisioning import inspect_local_environment
from studio98.uv_bootstrap import UV_VERSION, _verify_uv_binary


class Beta2Milestone3Tests(unittest.TestCase):
    def test_f07_corrupt_models_manifest_is_never_reported_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            home.mkdir(parents=True, exist_ok=True)
            bad_manifest = root / "models-corrupt.json"
            bad_manifest.write_text("{not valid json", encoding="utf-8")
            report = inspect_local_environment(home=home, models_manifest_override=bad_manifest)
            self.assertFalse(report["summary"]["modelsReady"])
            self.assertFalse(report["summary"]["allComponentsReady"])

    def test_f08_verify_uv_binary_requires_exact_pinned_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_uv = Path(tmp) / "uv"
            fake_uv.write_text("#!/bin/sh\n", encoding="utf-8")
            fake_uv.chmod(0o755)
            stale = mock.Mock(returncode=0, stdout="uv 0.0.1 (deadbeef)\n")
            with mock.patch("studio98.uv_bootstrap.subprocess.run", return_value=stale):
                self.assertFalse(_verify_uv_binary(fake_uv))
            exact = mock.Mock(returncode=0, stdout=f"uv {UV_VERSION} (abc123)\n")
            with mock.patch("studio98.uv_bootstrap.subprocess.run", return_value=exact):
                self.assertTrue(_verify_uv_binary(fake_uv))


if __name__ == "__main__":
    unittest.main()
