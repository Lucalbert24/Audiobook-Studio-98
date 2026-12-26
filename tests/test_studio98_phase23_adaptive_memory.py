"""Phase 23 regression tests: adaptive 8 GB memory guard, 4-bit optimizations, and diagnostic CLI."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from studio98 import profiles, qualify, qualify_8gb, runtime


class Phase23AdaptiveMemoryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self._orig_home = os.environ.get("STUDIO98_HOME")
        os.environ["STUDIO98_HOME"] = str(self.home)

    def tearDown(self):
        if self._orig_home is None:
            os.environ.pop("STUDIO98_HOME", None)
        else:
            os.environ["STUDIO98_HOME"] = self._orig_home
        self._tmp.cleanup()

    def test_01_adaptive_guard_allows_one_time_load_paging_when_inference_is_flat(self):
        """Reproduces the real 8 GB MacBook Air 4-bit load telemetry (+1324 MiB swap, 29% free, WARN)
        and verifies adaptive guard passes when post-load inference swap stays flat."""
        samples = iter([
            # Pre-lease baseline
            {"free_pct": 47, "swap_mib": 1037.69, "vm_pressure_level": 1, "vm_pressure_label": "normal", "gpu_busy": False},
            # During model loading (one-time XNU paging of 2.39 GiB Metal weights)
            {"free_pct": 29, "swap_mib": 2362.06, "vm_pressure_level": 2, "vm_pressure_label": "warn", "gpu_busy": True},
            # Stabilizing phase (captures post-load baseline = 2362.06 MiB)
            {"free_pct": 29, "swap_mib": 2362.06, "vm_pressure_level": 2, "vm_pressure_label": "warn", "gpu_busy": False},
            # Inference chunks: swap stays flat (+48 MiB, +96 MiB), free_pct >= 24%
            {"free_pct": 26, "swap_mib": 2410.0, "vm_pressure_level": 2, "vm_pressure_label": "warn", "gpu_busy": True},
            {"free_pct": 25, "swap_mib": 2458.0, "vm_pressure_level": 2, "vm_pressure_label": "warn", "gpu_busy": True},
        ])
        with mock.patch.object(runtime, "sample_host", side_effect=lambda: next(samples)):
            with runtime.mlx_lease(adaptive=True) as (guard, _baseline):
                guard.enter_phase("loading")
                guard(force=True)
                guard.enter_phase("stabilizing")
                guard.enter_phase("inference")
                guard(force=True)
                guard(force=True)
                summary = guard.summary()

        self.assertTrue(summary["adaptive"])
        self.assertEqual(summary["phase"], "inference")
        self.assertAlmostEqual(summary["loadSwapGrowthMib"], 1324.37, places=2)
        self.assertAlmostEqual(summary["inferenceSwapGrowthMib"], 95.94, places=2)
        self.assertEqual(summary["maxVmPressureLevel"], 2)

    def test_02_adaptive_guard_aborts_on_sustained_inference_swap_growth(self):
        """Even after a healthy load, > 384 MiB post-load inference swap growth must abort."""
        samples = iter([
            {"free_pct": 50, "swap_mib": 1000.0, "vm_pressure_level": 1, "vm_pressure_label": "normal", "gpu_busy": False},
            {"free_pct": 30, "swap_mib": 2100.0, "vm_pressure_level": 2, "vm_pressure_label": "warn", "gpu_busy": False},
            {"free_pct": 22, "swap_mib": 2520.0, "vm_pressure_level": 2, "vm_pressure_label": "warn", "gpu_busy": True},
        ])
        with mock.patch.object(runtime, "sample_host", side_effect=lambda: next(samples)):
            with self.assertRaises(runtime.GateStop) as ctx:
                with runtime.mlx_lease(adaptive=True) as (guard, _baseline):
                    guard.enter_phase("loading")
                    guard.enter_phase("stabilizing")
                    guard.enter_phase("inference")
                    guard(force=True)
        self.assertEqual(ctx.exception.telemetry["triggerCondition"], "sustained_inference_swap_growth")
        self.assertGreater(ctx.exception.telemetry["inferenceSwapGrowthMib"], 384.0)

    def test_03_adaptive_guard_aborts_on_critical_vm_pressure_and_emergency_swap(self):
        """Emergency stops (CRITICAL VM pressure x2 or > 2560 MiB total swap) abort in ANY phase."""
        # Case A: CRITICAL VM pressure (level 4) for 2 consecutive samples during loading
        samples_crit = iter([
            {"free_pct": 45, "swap_mib": 800.0, "vm_pressure_level": 1, "vm_pressure_label": "normal", "gpu_busy": False},
            {"free_pct": 14, "swap_mib": 1800.0, "vm_pressure_level": 4, "vm_pressure_label": "critical", "gpu_busy": True},
            {"free_pct": 12, "swap_mib": 1950.0, "vm_pressure_level": 4, "vm_pressure_label": "critical", "gpu_busy": True},
        ])
        with mock.patch.object(runtime, "sample_host", side_effect=lambda: next(samples_crit)):
            with self.assertRaises(runtime.GateStop) as ctx:
                with runtime.mlx_lease(adaptive=True) as (guard, _baseline):
                    guard.enter_phase("loading")
                    guard(force=True)
                    guard(force=True)
        self.assertEqual(ctx.exception.telemetry["triggerCondition"], "critical_vm_pressure")

        # Case B: Emergency total swap ceiling (> 2560 MiB) even during loading
        samples_swap = iter([
            {"free_pct": 45, "swap_mib": 500.0, "vm_pressure_level": 1, "vm_pressure_label": "normal", "gpu_busy": False},
            {"free_pct": 25, "swap_mib": 3200.0, "vm_pressure_level": 2, "vm_pressure_label": "warn", "gpu_busy": True},
        ])
        with mock.patch.object(runtime, "sample_host", side_effect=lambda: next(samples_swap)):
            with self.assertRaises(runtime.GateStop) as ctx:
                with runtime.mlx_lease(adaptive=True) as (guard, _baseline):
                    guard.enter_phase("loading")
                    guard(force=True)
        self.assertEqual(ctx.exception.telemetry["triggerCondition"], "emergency_swap_ceiling_exceeded")

    def test_04_mac_mini_6bit_fixed_guard_and_profile_unchanged(self):
        """Mac mini 6-bit production guard (adaptive=False) and profile settings must remain 100% unchanged."""
        samples = iter([
            {"free_pct": 47, "swap_mib": 1000.0, "vm_pressure_level": 1, "vm_pressure_label": "normal", "gpu_busy": False},
            {"free_pct": 29, "swap_mib": 1600.0, "vm_pressure_level": 2, "vm_pressure_label": "warn", "gpu_busy": True},
        ])
        with mock.patch.object(runtime, "sample_host", side_effect=lambda: next(samples)):
            with self.assertRaises(runtime.GateStop) as ctx:
                with runtime.mlx_lease(adaptive=False) as (guard, _baseline):
                    guard(force=True)
        self.assertEqual(ctx.exception.telemetry["triggerCondition"], "free_memory_and_swap_limit_exceeded")

        p6_it = profiles.profile("it")
        self.assertEqual(p6_it["settings"]["cache_bytes"], 384 * 1024**2)
        self.assertEqual(p6_it["settings"]["target"], 360)
        self.assertEqual(p6_it["settings"]["max_input"], 540)
        self.assertEqual(p6_it["settings"]["chars"], 540)
        self.assertEqual(p6_it["settings"]["max_tokens"], 4096)
        self.assertNotIn("adaptive_memory", p6_it["settings"])

        p4_it = profiles.profile("it", quantization="4bit")
        self.assertEqual(p4_it["settings"]["cache_bytes"], 32 * 1024**2)
        self.assertEqual(p4_it["settings"]["target"], 220)
        self.assertEqual(p4_it["settings"]["max_input"], 320)
        self.assertEqual(p4_it["settings"]["chars"], 340)
        self.assertEqual(p4_it["settings"]["max_tokens"], 2048)
        self.assertTrue(p4_it["settings"]["adaptive_memory"])
        self.assertEqual(qualify.LOW_MEM_4BIT_CACHE_BYTES, 32 * 1024**2)

    def test_05_diagnose_8gb_cli_and_physical_acceptance_gate(self):
        """Verify diagnose-8gb CLI help works and host > 8 GB is explicitly flagged PENDING_PHYSICAL_8GB_RUN."""
        proc = subprocess.run(
            [str(ROOT / "installer/studio"), "diagnose-8gb", "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--sustained-minutes", proc.stdout)
        self.assertIn("--quick", proc.stdout)
        self.assertIn("--home", proc.stdout)
        self.assertIn("--stage6-only", proc.stdout)

        # Ensure 16 GB+ hosts never claim physical 8 GB acceptance
        src = (ROOT / "scripts/studio98/qualify_8gb.py").read_text(encoding="utf-8")
        self.assertIn("PENDING_PHYSICAL_8GB_RUN", src)

    def test_06_stage6_real_sentence_split_wav_and_m4b_assembly(self):
        """Real file regression test for Phase 23.1: sentence-split recovery, WAV creation in a
        non-existent nested s6_rec directory, real ffmpeg AAC M4B assembly, and ffprobe validation."""
        import numpy as np
        from studio98.book import RATE
        from studio98.recovery import recovery_parts

        text = qualify_8gb.CONSECUTIVE_CHUNKS[0]
        row = {"id": 1, "start": 0, "end": len(text), "raw": text, "text": text}
        spans = recovery_parts(row, {"chars": 340, "segment": "linguistic"}, attempt=2)
        self.assertGreaterEqual(len(spans), 2, "Expected sentence-split recovery to produce >= 2 parts")

        # Synthesize clean non-silent 1-second 220 Hz/330 Hz tones for each split span
        t = np.linspace(0.0, 1.0, RATE, endpoint=False, dtype=np.float32)
        parts = [
            (0.15 * np.sin(2.0 * np.pi * (220.0 + idx * 55.0) * t)).astype(np.float32)
            for idx in range(len(spans))
        ]

        # Intentionally pass a nested non-existent directory (exact trigger of the Phase 23.1 bug)
        s6_dir = self.home / "nested_tmp" / "s6_rec"
        self.assertFalse(s6_dir.exists())

        native_bin = Path.home() / "Library/Application Support/Studio98 Public/runtime/native/bin"
        res = qualify_8gb.write_and_assemble_recovery_m4b(parts, s6_dir, native_bin=native_bin)

        self.assertTrue(res["passed"], res)
        self.assertTrue(res["joinQuality"]["ok"])
        self.assertTrue(Path(res["wavPath"]).is_file())
        self.assertGreater(res["wavBytes"], 44)
        self.assertTrue(Path(res["m4bPath"]).is_file())
        self.assertGreater(res["m4bBytes"], 1000)
        self.assertEqual(len(res["audioStreams"]), 1)
        self.assertEqual(res["audioStreams"][0]["codec_name"], "aac")
        self.assertGreaterEqual(res["audioDurationS"], 1.5)

    def test_07_summary_reports_failed_stage_categories_tracebacks_and_stage6_only_gate(self):
        """Summary must report exact failedStage, failureCategory, tracebacks, and never report
        successful physical acceptance when any required stage fails or is omitted."""
        import soundfile as sf

        # Failure categorization distinguishes memory, filesystem, assembly, synthesis, and asr
        self.assertEqual(qualify_8gb.classify_failure(runtime.GateStop("mem"), substage="synthesis"), "memory_guard")
        self.assertEqual(qualify_8gb.classify_failure(sf.LibsndfileError(1, "open"), substage="assembly"), "filesystem")
        self.assertEqual(qualify_8gb.classify_failure(OSError("no space"), substage="synthesis"), "filesystem")
        self.assertEqual(
            qualify_8gb.classify_failure(subprocess.CalledProcessError(1, ["ffmpeg"]), substage="assembly"),
            "assembly",
        )
        self.assertEqual(qualify_8gb.classify_failure(RuntimeError("decode"), substage="synthesis"), "synthesis")
        self.assertEqual(qualify_8gb.classify_failure(RuntimeError("whisper"), substage="asr"), "asr")

        # Full run where Stage 1-5 pass and Stage 6 fails must report failedStage='stage6_recovery_and_m4b'
        report = {
            "host": {"physical8GbHost": True, "physicalAcceptanceStatus": "IN_PROGRESS"},
            "stages": {
                "stage1_it_short": {"passed": True},
                "stage2_en_short": {"passed": True},
                "stage3_consecutive_chunks": {"passed": True},
                "stage4_sustained_narration": {"passed": True},
                "stage5_dual_asr": {"passed": True},
                "stage6_recovery_and_m4b": {
                    "passed": False,
                    "failureCategory": "filesystem",
                    "errorMessage": "LibsndfileError: Error opening '.../s6_rec/recovered.wav'",
                },
            },
        }
        qualify_8gb.finalize_report(report, is_8gb_physical=True, stage6_only=False)
        self.assertFalse(report["allStagesPassed"])
        self.assertEqual(report["failedStage"], "stage6_recovery_and_m4b")
        self.assertEqual(report["failureCategory"], "filesystem")
        self.assertEqual(report["host"]["physicalAcceptanceStatus"], "FAILED_ON_PHYSICAL_8GB")

        # Stage 6 only mode passing must NOT claim full PASSED_ON_PHYSICAL_8GB
        s6_only_report = {
            "host": {"physical8GbHost": True, "physicalAcceptanceStatus": "IN_PROGRESS"},
            "stages": {"stage6_recovery_and_m4b": {"passed": True}},
        }
        qualify_8gb.finalize_report(s6_only_report, is_8gb_physical=True, stage6_only=True)
        self.assertTrue(s6_only_report["stage6Passed"])
        self.assertFalse(s6_only_report["allStagesPassed"])
        self.assertIsNone(s6_only_report["failedStage"])
        self.assertEqual(s6_only_report["host"]["physicalAcceptanceStatus"], "STAGE6_ONLY_PASSED_PENDING_FULL_RUN")

        # Subprocess traceback is preserved when a stage crashes unexpectedly
        crash = qualify_8gb._run_py(
            Path(sys.executable),
            "raise RuntimeError('boom_stage6')",
            {},
            home=self.home,
            timeout_s=30,
        )
        self.assertFalse(crash["passed"])
        self.assertIn("boom_stage6", crash["errorMessage"])
        self.assertIn("Traceback (most recent call last):", crash.get("traceback") or "")


if __name__ == "__main__":
    unittest.main()
