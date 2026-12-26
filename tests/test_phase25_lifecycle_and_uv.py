"""Regression tests for Phase 25: guard phase forwarding, accelerator telemetry, and uv bootstrap."""
from __future__ import annotations

import io
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from studio98.pipeline import wrap_cancel_guard
from studio98 import uv_bootstrap
from studio98.voxtral import StudioVoxtral


class _FakePhaseGuard:
    def __init__(self):
        self.phases = []
        self.calls = 0

    def __call__(self, force=False):
        self.calls += 1

    def enter_phase(self, phase):
        self.phases.append(phase)

    def summary(self):
        return {
            "phase": self.phases[-1] if self.phases else "loading",
            "postLoadFreePct": 42,
            "postLoadSwapMib": 1200.0,
        }


class TestPhase25LifecycleAndUv(unittest.TestCase):
    def test_wrap_cancel_guard_forwards_enter_phase_and_summary(self):
        fake_store = mock.Mock()
        raw_guard = _FakePhaseGuard()
        wrapped = wrap_cancel_guard(fake_store, "a" * 64, raw_guard)
        self.assertTrue(hasattr(wrapped, "enter_phase"))
        self.assertTrue(hasattr(wrapped, "summary"))
        wrapped.enter_phase("loading")
        wrapped()
        wrapped.enter_phase("stabilizing")
        wrapped.enter_phase("inference")
        self.assertEqual(raw_guard.phases, ["loading", "stabilizing", "inference"])
        self.assertEqual(raw_guard.calls, 1)
        fake_store.check_cancel.assert_called_once_with("a" * 64)
        self.assertEqual(wrapped.summary()["phase"], "inference")
        self.assertEqual(wrapped.summary()["postLoadFreePct"], 42)
        self.assertEqual(wrapped.summary()["postLoadSwapMib"], 1200.0)

    def test_studio_voxtral_stats_exposes_accelerator_evidence(self):
        eng = StudioVoxtral.__new__(StudioVoxtral)
        eng.mx = mock.MagicMock()
        eng.mx.default_device.return_value = eng.mx.gpu
        eng.mx.device_info.return_value = {}
        eng.mx.get_peak_memory.return_value = 0
        eng.mx.get_active_memory.return_value = 0
        eng.mx.get_cache_memory.return_value = 0
        eng.load_s = 1.0
        eng.load_peak_mlx_bytes = 0
        eng.decode_s = 2.0
        eng.clear_calls = 0
        eng.clear_s = 0.0
        eng.cache_limit_bytes = 0
        eng.pressure = []

        with mock.patch("studio98.engine.gpu_report", return_value={"device": "gpu", "mlx_peak_bytes": 0}):
            eng._accel = None
            st_off = eng.stats()
            self.assertFalse(st_off["accelerator"]["acceleratorEnabled"])
            self.assertEqual(st_off["accelerator"]["acceleratorStatus"], "disabled")

            eng._accel = mock.Mock(stats={
                "acceleratorEnabled": True,
                "acceleratorStatus": "active",
                "optimizationsApplied": ["acoustic_euler_mx_compile"],
                "eulerCompiled": True,
                "fallbackUsed": False,
                "prefixCacheHits": 5,
                "prefixCacheMisses": 1,
            })
            st_on = eng.stats()
            self.assertTrue(st_on["accelerator"]["acceleratorEnabled"])
            self.assertEqual(st_on["accelerator"]["acceleratorStatus"], "active")
            self.assertTrue(st_on["accelerator"]["eulerCompiled"])
            self.assertEqual(st_on["accelerator"]["prefixCacheHits"], 5)

    def test_uv_bootstrap_prefers_bundled_and_auto_provisions_without_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            fake_uv_bin = Path(tmp) / "uv"
            fake_uv_bin.write_text("#!/bin/sh\necho 'uv 0.13.16'\n", encoding="utf-8")
            fake_uv_bin.chmod(0o755)

            with (
                mock.patch.object(uv_bootstrap, "bundled_uv_candidates", return_value=[fake_uv_bin]),
                mock.patch("platform.machine", return_value="arm64"),
            ):
                resolved = uv_bootstrap.ensure_uv(home=home)
            self.assertEqual(resolved, fake_uv_bin)

    def test_uv_bootstrap_extracts_verified_archive_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"

            def fake_downloader(url, dest, *, expected_sha256, home, on_progress=None):
                dest.parent.mkdir(parents=True, exist_ok=True)
                with tarfile.open(dest, "w:gz") as tf:
                    content = b"#!/bin/sh\necho 'uv 0.13.16'\n"
                    info = tarfile.TarInfo("uv-aarch64-apple-darwin/uv")
                    info.size = len(content)
                    info.mode = 0o755
                    tf.addfile(info, io.BytesIO(content))

            with (
                mock.patch.object(uv_bootstrap, "bundled_uv_candidates", return_value=[]),
                mock.patch("platform.machine", return_value="arm64"),
                mock.patch.dict("os.environ", {"PATH": ""}),
            ):
                resolved = uv_bootstrap.ensure_uv(home=home, downloader=fake_downloader)
            self.assertEqual(resolved, uv_bootstrap.managed_uv_path(home))
            self.assertTrue(resolved.is_file())

    def test_installer_provision_falls_back_to_uv_when_module_pip_missing(self):
        from installer import provision

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            fake_uv = Path(tmp) / "uv"
            fake_uv.write_text("#!/bin/sh\necho 'uv 0.13.16'\n", encoding="utf-8")
            fake_uv.chmod(0o755)
            calls = []

            def fake_run(cmd, **kwargs):
                calls.append(list(cmd))
                if "-m" in cmd and "venv" in cmd:
                    py_path = Path(cmd[-1]) / "bin" / "python"
                    py_path.parent.mkdir(parents=True, exist_ok=True)
                    py_path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                    py_path.chmod(0o755)
                return mock.Mock(returncode=0, stdout="", stderr="")

            with (
                mock.patch.dict("os.environ", {"STUDIO98_HOME": str(home), "PATH": ""}),
                mock.patch.object(provision, "_has_module_pip", return_value=False),
                mock.patch("studio98.uv_bootstrap.ensure_uv", return_value=fake_uv) as m_uv,
                mock.patch("installer.provision.subprocess.run", side_effect=fake_run),
            ):
                changed = provision.profile("peer")
            self.assertTrue(changed)
            m_uv.assert_called_once()
            self.assertTrue(any(cmd[0] == str(fake_uv) and cmd[1:3] == ["pip", "install"] for cmd in calls))

    def test_ca_file_falls_back_to_macos_etc_ssl_cert_pem_before_native_runtime_exists(self):
        from installer import provision

        with tempfile.TemporaryDirectory() as tmp:
            empty_home = Path(tmp) / "unprovisioned_home"
            ca_uv = uv_bootstrap._ca_file(empty_home)
            with mock.patch.dict("os.environ", {"STUDIO98_HOME": str(empty_home)}):
                ca_prov = provision._ca_file()
            if Path("/etc/ssl/cert.pem").is_file():
                self.assertEqual(ca_uv, "/etc/ssl/cert.pem")
                self.assertEqual(ca_prov, "/etc/ssl/cert.pem")


if __name__ == "__main__":
    unittest.main()
