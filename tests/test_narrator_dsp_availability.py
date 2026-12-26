"""Tests for host-scoped narrator capability detection and optional Voice DSP installation."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from studio98 import cli, narrators, postprocess
from studio98.store import StudioError


class TestNarratorDspAvailability(unittest.TestCase):
    def test_list_narrators_shows_all_and_reports_missing_packages(self):
        fake_status = {"numpy": True, "scipy": True, "pyloudnorm": False, "parselmouth": False}
        with mock.patch.object(narrators, "_probe_python_dsp", return_value=fake_status):
            items = narrators.list_narrators("it")
        by_id = {item["id"]: item for item in items}
        self.assertEqual(set(by_id), {"original", "gravitas", "classic"})
        self.assertTrue(by_id["original"]["available"])
        self.assertEqual(by_id["original"]["missingPackages"], [])
        self.assertFalse(by_id["gravitas"]["available"])
        self.assertEqual(
            by_id["gravitas"]["missingPackages"],
            ["pyloudnorm==0.2.0", "praat-parselmouth==0.4.7"],
        )
        self.assertFalse(by_id["classic"]["available"])
        self.assertEqual(
            by_id["classic"]["missingPackages"],
            ["pyloudnorm==0.2.0", "praat-parselmouth==0.4.7"],
        )

    def test_list_narrators_marks_gravitas_and_classic_available_when_installed(self):
        fake_status = {"numpy": True, "scipy": True, "pyloudnorm": True, "parselmouth": True}
        with mock.patch.object(narrators, "_probe_python_dsp", return_value=fake_status):
            items = narrators.list_narrators("it")
        for item in items:
            self.assertTrue(item["available"])
            self.assertEqual(item["missingPackages"], [])

    def test_install_voice_dsp_requires_explicit_consent(self):
        with self.assertRaises(ValueError):
            narrators.install_voice_dsp(accept_licenses=False)
        with self.assertRaises(StudioError) as ctx:
            cli.dispatch(mock.Mock(), {"op": "install-voice-dsp", "acceptLicenses": False})
        self.assertEqual(ctx.exception.code, "bad_request")

    def test_install_voice_dsp_blocked_during_active_synthesis(self):
        fake_store = mock.Mock()
        fake_store.list.return_value = [{"jobId": "a" * 64, "status": "synthesizing"}]
        with self.assertRaises(StudioError) as ctx:
            cli.dispatch(fake_store, {"op": "install-voice-dsp", "acceptLicenses": True})
        self.assertEqual(ctx.exception.code, "conflict")

    def test_install_voice_dsp_uses_no_deps_and_checks_pinned_versions(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            fake_py = Path(tmp) / "python"
            fake_py.write_text("", encoding="utf-8")
            calls = []

            def fake_run(cmd, **kw):
                calls.append(cmd)
                proc = mock.Mock(returncode=0, stdout="", stderr="")
                if "-c" in cmd:
                    if "PackageNotFoundError" in cmd[cmd.index("-c") + 1]:
                        # Simulate mlx changing on second snapshot
                        is_after = len([c for c in calls if "-c" in c and "PackageNotFoundError" in c[c.index("-c") + 1]]) >= 2
                        proc.stdout = (
                            '{"mlx": "0.99.0", "mlx-audio": "0.6.10", "mistral-common": "1.13.1", "numpy": "2.3.5", "scipy": "1.18.1"}'
                            if is_after
                            else '{"mlx": "0.32.5", "mlx-audio": "0.6.10", "mistral-common": "1.13.1", "numpy": "2.3.5", "scipy": "1.18.1"}'
                        )
                    else:
                        proc.stdout = '{"numpy": true, "scipy": true, "pyloudnorm": true, "parselmouth": true}'
                return proc

            with (
                mock.patch("studio98.uv_bootstrap.ensure_uv", return_value=Path("/managed/uv")),
                mock.patch("subprocess.run", side_effect=fake_run),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    narrators.install_voice_dsp(fake_py, accept_licenses=True)
            self.assertIn("Pinned runtime package versions changed unexpectedly", str(ctx.exception))
            uv_calls = [c for c in calls if len(c) >= 3 and c[1] == "pip" and c[2] == "install"]
            self.assertEqual(len(uv_calls), 1)
            self.assertIn("--no-deps", uv_calls[0])
            self.assertIn("--python", uv_calls[0])

    def test_broker_routes_voice_dsp_install_to_selected_host(self):
        from studio98.broker import Broker

        svc = Broker.__new__(Broker)
        svc.registry = {"selectedHostId": "remote-mac"}
        fake_tr = mock.Mock()
        fake_tr.rpc.return_value = {"installed": True, "narrators": []}
        svc._transport_for_id = mock.Mock(return_value=("remote-mac", fake_tr))

        res = Broker.rpc(svc, {"op": "install-voice-dsp", "hostId": "remote-mac", "acceptLicenses": True})
        svc._transport_for_id.assert_called_once_with("remote-mac")
        fake_tr.rpc.assert_called_once_with({"op": "install-voice-dsp", "acceptLicenses": True})
        self.assertEqual(res["hostId"], "remote-mac")
        self.assertTrue(res["installed"])

    def test_approved_gravitas_and_classic_dsp_configs_preserved(self):
        grav = postprocess.POSTPROCESS_CONFIGS["gravitas"]
        clas = postprocess.POSTPROCESS_CONFIGS["classic"]
        self.assertEqual(grav["prosody"]["pitch_semitones"], -0.8)
        self.assertEqual(grav["prosody"]["formant_ratio"], 0.96)
        self.assertEqual(grav["prosody"]["tempo_rate"], 0.97)
        self.assertEqual(clas["prosody"]["pitch_semitones"], 1.6)
        self.assertEqual(clas["prosody"]["formant_ratio"], 1.04)
        self.assertEqual(clas["prosody"]["tempo_rate"], 1.06)

    def test_longform_8gb_script_uses_valid_default_narrator_original(self):
        text = (ROOT / "scripts/studio98/qualify_longform_8gb.py").read_text(encoding="utf-8")
        self.assertNotIn('"narrator": "it_original"', text)
        self.assertIn('"narrator": "original"', text)
        self.assertEqual(narrators.resolve_narrator("it", "original")["id"], "original")

    def test_probe_python_dsp_distinguishes_venv_symlink_sharing_base_binary(self):
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            venv_py = Path(tmp) / "tts" / "bin" / "python"
            venv_py.parent.mkdir(parents=True)
            os.symlink(sys.executable, venv_py)
            fake_proc = mock.Mock(
                returncode=0,
                stdout='{"numpy": true, "scipy": true, "pyloudnorm": true, "parselmouth": true}\n',
                stderr="",
            )
            with mock.patch("subprocess.run", return_value=fake_proc) as m_run:
                res = narrators._probe_python_dsp(venv_py)
            m_run.assert_called_once()
            self.assertEqual(res, {"numpy": True, "scipy": True, "pyloudnorm": True, "parselmouth": True})


if __name__ == "__main__":
    unittest.main()
