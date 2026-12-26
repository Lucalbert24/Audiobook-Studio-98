"""Unit and integration tests for Phase 24 Adaptive Synthesis Supervisor & Telemetry."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np

from studio98.book import RATE, save_audio
from studio98.manifest import initialize
from studio98.pipeline import group_receipt, isolated_synthesis, read_groups
from studio98.store import Cancelled, Store, StudioError
from studio98.supervisor import (
    load_supervisor_state,
    should_proactively_recycle,
    wait_for_memory_stabilization,
)
from studio98.text import atomic_json, load_json


def _make_job(tmp_dir: Path, *, adaptive: bool = True, n_chunks: int = 6):
    store = Store(tmp_dir / "state")
    ident = "a" * 64
    job_dir = store.directory(ident)
    job_dir.mkdir(parents=True, exist_ok=True)
    src = job_dir / "source.txt"
    src.write_text("Test book content.", encoding="utf-8")
    store.insert(ident, {"title": "Test Book", "author": "Author"}, status="synthesizing")

    rows = [
        {
            "id": i,
            "chapter": 1,
            "title": "Chapter 1",
            "source": "s1",
            "start": (i - 1) * 20,
            "end": i * 20,
            "raw": f"Sentence number {i}. ",
            "text": f"Sentence number {i}.",
            "text_units": 18,
            "boundary": 5,
        }
        for i in range(1, n_chunks + 1)
    ]
    config = {
        "backend": "voxtral",
        "language": "en",
        "voice": "neutral_male",
        "batch": 1,
        "seed": 2026,
        "cache_bytes": 32 * 1024**2,
        "low_memory": adaptive,
        "adaptive_memory": adaptive,
    }
    manifest = initialize(
        job_dir,
        src,
        ("Test Book", "Author", [("s1", "Chapter 1", "Test")], None),
        config,
        rows,
        model={"repo": "test", "revision": "rev1"},
    )
    return store, ident, job_dir, manifest


def _commit_chunk(job_dir: Path, manifest: dict, offset: int):
    row = manifest["chunks"][offset]
    t = np.linspace(0, 0.5, RATE // 2, dtype=np.float32)
    audio = (0.15 * np.sin(2 * np.pi * (220 + offset * 30) * t)).astype(np.float32)
    rec = save_audio(job_dir, row, manifest["id"], audio, 6, "studio")
    (job_dir / "groups").mkdir(exist_ok=True)
    atomic_json(group_receipt(job_dir, offset), {
        "manifest": manifest["id"],
        "ids": [row["id"]],
        "rng": None,
        "wavs": [rec["sha256"]],
        "samples": rec["samples"],
        "words": len(row["text"].split()),
        "chars": len(row["text"]),
        "seconds": 1.0,
        "cacheBytes": 0,
        "activeBytes": 0,
        "peakBytes": 0,
    })


class TestPhase24Supervisor(unittest.TestCase):
    def test_proactive_recycle_triggers_before_emergency_ceiling(self):
        ok, reason = should_proactively_recycle(
            host_sample={"free_pct": 26, "vm_pressure_level": 1},
            guard_summary={"totalSwapGrowthMib": 2100.0, "inferenceSwapGrowthMib": 100.0},
            chunks_in_worker=10,
        )
        self.assertTrue(ok)
        self.assertIn("proactive_total_swap_growth", reason)

        ok2, _ = should_proactively_recycle(
            host_sample={"free_pct": 35, "vm_pressure_level": 1},
            guard_summary={"totalSwapGrowthMib": 500.0, "inferenceSwapGrowthMib": 50.0},
            chunks_in_worker=10,
        )
        self.assertFalse(ok2)

    def test_supervisor_recycles_cleanly_and_preserves_checkpoints_without_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, ident, job_dir, manifest = _make_job(Path(tmp), adaptive=True, n_chunks=6)
            calls = []

            def fake_stage_runner(st, jid, args, log_path, code, msg, **kw):
                _, off = read_groups(job_dir, manifest)
                calls.append(off)
                # Commit 2 chunks per worker, then simulate proactive recycle (run 1),
                # reactive GateStop (run 2), and clean finish (run 3).
                for k in range(off, min(off + 2, 6)):
                    _commit_chunk(job_dir, manifest, k)
                if len(calls) == 1:
                    err = StudioError(code, msg)
                    err.diagnostics = {"category": "worker_recycle", "recycleReason": "proactive_total_swap_growth"}
                    raise err
                if len(calls) == 2:
                    err = StudioError(code, msg)
                    err.diagnostics = {"category": "resource_gate", "originalMessage": "GateStop: swap limit"}
                    raise err

            def fake_stabilizer(*, check_cancel, on_status, **kw):
                check_cancel()
                on_status("optimizing_memory", "Optimizing memory", {"waitedSeconds": 0.0})
                on_status("waiting_for_memory", "Waiting for memory", {"freePct": 58, "swapMib": 1200.0, "vmPressureLevel": 1, "waitedSeconds": 2.0})
                return True, {"freePct": 58, "swapMib": 1200.0, "vmPressureLevel": 1}, 2.0

            groups = isolated_synthesis(
                store, ident, job_dir, manifest, False,
                stage_runner=fake_stage_runner,
                stabilizer=fake_stabilizer,
                sleep_fn=lambda _: None,
            )

            self.assertEqual(calls, [0, 2, 4])
            self.assertEqual(len(groups), 6)
            self.assertEqual([g["ids"][0] for g in groups], [1, 2, 3, 4, 5, 6])

            sup = load_json(job_dir / "supervisor-state.json")
            self.assertEqual(sup["workerRuns"], 3)
            self.assertEqual(sup["recycleCount"], 2)
            self.assertEqual(sup["proactiveRecycles"], 1)
            self.assertEqual(sup["reactiveRecycles"], 1)
            self.assertEqual(sup["consecutiveNoProgressRestarts"], 0)

            # Verify UI sub-states were recorded in store events
            events = store.events(ident, 0)
            sub_states = [e.get("subState") for e in events if e.get("subState")]
            for expected in ("optimizing_memory", "waiting_for_memory", "restarting_worker", "resuming_checkpoint"):
                self.assertIn(expected, sub_states)

            # Verify persistent memory-telemetry.jsonl exists and recorded events
            lines = (job_dir / "memory-telemetry.jsonl").read_text(encoding="utf-8").strip().splitlines()
            ev_types = [json.loads(ln)["event"] for ln in lines]
            self.assertIn("worker_start", ev_types)
            self.assertIn("worker_exit", ev_types)
            self.assertIn("stabilized", ev_types)

    def test_job_wide_baseline_never_resets_and_escalates_to_manual_intervention(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, ident, job_dir, manifest = _make_job(Path(tmp), adaptive=True, n_chunks=4)
            # Pre-seed supervisor state with initial job swap = 500 MiB
            sup = load_supervisor_state(job_dir, sampler=lambda: {"swap_mib": 500.0})
            self.assertEqual(sup["jobInitialSwapMib"], 500.0)

            def fake_stage_runner(*args, **kw):
                err = StudioError("synthesis_failed", "GateStop")
                err.diagnostics = {"category": "resource_gate", "originalMessage": "Emergency swap ceiling"}
                raise err

            # Even after worker exits, swap stays at 3200 MiB (+2700 > 2560 ceiling) and free=18%
            def bad_stabilizer(*, check_cancel, on_status, **kw):
                return True, {"freePct": 18, "swapMib": 3200.0, "vmPressureLevel": 2}, 4.0

            with self.assertRaises(StudioError) as ctx:
                isolated_synthesis(
                    store, ident, job_dir, manifest, False,
                    stage_runner=fake_stage_runner,
                    stabilizer=bad_stabilizer,
                    sleep_fn=lambda _: None,
                )
            self.assertEqual(ctx.exception.code, "manual_intervention_required")
            self.assertTrue(ctx.exception.diagnostics["manualInterventionRequired"])
            self.assertTrue(ctx.exception.diagnostics["synthesisResumable"])
            # Baseline was never reset
            sup_after = load_json(job_dir / "supervisor-state.json")
            self.assertEqual(sup_after["jobInitialSwapMib"], 500.0)

    def test_bounded_no_progress_restarts_trigger_manual_intervention(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, ident, job_dir, manifest = _make_job(Path(tmp), adaptive=True, n_chunks=4)
            attempts = []

            def failing_runner(*args, **kw):
                attempts.append(1)
                err = StudioError("synthesis_failed", "GateStop")
                err.diagnostics = {"category": "resource_gate", "originalMessage": "No progress"}
                raise err

            def ok_stabilizer(*, check_cancel, on_status, **kw):
                return True, {"freePct": 55, "swapMib": 1000.0, "vmPressureLevel": 1}, 2.0

            with self.assertRaises(StudioError) as ctx:
                isolated_synthesis(
                    store, ident, job_dir, manifest, False,
                    stage_runner=failing_runner,
                    stabilizer=ok_stabilizer,
                    sleep_fn=lambda _: None,
                )
            self.assertEqual(ctx.exception.code, "manual_intervention_required")
            self.assertEqual(len(attempts), 3)

    def test_cancellation_aborts_stabilization_wait(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, ident, _, _ = _make_job(Path(tmp), adaptive=True, n_chunks=2)
            store.cancel(ident)
            with self.assertRaises(Cancelled):
                wait_for_memory_stabilization(
                    check_cancel=lambda: store.check_cancel(ident),
                    on_status=lambda *_: None,
                    sampler=lambda: {"free_pct": 15, "vm_pressure_level": 2, "swap_mib": 2000.0},
                    gpu_reader=lambda: 0,
                    sleep_fn=lambda _: None,
                )

    def test_non_adaptive_6bit_path_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, ident, job_dir, manifest = _make_job(Path(tmp), adaptive=False, n_chunks=2)
            calls = []

            def failing_runner(*args, **kw):
                calls.append(1)
                err = StudioError("synthesis_failed", "GateStop")
                err.diagnostics = {"category": "resource_gate", "originalMessage": "6bit stop"}
                raise err

            with self.assertRaises(StudioError) as ctx:
                isolated_synthesis(store, ident, job_dir, manifest, False, stage_runner=failing_runner)
            self.assertEqual(ctx.exception.code, "synthesis_failed")
            self.assertEqual(len(calls), 1)
            self.assertFalse((job_dir / "supervisor-state.json").exists())


if __name__ == "__main__":
    unittest.main()
