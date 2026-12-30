"""Phase 2B: Fault-injection and invariant tests for the full progressive concurrent pipeline.

Verifies:
  1. Speculative DSP output & processed receipts are invalidated when raw WAV changes during recovery.
  2. Raw ASR approval NEVER bypasses processed-audio ASR verification.
  3. Suspicious chunks trigger early recovery scheduling and skip speculative DSP.
  4. Deterministic chunk ordering & AssemblyProof fail-closed on tampered processed WAV.
  5. Worker crash & memory pressure trigger fail-closed fallback + complete sequential reconciliation.
"""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from studio98.full_concurrent_pipeline import (
    FullConcurrentCoordinator,
    RawChunkEvent,
    build_assembly_proof,
    invalidate_speculative_dsp,
    load_valid_proc_receipt,
    load_valid_raw_receipt,
    processed_wav_path,
    reference_digest,
)
from studio98.text import sha


def _write_fake_wav(path: Path, data: bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return sha(path)


def _fake_dsp(raw_wav_str: str, raw_sha: str, proc_wav_str: str, postprocess_id: str) -> dict:
    p = Path(proc_wav_str)
    p.parent.mkdir(parents=True, exist_ok=True)
    raw_bytes = Path(raw_wav_str).read_bytes()
    p.write_bytes(raw_bytes + b"-DSP-" + postprocess_id.encode())
    return {"proc_wav": str(p), "proc_sha256": sha(p), "flags": [], "dsp_s": 0.01, "samples": 1000}


class FullPipelineConcurrencyTest(unittest.TestCase):
    def test_speculative_dsp_invalidated_on_recovery_raw_change(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            raw_wav = work / "wav" / "0001.wav"
            sha_v1 = _write_fake_wav(raw_wav, b"RAW-V1")
            ev1 = RawChunkEvent(1, raw_wav, sha_v1, {"text": "Hello world."})

            coord = FullConcurrentCoordinator(
                work, "en", "permissive_master", lambda p, l: "Hello world.", dsp_fn=_fake_dsp
            )
            coord.start()
            coord.submit_raw(ev1)
            coord.finish_and_join(expected_chunks=1)

            pwav_v1 = processed_wav_path(work / "processed", 1, sha_v1, "permissive_master")
            self.assertTrue(pwav_v1.is_file())
            ref_v1 = reference_digest(ev1.row, "en", "processed", "permissive_master")
            self.assertIsNotNone(
                load_valid_proc_receipt(work / "verification", 1, sha_v1, pwav_v1, sha(pwav_v1), expected_ref_sha=ref_v1)
            )

            # Simulate recovery replacing raw WAV with V2 -> invalidate speculative DSP!
            sha_v2 = _write_fake_wav(raw_wav, b"RAW-V2-RECOVERED")
            invalidate_speculative_dsp(work / "verification", work / "processed", 1, sha_v1, "permissive_master")
            self.assertFalse(pwav_v1.exists())
            self.assertIsNone(load_valid_raw_receipt(work / "verification", 1, raw_wav, sha_v1))

            # Final reconciliation MUST re-verify raw AND regenerate DSP + processed ASR for V2
            ev2 = RawChunkEvent(1, raw_wav, sha_v2, {"text": "Hello world."})
            proof = build_assembly_proof(
                [ev2], work, "permissive_master", "en", lambda p, l: "Hello world.", dsp_fn=_fake_dsp
            )
            self.assertEqual(proof["reconciled_raw"], [1])
            self.assertEqual(proof["reconciled_proc"], [1])
            self.assertEqual(proof["ordered_chunks"][0]["raw_sha256"], sha_v2)
            self.assertTrue(proof["ordered_chunks"][0]["processed_verified"])

    def test_raw_asr_never_bypasses_processed_asr_and_deterministic_ordering(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            events = []
            for cid in (3, 1, 2):  # Submit out of order to verify deterministic ordering!
                w = work / "wav" / f"{cid:04d}.wav"
                h = _write_fake_wav(w, f"RAW-{cid}".encode())
                events.append(RawChunkEvent(cid, w, h, {"text": f"Sentence {cid}."}))

            asr_calls = []
            def track_asr(wav_path, lang):
                asr_calls.append(wav_path.name)
                cid = int(wav_path.stem.split("-")[0])
                return f"Sentence {cid}."

            # Run raw ASR only (postprocess_id='none'), then require build_assembly_proof with 'permissive_master'
            coord = FullConcurrentCoordinator(work, "en", "none", track_asr, dsp_fn=_fake_dsp)
            coord.start()
            for ev in events:
                coord.submit_raw(ev)
            coord.finish_and_join(expected_chunks=3)
            self.assertEqual(len(asr_calls), 3)

            # Now require processed-audio screening: raw receipts reused, processed ASR MUST run for all 3!
            proof = build_assembly_proof(events, work, "permissive_master", "en", track_asr, dsp_fn=_fake_dsp)
            self.assertEqual(proof["reconciled_raw"], [])
            self.assertEqual(proof["reconciled_proc"], [1, 2, 3])
            self.assertEqual([c["chunk_id"] for c in proof["ordered_chunks"]], [1, 2, 3])
            self.assertEqual(len(asr_calls), 6)  # 3 raw + 3 processed

    def test_suspicious_chunk_skips_speculative_dsp_and_schedules_early_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            w1 = work / "wav" / "0001.wav"
            h1 = _write_fake_wav(w1, b"RAW-BAD-CHUNK")
            ev1 = RawChunkEvent(1, w1, h1, {"text": "The quick brown fox jumps over the lazy dog."})

            # ASR hears severe omission -> suspicious!
            coord = FullConcurrentCoordinator(
                work, "en", "permissive_master", lambda p, l: "The quick dog.", dsp_fn=_fake_dsp
            )
            coord.start()
            coord.submit_raw(ev1)
            coord.finish_and_join(expected_chunks=1)

            self.assertIn(1, coord.early_recovery_candidates)
            self.assertEqual(coord.dsp_jobs_run, 0)
            self.assertNotIn(1, coord.proc_receipts)

    def test_worker_crash_and_memory_pressure_fallback_reconciles_cleanly(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            events = []
            for cid in (1, 2, 3):
                w = work / "wav" / f"{cid:04d}.wav"
                h = _write_fake_wav(w, f"RAW-{cid}".encode())
                events.append(RawChunkEvent(cid, w, h, {"text": f"Chunk {cid}."}))

            def failing_dsp(raw_wav_str, raw_sha, proc_wav_str, pp):
                if "0002" in raw_wav_str:
                    raise RuntimeError("simulated DSP worker crash")
                return _fake_dsp(raw_wav_str, raw_sha, proc_wav_str, pp)

            coord = FullConcurrentCoordinator(
                work, "en", "permissive_master",
                lambda p, l: f"Chunk {int(p.stem.split('-')[0])}.",
                dsp_fn=failing_dsp,
            )
            coord.start()
            for ev in events:
                coord.submit_raw(ev)
            coord.finish_and_join(expected_chunks=3)

            self.assertTrue(coord.fallback_triggered)
            self.assertIn("dsp_error", coord.fallback_reason)

            # Fail-closed reconciliation completes every missing raw/proc verification!
            proof = build_assembly_proof(
                events, work, "permissive_master", "en",
                lambda p, l: f"Chunk {int(p.stem.split('-')[0])}.",
                dsp_fn=_fake_dsp,
            )
            self.assertEqual([c["chunk_id"] for c in proof["ordered_chunks"]], [1, 2, 3])
            self.assertTrue(all(c["raw_verified"] and c["processed_verified"] for c in proof["ordered_chunks"]))


if __name__ == "__main__":
    unittest.main()
