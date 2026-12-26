"""Regression tests for Phase 24.3: Unified low-memory worker supervision for ASR."""
from __future__ import annotations

from contextlib import contextmanager
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from studio98.book import RATE, save_audio
from studio98.manifest import initialize
from studio98.pipeline import score, windows
from studio98 import recognize
from studio98.store import Store, StudioError
from studio98.supervisor import WorkerRecycleRequested, load_supervisor_state
from studio98.text import atomic_json, load_json


def _make_job(tmp_dir: Path, *, adaptive: bool = True, n_chunks: int = 4):
    store = Store(tmp_dir / "state")
    ident = "b" * 64
    job_dir = store.directory(ident)
    job_dir.mkdir(parents=True, exist_ok=True)
    src = job_dir / "source.txt"
    src.write_text("Test text.", encoding="utf-8")
    store.insert(ident, {"title": "ASR Test", "author": "Author"}, status="verifying")
    rows = [
        {
            "id": i,
            "chapter": 1,
            "title": "Cap 1",
            "source": "s1",
            "start": (i - 1) * 15,
            "end": i * 15,
            "raw": f"Frase {i}. ",
            "text": f"Frase {i}.",
            "text_units": 9,
            "boundary": 5,
        }
        for i in range(1, n_chunks + 1)
    ]
    cfg = {
        "backend": "voxtral",
        "language": "it",
        "voice": "it_male",
        "batch": 1,
        "seed": 2026,
        "cache_bytes": (32 if adaptive else 384) * 1024**2,
        "low_memory": adaptive,
        "adaptive_memory": adaptive,
    }
    manifest = initialize(
        job_dir, src, ("ASR Test", "Author", [("s1", "Cap 1", "Test")], None),
        cfg, rows, model={"repo": "test", "revision": "rev1"},
    )
    t = np.linspace(0, 0.4, int(RATE * 0.4), dtype=np.float32)
    for idx, row in enumerate(rows):
        audio = (0.12 * np.sin(2 * np.pi * (220 + idx * 55) * t)).astype(np.float32)
        save_audio(job_dir, row, manifest["id"], audio, 5, "studio")
    ver_dir = job_dir / "verification"
    windows(job_dir, manifest, ver_dir, originals=True)
    return store, ident, job_dir, ver_dir, manifest


class _FakeGuard:
    def __init__(self, swap_growth: float = 0.0):
        self.phases: list[str] = []
        self._swap = swap_growth

    def __call__(self, force=False):
        pass

    def enter_phase(self, name: str):
        self.phases.append(name)

    def summary(self):
        return {
            "loadSwapGrowthMib": 100.0,
            "inferenceSwapGrowthMib": self._swap,
            "totalSwapGrowthMib": 100.0 + self._swap,
        }


