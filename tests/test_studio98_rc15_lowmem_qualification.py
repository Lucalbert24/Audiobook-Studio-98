"""RC15 regression & integration tests for low-memory qualification, provisioning order,
GateStop failure telemetry, stage distinction/resumption, and explicit 4-bit opt-in."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from studio98 import broker, profiles, qualify, runtime  # noqa: E402
from studio98.provisioning import ProvisioningManager, inspect_local_environment  # noqa: E402
from studio98.transport import LocalSubprocessTransport  # noqa: E402
from studio98.version import PROTOCOL_VERSION, RELEASE_VERSION, evaluate_backend_compatibility  # noqa: E402


class RC15LowMemoryQualificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / "runtime").mkdir(parents=True, exist_ok=True)
        (self.home / "jobs").mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_deps_and_models(self):
        rt = self.home / "runtime"
        native_bin = rt / "native/bin"
        native_bin.mkdir(parents=True, exist_ok=True)
        for tool in ("python", "ffmpeg", "ffprobe", "pdftotext", "pdftoppm", "pdftohtml", "pdfinfo", "tesseract"):
            p = native_bin / tool
            p.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            os.chmod(p, 0o755)
        from studio98.text import sha
        for pname in ("tts", "whisper", "peer"):
            pdir = rt / pname / "bin"
            pdir.mkdir(parents=True, exist_ok=True)
            py = pdir / "python"
            py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            os.chmod(py, 0o755)
            lock = ROOT / "installer" / f"{pname}.lock"
            (rt / pname / ".studio-requirements").write_text(sha(lock), encoding="utf-8")
        # Create minimal fake manifest pointing to tiny valid files for inspection tests
        model_file = self.home / "models/mock--m/rev1/model.bin"
        model_file.parent.mkdir(parents=True, exist_ok=True)
        payload = b"ok-weights"
        model_file.write_bytes(payload)
        import hashlib
        manifest = self.home / "mock_models.json"
        manifest.write_text(json.dumps([{
            "name": "Mock Model",
            "repo": "mock/m",
            "revision": "rev1",
            "files": [{"path": "model.bin", "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}],
        }]), encoding="utf-8")
        return manifest

    def test_01_provisioning_order_and_rc15_version_compatibility(self):
        self.assertEqual(RELEASE_VERSION, "1.0.0-beta.3")
        self.assertEqual(PROTOCOL_VERSION, 19)
        rc15 = evaluate_backend_compatibility(
            "1.0.0-rc15",
            backend_path="/Users/x/Library/Application Support/Studio98 Public/backends/1.0.0-rc15",
            capabilities={"narrators": True, "narratorPreview": True, "protocolVersion": 15},
        )
        self.assertFalse(rc15["compatible"])
        self.assertTrue(rc15["updateRequired"])

        # provision.py must NOT run sample.py before qualification
        provision_src = (ROOT / "installer/provision.py").read_text(encoding="utf-8")
        self.assertNotIn("installer/sample.py", provision_src)
        self.assertIn("dependencies.ready", provision_src)
        self.assertIn("models.ready", provision_src)
        setup_src = (ROOT / "installer/setup").read_text(encoding="utf-8")
        self.assertIn("studio98.qualify --auto-provision", setup_src)

    def test_02_consolidated_single_load_and_mac_mini_default_unchanged(self):
        # Default 16 GB Mac mini profile keeps 384 MiB cache, 6-bit, no low_memory key
        p_it = profiles.profile("it")
        p_en = profiles.profile("en")
        self.assertEqual(p_it["settings"]["cache_bytes"], 384 * 1024**2)
        self.assertEqual(p_en["settings"]["cache_bytes"], 384 * 1024**2)
        self.assertEqual(p_it["memory"]["cacheLimitMiB"], 384)
        self.assertEqual(p_it["quantization"], "6-bit")
        self.assertNotIn("low_memory", p_it["settings"])
        self.assertEqual(p_it["settings"]["model"], "voxtral-4b-tts-2603-6bit")

        # Low-memory 6-bit profile uses 64 MiB cache + explicit low_memory flag
        p_low6 = profiles.profile("it", low_memory=True)
        self.assertEqual(p_low6["settings"]["cache_bytes"], 64 * 1024**2)
        self.assertTrue(p_low6["settings"]["low_memory"])
        self.assertEqual(p_low6["memory"]["cacheLimitMiB"], 64)
        self.assertEqual(p_low6["quantization"], "6-bit")

        # Opt-in 4-bit profile uses pinned 4-bit repo/revision + 32 MiB cache (Phase 23)
        p_low4 = profiles.profile("en", voice="casual_female", quantization="4bit")
        self.assertEqual(p_low4["settings"]["cache_bytes"], 32 * 1024**2)
        self.assertTrue(p_low4["settings"]["low_memory"])
        self.assertTrue(p_low4["settings"]["adaptive_memory"])
        self.assertEqual(p_low4["quantization"], "4-bit")
        self.assertEqual(p_low4["repository"], "mlx-community/Voxtral-4B-TTS-2603-mlx-4bit")
        self.assertEqual(p_low4["settings"]["repository"], "mlx-community/Voxtral-4B-TTS-2603-mlx-4bit")

        # Stage 1 script loads StudioVoxtral once and calls set_voice() for EN optional sample
        s1 = qualify._stage1_script(
            self.home / "sample-it.wav",
            self.home / "sample-en.wav",
            64 * 1024**2,
            True,
            "mlx-community/Voxtral-4B-TTS-2603-mlx-6bit",
            "11682c79d1bdda7a500fa146276459e3c6e253ad",
        )
        self.assertEqual(s1.count("StudioVoxtral("), 1)
        self.assertIn('backend.set_voice("en", "neutral_male")', s1)

    def test_03_gatestop_records_structured_failure_telemetry(self):
        fake_samples = [
            {"free_pct": 42, "swap_mib": 100.0, "peak_rss_bytes": 1, "time": 1.0},
            {"free_pct": 27, "swap_mib": 320.0, "peak_rss_bytes": 2, "time": 2.0},
        ]
        idx = {"n": 0}

        def fake_sample():
            val = fake_samples[min(idx["n"], len(fake_samples) - 1)]
            idx["n"] += 1
            return val

        with mock.patch("studio98.runtime.HOME", self.home), \
             mock.patch("studio98.runtime.gpu_utilization", return_value=5), \
             mock.patch("studio98.runtime.sample_host", side_effect=fake_sample), \
             mock.patch("studio98.runtime.time.sleep"):
            with runtime.mlx_lease() as (guard, _):
                with self.assertRaises(runtime.GateStop) as ctx:
                    guard(force=True)
        self.assertEqual(str(ctx.exception), "Memory pressure or swap growth reached the Studio limit.")
        tel = ctx.exception.telemetry
        self.assertIsNotNone(tel)
        self.assertEqual(tel["triggerCondition"], "free_memory_below_30pct")
        self.assertEqual(tel["baselineFreePct"], 42)
        self.assertEqual(tel["currentFreePct"], 27)
        self.assertEqual(tel["swapGrowthMib"], 220.0)
        self.assertEqual(tel["maxSwapGrowthMib"], 512)

    def test_04_stage_distinction_and_resumption_from_failed_qualification(self):
        manifest = self._seed_deps_and_models()
        rt = self.home / "runtime"
        (rt / "dependencies.ready").write_text("{}", encoding="utf-8")
        (rt / "models.ready").write_text("{}", encoding="utf-8")
        (rt / "local.ready").unlink(missing_ok=True)

        fake_hw = {
            "appleSilicon": True, "arch": "arm64", "ramGb": 8.0, "diskFreeGb": 40.0,
            "dependenciesReady": True, "modelsReady": True, "localRuntimeReady": False,
            "lowMemory4BitReady": False, "missingModels": [],
            "qualificationRequired": True, "qualified": None, "lowMemoryProfile": False,
            "viable": False, "reason": "Run qualification.",
        }

        def fail_s1(_code, _py, _to):
            raise runtime.GateStop(
                "Memory pressure or swap growth reached the Studio limit.",
                telemetry={"triggerCondition": "free_memory_below_30pct", "swapGrowthMib": 120.0},
            )

        with mock.patch("studio98.runtime.hardware_capabilities", return_value=fake_hw):
            q_fail = qualify.run_qualification(self.home / "qualification.json", stage_runner=fail_s1, home=self.home)
        self.assertFalse(q_fail["passed"])
        self.assertEqual(q_fail["failedStage"], "stage1_voxtral")
        self.assertEqual(q_fail["failureTelemetry"]["triggerCondition"], "free_memory_below_30pct")
        # dependencies.ready and models.ready MUST remain intact!
        self.assertTrue((rt / "dependencies.ready").is_file())
        self.assertTrue((rt / "models.ready").is_file())
        self.assertFalse((rt / "local.ready").exists())

        with mock.patch("studio98.provisioning._safe_sysctl", return_value="8589934592"):
            insp = inspect_local_environment(home=self.home, models_manifest_override=manifest)
        self.assertEqual(insp["stages"]["dependencies"]["status"], "installed")
        self.assertEqual(insp["stages"]["models"]["status"], "installed")
        self.assertEqual(insp["stages"]["qualification"]["status"], "failed")
        self.assertFalse(insp["stages"]["conversionEnabled"])

        # Resuming qualification directly skips reinstalling deps/models and enables conversion even if optional sample failed!
        def pass_runner_sample_err(code, _py, _to):
            if "sampleError" in code:
                return {"ok": True, "sampleError": "EN optional sample failed", "peak_mlx_mb": 3890.0}
            return {"ok": True, "min_free_pct": 40, "max_swap_delta_mib": 12.0}

        with mock.patch("studio98.runtime.hardware_capabilities", return_value=fake_hw):
            q_ok = qualify.run_qualification(self.home / "qualification.json", stage_runner=pass_runner_sample_err, home=self.home)
        self.assertTrue(q_ok["passed"])
        self.assertTrue((rt / "local.ready").is_file())
        self.assertFalse(q_ok["samples"]["available"])
        self.assertIn("EN optional sample failed", q_ok["samples"]["error"])

        with mock.patch("studio98.provisioning._safe_sysctl", return_value="8589934592"):
            insp_after = inspect_local_environment(home=self.home, models_manifest_override=manifest)
        self.assertTrue(insp_after["stages"]["conversionEnabled"])
        self.assertEqual(insp_after["stages"]["samples"]["status"], "failed")

    def test_05_no_silent_4bit_downgrade_requires_explicit_confirmation(self):
        mgr = ProvisioningManager(root=ROOT, home=self.home)
        local_tr = LocalSubprocessTransport(ROOT, self.home / "jobs", home=self.home)
        svc = broker.Broker(
            local_tr,
            self.home / "Desktop",
            self.home / "cache",
            home=self.home,
            provisioner=mgr,
        )
        # Missing confirmQuantization='4bit' MUST be rejected
        from studio98.transport import RemoteError
        with self.assertRaises(RemoteError) as ctx:
            svc.rpc({"op": "enable-low-memory-4bit"})
        self.assertEqual(ctx.exception.code, "bad_request")

        with self.assertRaises(RemoteError):
            svc.rpc({"op": "enable-low-memory-4bit", "confirmQuantization": "auto"})

        # Standard models.json must NOT include 4-bit weights
        std_models = json.loads((ROOT / "installer/models.json").read_text(encoding="utf-8"))
        self.assertFalse(any("4bit" in m["repo"].lower() for m in std_models))
        lowmem_models = json.loads((ROOT / "installer/models-lowmem.json").read_text(encoding="utf-8"))
        self.assertEqual(lowmem_models[0]["repo"], "mlx-community/Voxtral-4B-TTS-2603-mlx-4bit")

    def test_06_subprocess_qual_json_preserves_failure_telemetry_on_nonzero_exit(self):
        script = (
            "import json, sys; "
            "print('QUAL_JSON:' + json.dumps({'ok': False, 'triggerCondition': 'swap_growth_exceeded_512mib', "
            "'errorMessage': 'Memory pressure or swap growth reached the Studio limit.', 'swap': {'growthMib': 610.5}})); "
            "sys.exit(20)"
        )
        with self.assertRaises(runtime.GateStop) as ctx:
            qualify._probe_stage(script, Path(sys.executable), timeout_s=10, home=self.home)
        self.assertEqual(ctx.exception.telemetry["triggerCondition"], "swap_growth_exceeded_512mib")
        self.assertEqual(ctx.exception.telemetry["swap"]["growthMib"], 610.5)


if __name__ == "__main__":
    unittest.main()
