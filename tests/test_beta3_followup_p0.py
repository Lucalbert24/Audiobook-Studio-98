"""Permanent regression tests for Beta 3 Re-Audit P0/P1 blockers (C01, M01, S06, A06-A09, S01/S02/S04)."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
import unittest
from unittest.mock import patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from studio98 import full_concurrent_pipeline as fc
from studio98 import pipeline
from studio98.book import make_plan
from studio98.normalizer_v2 import compile_for_narration_v2 as v2
from studio98.quality import screening, suspicion
from studio98.recognize import comparisons
from studio98.text import atomic_json, load_json, sha


def _tone(path: Path, hz=330, seconds=1, amp=10000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        w.writeframes(
            b"".join(struct.pack("<h", int(amp * math.sin(2 * math.pi * hz * i / 24000))) for i in range(24000)) * seconds
        )
    return path


def _row(text: str, lang: str = "en") -> dict:
    c = v2(text, lang)
    return {"text": c["canonical_text"], "spoken_text": c["spoken_representation"], "normalizer": c["normalizer"]}


class Beta3FollowupP0Test(unittest.TestCase):
    def test_s01_s02_s04_and_contraction_controls(self):
        for src, hyp, expected in (
            ("The cost was five dollars.", "The cost was five euros.", True),
            ("The distance is ten meters.", "The distance is ten kilometers.", True),
            ("Call John, not Mary.", "Call Mary, not John.", True),
            ("He cannot leave.", "He can't leave.", False),
            ("Do not enter.", "Don't enter.", False),
            ("He paid twelve dollars and fifty cents.", "He paid $12.50.", False),
            ("The cost was five dollars.", "The cost was $5.", False),
        ):
            r = _row(src, "en")
            m = comparisons(r, hyp)
            m["hypothesis"] = hyp
            f = suspicion(m, [], source_text=src, default_language="en")
            issues, u, _ = screening([{**r, "chapter": 1, "flags": []}], {1: m}, {1: m}, "en")
            self.assertEqual(f, expected, f"suspicion mismatch for {src!r} vs {hyp!r}")
            self.assertEqual(bool(issues or u), expected, f"screening mismatch for {src!r} vs {hyp!r}")

    def test_s06_production_windows_preserve_v2_metadata_for_unchanged_prose(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            source = "Non è necessario restare."
            cfg = {"language": "it", "segment": "adaptive", "target": 100, "max_input": 200, "chars": 1000}
            r = make_plan([("test", "Chapter", source)], cfg, len)[0]
            wav = _tone(d / "raw.wav")
            with patch.object(pipeline, "checkpoint", return_value=(wav, {"sha256": sha(wav), "seconds": 1.0, "flags": []})):
                pipeline.windows(d, {"id": "test", "chunks": [r], "config": cfg}, d / "target")
            w = load_json(d / "target/windows.json")["windows"][0]
            self.assertTrue(bool(w.get("normalizer")))
            self.assertEqual(w.get("spoken_text"), source)
            m = comparisons(w, "È necessario restare.")
            self.assertTrue(suspicion(m, [], source_text=source, default_language="it"))

    def test_a06_a07_a08_a09_proof_receipt_flags_and_span_coverage(self):
        ffmpeg = Path(shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg")
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            p = _tone(d / "raw.wav")
            r = _row("A clear test.")
            ev = fc.RawChunkEvent(1, p, sha(p), r)

            # A06: tampered proof rejected
            proof = fc.build_assembly_proof([ev], d / "a", "none", "en", lambda *_: "A clear test.")
            repl = _tone(d / "repl.wav", 440)
            proof["ordered_chunks"][0].update(output_wav=str(repl), output_sha256=sha(repl), raw_verified=False)
            with self.assertRaises(ValueError):
                fc.assemble_m4b_from_proof(proof, d / "mutated.m4b", ffmpeg)

            # A07: tampered receipt hypothesis with stale clean metrics rejected
            fc.build_assembly_proof([ev], d / "b", "none", "en", lambda *_: "A clear test.")
            ref = fc.reference_digest(r, "en", "raw")
            rp = fc.raw_receipt_path(d / "b/verification", 1, sha(p), ref)
            rec = load_json(rp)
            rec["hypothesis"] = "Completely wrong sentence."
            atomic_json(rp, rec)
            with self.assertRaises(ValueError):
                fc.build_assembly_proof([ev], d / "b", "none", "en", lambda *_: "Completely wrong sentence.")

            # A08: synchronous reconciliation preserves DSP worker acoustic flags
            p2 = _tone(d / "silent.wav", amp=0)
            ev2 = fc.RawChunkEvent(1, p2, sha(p2), _row("A clear test."))

            def dsp_silent(raw, rawsha, dest, pp):
                dp = Path(dest)
                dp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(raw, dp)
                return {"proc_wav": str(dp), "proc_sha256": sha(dp), "flags": ["near_silence"], "dsp_s": 0.1}

            with self.assertRaises(ValueError):
                fc.build_assembly_proof([ev2], d / "c", "permissive_master", "en", lambda *_: "A clear test.", dsp_fn=dsp_silent)

            # A09: gapped IDs [1, 3] rejected without explicit manifest
            e3 = fc.RawChunkEvent(3, ev.wav_path, ev.raw_sha256, r)
            with self.assertRaises(ValueError):
                fc.build_assembly_proof([ev, e3], d / "gap", "none", "en", lambda *_: "A clear test.")

    def test_m01_streaming_assembly_bounded_memory(self):
        ffmpeg = Path(shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg")
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            plong = _tone(d / "long.wav", seconds=20)
            b = sha(plong)
            chunks = [
                {"chunk_id": i + 1, "raw_sha256": b, "output_wav": str(plong), "output_sha256": b, "raw_verified": True, "processed_verified": False}
                for i in range(60)
            ]
            proof = {
                "ordered_chunks": chunks,
                "postprocess": "none",
                "proof_sha256": hashlib.sha256(json.dumps(chunks, sort_keys=True).encode()).hexdigest(),
            }

            def fake_run(args, **kw):
                self.assertEqual(Path(args[args.index("-i") + 1]).stat().st_size, 57_600_000)
                Path(args[-1]).write_bytes(b"test")
                return subprocess.CompletedProcess(args, 0)

            tracemalloc.start()
            with patch.object(fc.subprocess, "run", side_effect=fake_run):
                res = fc.assemble_m4b_from_proof(proof, d / "mock.m4b", ffmpeg)
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            self.assertEqual(res["pcm_bytes"], 57_600_000)
            self.assertLess(peak, 10 * 1024**2)

    def test_c01_real_processpool_no_deadlock_and_finite_timeout(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            wav = _tone(d / "raw.wav")
            # 1. Real ProcessPoolExecutor under queue saturation (1 worker, max_queue_size=1, 5 chunks)
            co = fc.FullConcurrentCoordinator(
                d / "work1", "en", "fixture_passthrough", lambda *_: "A clear test.", dsp_workers=1, max_queue_size=1
            )
            co.start()
            for i in range(1, 6):
                co.submit_raw(fc.RawChunkEvent(i, wav, sha(wav), _row("A clear test.")))
            co.finish_and_join(expected_chunks=5, timeout_s=15.0)
            self.assertEqual(len(co.raw_receipts), 5)
            self.assertEqual(len(co.proc_receipts), 5)
            self.assertFalse(co.fallback_triggered)

            # 2. Stalled DSP worker with 0.2s deadline exits finitely and triggers fallback
            gate = threading.Event()

            def stalled_worker(raw, rawsha, dest, pp):
                gate.wait(5)
                dp = Path(dest)
                dp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(raw, dp)
                return {"proc_wav": str(dp), "proc_sha256": sha(dp), "flags": [], "dsp_s": 0.1}

            co2 = fc.FullConcurrentCoordinator(
                d / "work2", "en", "permissive_master", lambda *_: "A clear test.", dsp_workers=1, max_queue_size=1
            )
            with patch.object(fc, "ProcessPoolExecutor", ThreadPoolExecutor), patch.object(
                fc, "_cpu_acoustic_and_dsp_worker", stalled_worker
            ):
                co2.start()
                for i in range(1, 6):
                    co2.submit_raw(fc.RawChunkEvent(i, wav, sha(wav), _row("A clear test.")))
                t0 = time.monotonic()
                co2.finish_and_join(expected_chunks=5, timeout_s=0.2)
                dt = time.monotonic() - t0
                gate.set()
            self.assertLess(dt, 1.0)
            self.assertTrue(co2.fallback_triggered)


if __name__ == "__main__":
    unittest.main()