class TestPhase243UnifiedSupervisor(unittest.TestCase):
    def test_recognize_commits_receipt_and_requests_proactive_recycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, job_dir, ver_dir, _ = _make_job(Path(tmp), adaptive=True, n_chunks=3)

            @contextmanager
            def fake_lease(deadline=None, *, adaptive=False):
                yield _FakeGuard(swap_growth=320.0), []  # >= 288 MiB proactive threshold

            fake_whisper = mock.MagicMock()
            fake_whisper.transcribe.return_value = {"text": "Frase 1.", "segments": []}

            with (
                mock.patch.object(recognize, "snapshot", return_value=Path("/models/whisper/rev1")),
                mock.patch.object(recognize, "recognizer_identity", return_value={"package": "mlx-whisper", "version": "0.4", "mlx": "0.32.5"}),
                mock.patch.object(recognize, "mlx_lease", side_effect=fake_lease),
                mock.patch.object(recognize, "sample_host", return_value={"free_pct": 30, "vm_pressure_level": 1, "swap_mib": 1500.0}),
                mock.patch.dict(sys.modules, {"mlx_whisper": fake_whisper}),
            ):
                with self.assertRaises(WorkerRecycleRequested):
                    recognize.run([ver_dir], peer=False, production=True)

            # First receipt MUST be atomically committed before recycle exit
            self.assertEqual(recognize.count_valid_receipts(ver_dir, peer=False), 1)
            events = [
                json.loads(line)["event"]
                for line in (job_dir / "memory-telemetry.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertIn("asr_before_load", events)
            self.assertIn("asr_after_load", events)
            self.assertIn("asr_window", events)
            self.assertIn("asr_proactive_recycle", events)

    def test_pipeline_score_supervises_whisper_and_resumes_from_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, ident, job_dir, ver_dir, _ = _make_job(Path(tmp), adaptive=True, n_chunks=4)
            seg_dir = ver_dir / "matched-whisper-segments"
            calls = []

            def fake_stage_runner(st, jid, cmd, log_path, code, msg, **kw):
                existing = len(list(seg_dir.glob("*.json"))) if seg_dir.is_dir() else 0
                calls.append(existing)
                seg_dir.mkdir(exist_ok=True)
                for k in range(existing + 1, min(existing + 2, 4) + 1):
                    atomic_json(seg_dir / f"{k:05}.json", {"ok": True})
                if len(calls) == 1:
                    err = StudioError(code, msg)
                    err.diagnostics = {"category": "worker_recycle", "recycleReason": "proactive_inference_swap_growth"}
                    raise err
                if len(calls) == 2:
                    err = StudioError(code, msg)
                    err.diagnostics = {"category": "resource_gate", "originalMessage": "384 MiB post-load"}
                    raise err
                atomic_json(ver_dir / "matched-whisper.json", {"segments": [], "totals": {"wer": 0.0}})

            def ok_stabilizer(*, check_cancel, on_status, **kw):
                check_cancel()
                on_status("optimizing_memory", "Optimizing memory", {"waitedSeconds": 0.0})
                on_status("waiting_for_memory", "Waiting for memory", {"freePct": 52, "swapMib": 1400.0, "vmPressureLevel": 1})
                return True, {"freePct": 52, "swapMib": 1400.0, "vmPressureLevel": 1}, 2.0

            res = score(
                store, ident, ver_dir, peer=False,
                stage_runner=fake_stage_runner,
                stabilizer=ok_stabilizer,
                sleep_fn=lambda _: None,
            )
            self.assertEqual(calls, [0, 2, 4])
            self.assertEqual(res["totals"]["wer"], 0.0)
            sup = load_json(job_dir / "supervisor-state.json")
            self.assertEqual(sup["recycleCount"], 2)
            self.assertEqual(sup["proactiveRecycles"], 1)
            self.assertEqual(sup["reactiveRecycles"], 1)

    def test_pipeline_score_keeps_mac_mini_6bit_unsupervised(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, ident, job_dir, ver_dir, _ = _make_job(Path(tmp), adaptive=False, n_chunks=2)
            calls = []

            def failing_runner(*args, **kw):
                calls.append(1)
                err = StudioError("recognizer_failed", "GateStop")
                err.diagnostics = {"category": "resource_gate", "originalMessage": "6bit stop"}
                raise err

            with self.assertRaises(StudioError) as ctx:
                score(store, ident, ver_dir, peer=False, stage_runner=failing_runner)
            self.assertEqual(ctx.exception.code, "recognizer_failed")
            self.assertEqual(len(calls), 1)
            self.assertFalse((job_dir / "supervisor-state.json").exists())

    def test_supervisor_preserves_job_initial_swap_across_tts_and_asr(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, ident, job_dir, ver_dir, _ = _make_job(Path(tmp), adaptive=True, n_chunks=2)
            sup = load_supervisor_state(job_dir, sampler=lambda: {"swap_mib": 777.0})
            self.assertEqual(sup["jobInitialSwapMib"], 777.0)

            def failing_runner(*args, **kw):
                err = StudioError("recognizer_failed", "GateStop")
                err.diagnostics = {"category": "resource_gate", "originalMessage": "No progress"}
                raise err

            with self.assertRaises(StudioError) as ctx:
                score(
                    store, ident, ver_dir, peer=True,
                    stage_runner=failing_runner,
                    stabilizer=lambda check_cancel, on_status, **kw: (True, {"freePct": 50, "swapMib": 1100.0, "vmPressureLevel": 1}, 2.0),
                    sleep_fn=lambda _: None,
                )
            self.assertEqual(ctx.exception.code, "manual_intervention_required")
            sup_after = load_json(job_dir / "supervisor-state.json")
            self.assertEqual(sup_after["jobInitialSwapMib"], 777.0)


if __name__ == "__main__":
    unittest.main()
