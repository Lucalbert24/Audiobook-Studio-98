"""Experiment B4: Reliability invariant tests for the concurrent TTS-ASR prototype.

Tests:
  1. Hardware & memory safety gate (8 GB MacBook Air declined; 16 GB healthy eligible).
  2. Atomic checkpoint & exact SHA-256 waveform binding (stale receipts & modified WAVs rejected).
  3. Duplicate queue events skipped without duplicate inference.
  4. Worker crash mid-stream triggers fail-closed fallback + sequential reconciliation.
  5. Memory pressure mid-stream triggers fail-closed fallback + sequential reconciliation.
  6. Interruption/cancellation during synthesis or ASR stops cleanly and resumes from valid receipts.
  7. Mid-inference WAV mutation is rejected and never bound to a verification receipt.
"""
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from studio98.concurrent_pipeline import (
    ChunkWorkItem,
    ConcurrentVerificationCoordinator,
    can_enable_concurrent_asr,
    load_valid_receipt,
    reconcile_verification,
)
from studio98.text import sha


def _make_wav(directory: Path, cid: int, payload: bytes) -> tuple[Path, str]:
    p = directory / f"{cid:04d}.wav"
    p.write_bytes(payload)
    return p, sha(p)


class ConcurrentReliabilityInvariantsTest(unittest.TestCase):
    def test_hardware_and_memory_gate(self):
        ok8, r8 = can_enable_concurrent_asr(ram_gb=8.0, free_pct=45, vm_pressure_level=1)
        self.assertFalse(ok8)
        self.assertIn("insufficient_ram", r8)

        ok16, r16 = can_enable_concurrent_asr(ram_gb=16.0, free_pct=40, vm_pressure_level=1)
        self.assertTrue(ok16)
        self.assertEqual(r16, "eligible")

        ok_warn, r_warn = can_enable_concurrent_asr(ram_gb=16.0, free_pct=40, vm_pressure_level=2)
        self.assertFalse(ok_warn)
        self.assertIn("vm_pressure", r_warn)

        ok_low, r_low = can_enable_concurrent_asr(ram_gb=16.0, free_pct=12, vm_pressure_level=1)
        self.assertFalse(ok_low)
        self.assertIn("low_free_memory", r_low)

    def test_duplicate_events_deduplicated_and_receipts_bound_to_sha(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            vdir = root / "verification"
            calls = []

            def fake_asr(wav_path, lang):
                calls.append(wav_path.name)
                return "La parte di testo resta."

            coord = ConcurrentVerificationCoordinator(vdir, "it", fake_asr, max_queue_size=2)
            coord.start()
            wav1, sha1 = _make_wav(root, 1, b"RIFF-chunk-1-v1")
            item = ChunkWorkItem(1, wav1, sha1, {"text": "La parte di testo resta."})
            self.assertTrue(coord.submit(item))
            self.assertFalse(coord.submit(item))  # duplicate skipped
            coord.finish_and_join()

            self.assertEqual(coord.duplicate_events_skipped, 1)
            self.assertEqual(coord.inferences_run, 1)
            self.assertEqual(len(calls), 1)
            self.assertIsNotNone(load_valid_receipt(vdir, 1, wav1, sha1))

            # Modify WAV on disk -> old receipt MUST NOT validate!
            wav1.write_bytes(b"RIFF-chunk-1-MUTATED")
            self.assertIsNone(load_valid_receipt(vdir, 1, wav1, sha1))
            new_sha = sha(wav1)
            self.assertIsNone(load_valid_receipt(vdir, 1, wav1, new_sha))

    def test_mid_inference_wav_mutation_never_binds_receipt(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            vdir = root / "verification"
            wav1, sha1 = _make_wav(root, 1, b"RIFF-original")

            def mutating_asr(wav_path, lang):
                # Simulate external/recovery overwrite of WAV while ASR is mid-flight
                wav_path.write_bytes(b"RIFF-replaced-mid-asr")
                return "La parte di testo resta."

            coord = ConcurrentVerificationCoordinator(vdir, "it", mutating_asr)
            coord.start()
            coord.submit(ChunkWorkItem(1, wav1, sha1, {"text": "La parte di testo resta."}))
            coord.finish_and_join()

            self.assertEqual(coord.stale_events_rejected, 1)
            self.assertNotIn(1, coord.receipts)
            self.assertIsNone(load_valid_receipt(vdir, 1, wav1, sha1))

    def test_worker_crash_triggers_fallback_and_sequential_reconciliation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            vdir = root / "verification"
            items = []
            for i in range(1, 5):
                w, h = _make_wav(root, i, f"RIFF-chunk-{i}".encode())
                items.append(ChunkWorkItem(i, w, h, {"text": f"Chunk {i} text."}))

            def crashing_asr(wav_path, lang):
                if "0002" in wav_path.name:
                    raise RuntimeError("simulated whisper-server segfault")
                return f"Chunk {int(wav_path.stem)} text."

            coord = ConcurrentVerificationCoordinator(vdir, "en", crashing_asr)
            coord.start()
            for it in items:
                coord.submit(it)
                time.sleep(0.02)
            coord.finish_and_join()

            self.assertTrue(coord.fallback_triggered)
            self.assertIn("worker_error", coord.fallback_reason)

            # Final reconciliation must sequentially verify all missing chunks
            seq_calls = []
            def seq_asr(wav_path, lang):
                seq_calls.append(wav_path.name)
                return f"Chunk {int(wav_path.stem)} text."

            verified, reconciled = reconcile_verification(items, vdir, "en", seq_asr)
            self.assertEqual(set(verified.keys()), {1, 2, 3, 4})
            self.assertIn(2, reconciled)
            self.assertGreaterEqual(len(seq_calls), 1)

    def test_memory_pressure_fallback_and_cancellation_resume(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            vdir = root / "verification"
            items = []
            for i in range(1, 5):
                w, h = _make_wav(root, i, f"RIFF-mem-{i}".encode())
                items.append(ChunkWorkItem(i, w, h, {"text": f"Sentence {i}."}))

            checks = {"n": 0}
            def mem_guard():
                checks["n"] += 1
                if checks["n"] >= 2:
                    return False, "low_free_memory_11pct"
                return True, "ok"

            coord = ConcurrentVerificationCoordinator(
                vdir, "en", lambda p, l: f"Sentence {int(p.stem)}.", memory_check_fn=mem_guard
            )
            coord.start()
            for it in items:
                coord.submit(it)
                time.sleep(0.02)
            coord.finish_and_join()

            self.assertTrue(coord.fallback_triggered)
            self.assertEqual(coord.fallback_reason, "low_free_memory_11pct")

            # Resume via reconciliation: chunk 1 receipt is reused; remaining verified sequentially
            reconciled_calls = []
            verified, reconciled = reconcile_verification(
                items, vdir, "en", lambda p, l: (reconciled_calls.append(p.name) or f"Sentence {int(p.stem)}.")
            )
            self.assertEqual(set(verified.keys()), {1, 2, 3, 4})
            self.assertNotIn(1, reconciled)
            self.assertEqual(set(reconciled), {2, 3, 4})

    def test_cancellation_stops_consumer_cleanly(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            vdir = root / "verification"
            cancel = threading.Event()
            wav1, sha1 = _make_wav(root, 1, b"RIFF-cancel-1")
            cancel.set()
            coord = ConcurrentVerificationCoordinator(vdir, "en", lambda p, l: "text", cancel_event=cancel)
            coord.start()
            self.assertFalse(coord.submit(ChunkWorkItem(1, wav1, sha1, {"text": "text"})))
            coord.finish_and_join()
            self.assertEqual(coord.inferences_run, 0)


if __name__ == "__main__":
    unittest.main()
