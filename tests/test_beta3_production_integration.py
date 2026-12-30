"""Production integration & fallback quiescence tests for Beta 3 feature-gated pipeline."""
import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from studio98 import beta3_runtime as b3
from studio98 import full_concurrent_pipeline as fc
from studio98 import pipeline
from studio98.book import make_plan
from studio98.quality import suspicion
from studio98.text import load_json, sha


def _tone(path: Path, hz=330, seconds=1) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        w.writeframes(
            b"".join(struct.pack("<h", int(10000 * math.sin(2 * math.pi * hz * i / 24000))) for i in range(24000)) * seconds
        )
    return path


class _FakeWhisperServer:
    def __init__(self, responses: dict[str, str]):
        self.responses = responses
        self.calls = 0

    def transcribe(self, wav_path: Path, language: str) -> str:
        self.calls += 1
        return self.responses.get(wav_path.name, "La parte di testo resta.")


class Beta3ProductionIntegrationTest(unittest.TestCase):
    def test_feature_gated_coreml_score_produces_beta2_matched_whisper_and_semantic_guard(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            cfg = {
                "language": "it",
                "segment": "adaptive",
                "target": 100,
                "max_input": 200,
                "chars": 1000,
                "whisper_backend": "whispercpp_coreml",
            }
            rows = make_plan([("test", "Cap 1", "Non è necessario restare.")], cfg, len)
            wav = _tone(d / "raw.wav")
            with patch.object(pipeline, "checkpoint", return_value=(wav, {"sha256": sha(wav), "seconds": 1.0, "flags": []})):
                pipeline.windows(d, {"id": "job1", "chunks": rows, "config": cfg}, d / "verification")

            fake_srv = _FakeWhisperServer({})
            fake_srv.transcribe = lambda p, l: "È necessario restare."
            res = pipeline.score(None, "job1", d / "verification", whispercpp_server=fake_srv)
            self.assertTrue((d / "verification" / "matched-whisper.json").is_file())
            seg = res["segments"][0]
            self.assertTrue(seg["source_guard"]["negation_mismatch"])
            self.assertTrue(suspicion(seg, [], source_text="Non è necessario restare.", default_language="it"))

    def test_8gb_hardware_gate_keeps_concurrent_session_disabled(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            manifest = {"id": "j8", "config": {"language": "it", "beta3_concurrent_pipeline": True}, "chunks": []}
            sess = b3.ProductionConcurrentSession(d, manifest, "none")
            with patch.object(b3, "hardware_capabilities", return_value={"ramGb": 8.0}), patch.object(
                b3, "sample_host", return_value={"free_pct": 50, "vm_pressure_level": 1, "swap_mib": 0.0}
            ), patch.object(b3, "resolve_whispercpp_coreml", return_value=(Path("/bin/sh"), Path("/bin/sh"))):
                started = sess.try_start()
            self.assertFalse(started)
            self.assertIn("insufficient_ram", sess.skip_reason)

    def test_generation_fencing_and_global_inflight_bytes_tracking(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            wav = _tone(d / "raw.wav")
            c_row = {"text": "A clear test.", "spoken_text": "A clear test."}
            co = fc.FullConcurrentCoordinator(
                d / "work", "en", "fixture_passthrough", lambda *_: "A clear test.",
                dsp_workers=1, max_queue_size=2, max_inflight_bytes=2 * 1024 * 1024,
            )
            co.start()
            co.submit_raw(fc.RawChunkEvent(1, wav, sha(wav), c_row))
            co.finish_and_join(expected_chunks=1, timeout_s=10.0)
            self.assertGreater(co.high_water_inflight_bytes, 0)
            self.assertEqual(len(co.proc_receipts), 1)
            # Staging directory must be cleaned up after finish
            gen_dir = co.proc_dir / "fixture_passthrough" / f".gen-{co.generation_id}"
            self.assertFalse(gen_dir.exists())

    def test_e01_default_isolated_synthesis_activates_and_closes_on_error(self):
        from studio98.cli import dispatch
        from studio98.profiles import digest
        from studio98.store import Store
        from studio98.voxtral import REVISION
        ready = {
            "ready": True, "state": "ready", "conversionEnabled": True,
            "selectedQuantization": "6bit", "lowMemoryProfile": False,
            "dependenciesReady": True, "selectedWeightsReady": True, "missingComponents": [],
        }
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            store = Store(d / "store")
            data = b"Capitolo 1\n\nLa parte di testo resta."
            with patch("studio98.provisioning.assess_host_readiness", return_value=ready):
                dispatch(
                    store,
                    {"op": "upload", "name": "book.txt", "language": "it", "author": "Test", "size": len(data), "start": True},
                    data,
                    activate=lambda _: None,
                )
            claimed = store.claim()
            claimed["profile"]["settings"] = {
                **claimed["profile"]["settings"],
                "whisper_backend": "whispercpp_coreml",
                "beta3_concurrent_pipeline": True,
            }
            claimed["profile"]["fingerprint"] = digest({k: v for k, v in claimed["profile"].items() if k != "fingerprint"})

            events = []

            class FakeSession:
                def __init__(self, directory, manifest, postprocess_id, **kw):
                    events.append("init")
                    self.active = False
                    self.server = None
                    self.precomputed_raw = {}
                    self.precomputed_proc = {}

                def try_start(self):
                    events.append("try_start")
                    self.active = True
                    return True

                def start_checkpoint_watcher(self, fn):
                    events.append("watcher_start")

                def mark_synth_finished(self):
                    events.append("mark_synth_finished")

                def stop_checkpoint_watcher(self):
                    events.append("watcher_stop")

                def finish_and_promote(self, fn):
                    events.append("finish")

                def close(self):
                    events.append("close")

            def failing_runner(*args, **kwargs):
                raise RuntimeError("synthetic child failure")

            kw = pipeline.isolated_synthesis.__kwdefaults__
            with patch.object(b3, "ProductionConcurrentSession", FakeSession), patch.dict(
                kw, {"stage_runner": failing_runner}
            ), patch.object(pipeline, "python", return_value=Path(sys.executable)):
                with self.assertRaises(RuntimeError):
                    pipeline.execute(
                        store,
                        claimed,
                        counter=lambda _: len,
                        identify=lambda _: {
                            "engine": "voxtral-tts-mlx",
                            "repo": "mlx-community/Voxtral-4B-TTS-2603-mlx-6bit",
                            "revision": REVISION,
                        },
                    )
            self.assertEqual(events, ["init", "try_start", "watcher_start", "mark_synth_finished", "watcher_stop", "close"])

    def test_e02_unchanged_prose_reuses_precomputed_asr_with_zero_fresh_calls(self):
        from studio98.recognize import pcm_key
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            cfg = {
                "language": "it",
                "segment": "adaptive",
                "target": 100,
                "max_input": 200,
                "chars": 1000,
                "whisper_backend": "whispercpp_coreml",
            }
            source = "La parte di testo resta."
            row = make_plan([("test", "Cap 1", source)], cfg, len)[0]
            wav = _tone(d / "raw.wav", 330)
            with patch.object(pipeline, "checkpoint", return_value=(wav, {"sha256": sha(wav), "seconds": 1.0, "flags": []})):
                pipeline.windows(d, {"id": "job2", "chunks": [row], "config": cfg}, d / "verification")
            key = (pcm_key(wav), fc.reference_digest(row, "it", "raw", "none"))
            srv = _FakeWhisperServer({})
            res = pipeline.score(None, "job2", d / "verification", whispercpp_server=srv, precomputed_asr={key: source})
            self.assertEqual(srv.calls, 0)
            self.assertEqual(res["precomputedHits"], 1)
            self.assertEqual(res["freshInferences"], 0)

    def test_e03_missing_coreml_backend_fails_closed_without_silent_mlx_fallback(self):
        from studio98.store import StudioError
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            cfg = {
                "language": "it",
                "segment": "adaptive",
                "target": 100,
                "max_input": 200,
                "chars": 1000,
                "whisper_backend": "whispercpp_coreml",
            }
            row = make_plan([("test", "Cap 1", "La parte di testo resta.")], cfg, len)[0]
            wav = _tone(d / "raw.wav", 330)
            with patch.object(pipeline, "checkpoint", return_value=(wav, {"sha256": sha(wav), "seconds": 1.0, "flags": []})):
                pipeline.windows(d, {"id": "job3", "chunks": [row], "config": cfg}, d / "verification")
            stage_calls = []
            with patch.object(b3, "resolve_whispercpp_coreml", return_value=(None, None)):
                with self.assertRaises(StudioError) as ctx:
                    pipeline.score(None, "job3", d / "verification", stage_runner=lambda *a, **kw: stage_calls.append(a))
            self.assertEqual(ctx.exception.code, "recognizer_unavailable")
            self.assertEqual(stage_calls, [])

    def test_e04_scoring_snapshot_rejects_racing_wav_mutation(self):
        import shutil
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            cfg = {
                "language": "it",
                "segment": "adaptive",
                "target": 100,
                "max_input": 200,
                "chars": 1000,
                "whisper_backend": "whispercpp_coreml",
            }
            source = "La parte di testo resta."
            row = make_plan([("test", "Cap 1", source)], cfg, len)[0]
            wav = _tone(d / "raw.wav", 330)
            replacement = _tone(d / "replacement.wav", 440)
            with patch.object(pipeline, "checkpoint", return_value=(wav, {"sha256": sha(wav), "seconds": 1.0, "flags": []})):
                pipeline.windows(d, {"id": "job4", "chunks": [row], "config": cfg}, d / "verification")

            class RacingServer:
                def transcribe(self, path, lang):
                    shutil.copyfile(replacement, path)
                    return source

            with self.assertRaises(ValueError):
                pipeline.score(None, "job4", d / "verification", whispercpp_server=RacingServer())
            self.assertFalse((d / "verification" / "matched-whisper.json").exists())

    def test_l01_sustained_watcher_exceeds_2x_inflight_cap_and_drains_to_zero(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            cfg = {"language": "en", "segment": "adaptive", "target": 100, "max_input": 200, "chars": 1000}
            chunks = [
                {"id": i, "chapter": i, "text": "A clear test.", "spoken_text": "A clear test."}
                for i in range(1, 7)
            ]
            manifest = {"id": "sustained-job", "config": cfg, "chunks": chunks}
            wav_records = {}
            for row in chunks:
                p = _tone(d / "wav" / f"{row['id']:07d}.wav", 330, seconds=12)  # ~576 KB each -> 3.45 MB total (>3x 1 MiB cap)
                wav_records[row["id"]] = (p, {"sha256": sha(p), "seconds": 12.0, "flags": []})

            ses = b3.ProductionConcurrentSession(d, manifest, "fixture_passthrough", dsp_workers=1)
            ses.coord = fc.FullConcurrentCoordinator(
                d / "concurrent-stage", "en", "fixture_passthrough", lambda *_: "A clear test.",
                dsp_workers=1, max_queue_size=2, max_inflight_bytes=1024 * 1024,
            )
            ses.active = True
            ses.skip_reason = "active"
            ses.synth_started_at = 0.0
            ses.coord.start()
            ses.start_checkpoint_watcher(lambda _dir, r, _mid: wav_records[r["id"]], poll_interval_s=0.02)
            try:
                import time
                deadline = time.monotonic() + 15.0
                while len(ses.coord.proc_receipts) < 6 and time.monotonic() < deadline:
                    time.sleep(0.05)
            finally:
                ses.mark_synth_finished()
                ses.stop_checkpoint_watcher()
                ses.finish_and_promote(lambda *a, **kw: {"sha256": None})
                ses.close()

            self.assertIsNone(ses._watcher_thread)
            self.assertEqual(len(ses.coord.raw_receipts), 6)
            self.assertEqual(len(ses.coord.proc_receipts), 6)
            self.assertEqual(ses.coord._inflight_bytes, 0)
            self.assertLessEqual(ses.coord.high_water_inflight_bytes, 1024 * 1024)
            tel = load_json(d / "beta3-concurrency-telemetry.json")
            self.assertEqual(tel["admittedChunks"], 6)
            self.assertEqual(tel["completedRawChunks"], 6)
            self.assertEqual(tel["completedProcChunks"], 6)
            self.assertEqual(tel["endInflightBytes"], 0)

    def test_l01_watcher_stop_interrupts_blocked_admission_cleanly(self):
        import threading
        import time
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            cfg = {"language": "en"}
            chunks = [{"id": i, "chapter": i, "text": "A clear test.", "spoken_text": "A clear test."} for i in (1, 2)]
            manifest = {"id": "cancel-job", "config": cfg, "chunks": chunks}
            wav_records = {}
            for row in chunks:
                p = _tone(d / "wav" / f"{row['id']:07d}.wav", 330, seconds=12)
                wav_records[row["id"]] = (p, {"sha256": sha(p), "seconds": 12.0, "flags": []})
            gate = threading.Event()

            def blocked_asr(_p, _l):
                gate.wait(timeout=5.0)
                return "A clear test."

            ses = b3.ProductionConcurrentSession(d, manifest, "none")
            ses.coord = fc.FullConcurrentCoordinator(
                d / "concurrent-stage", "en", "none", blocked_asr,
                dsp_workers=1, max_queue_size=1, max_inflight_bytes=1024 * 1024,
            )
            ses.active = True
            ses.skip_reason = "active"
            ses.coord.start()
            ses.start_checkpoint_watcher(lambda _dir, r, _mid: wav_records[r["id"]], poll_interval_s=0.02)
            time.sleep(0.15)
            t0 = time.monotonic()
            gate.set()
            ses.close()
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 3.0)
            self.assertIsNone(ses._watcher_thread)
            self.assertEqual(ses.coord._inflight_bytes, 0)

    def test_e04p_progressive_raw_dsp_and_promotion_reject_wrong_pcm_binding(self):
        import soundfile as sf
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            cfg = {
                "language": "it",
                "segment": "adaptive",
                "target": 100,
                "max_input": 200,
                "chars": 1000,
                "whisper_backend": "whispercpp_coreml",
            }
            source = "La parte di testo resta."
            row = make_plan([("test", "Cap 1", source)], cfg, len)[0]
            manifest = {"id": "job-e04p", "config": cfg, "chunks": [row]}
            original = _tone(d / "wav" / f"{row['id']:07d}.wav", 330)
            replacement = _tone(d / "replacement.wav", 440)
            old_bytes = original.read_bytes()
            old_sha = sha(original)
            observed = []

            def racing_asr(p, _lang):
                original.write_bytes(replacement.read_bytes())
                try:
                    observed.append(sha(Path(p)))
                    return source if observed[-1] == old_sha else "WRONG"
                finally:
                    original.write_bytes(old_bytes)

            # Promotion callback writes 440 Hz instead of the scored 330 Hz -> cache MUST NOT attach!
            def tampered_save_processed(directory, _row, _mid, pp_id, _rsha, _audio, is_pause=False):
                out_p = directory / "processed" / pp_id / f"{_row['id']:07d}.wav"
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_bytes(replacement.read_bytes())
                return {"sha256": sha(out_p)}

            ses = b3.ProductionConcurrentSession(d, manifest, "fixture_passthrough", dsp_workers=1)
            ses.coord = fc.FullConcurrentCoordinator(d / "concurrent-stage", "it", "fixture_passthrough", racing_asr, dsp_workers=1)
            ses.active = True
            ses.skip_reason = "active"
            ses.coord.start()
            ses.on_chunk_committed(row, original, {"sha256": old_sha})
            ses.finish_and_promote(tampered_save_processed)
            ses.close()

            self.assertEqual(observed[0], old_sha)
            self.assertEqual(len(ses.precomputed_raw), 1)
            self.assertEqual(len(ses.precomputed_proc), 0)
            # Also verify DSP worker alone resists replace-read-restore
            dsp_dest = d / "dsp-out.wav"
            real_read = sf.read

            def racing_read(p, *a, **kw):
                original.write_bytes(replacement.read_bytes())
                try:
                    return real_read(p, *a, **kw)
                finally:
                    original.write_bytes(old_bytes)

            with patch.object(sf, "read", side_effect=racing_read):
                res = fc._cpu_acoustic_and_dsp_worker(str(original), old_sha, str(dsp_dest), "fixture_passthrough")
            self.assertEqual(res["proc_sha256"], old_sha)

    def test_l01_queue_full_stop_event_interrupts_and_releases_reservation(self):
        import threading
        import time
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            wav = _tone(d / "fixture.wav", 330, seconds=1)
            digest = sha(wav)
            gate = threading.Event()
            entered = threading.Event()
            stop = threading.Event()

            def blocked(*_):
                entered.set()
                gate.wait(8)
                return "A clear test."

            co = fc.FullConcurrentCoordinator(d / "work", "en", "none", blocked, max_queue_size=1)
            row = {"text": "A clear test.", "spoken_text": "A clear test."}
            co.start()
            try:
                self.assertTrue(co.submit_raw(fc.RawChunkEvent(1, wav, digest, row)))
                self.assertTrue(entered.wait(2))
                self.assertTrue(co.submit_raw(fc.RawChunkEvent(2, wav, digest, row)))
                self.assertTrue(co.submit_raw(fc.RawChunkEvent(3, wav, digest, row)))
                self.assertTrue(co._asr_q.full())
                before_bytes = co._inflight_bytes
                result = []
                th = threading.Thread(
                    target=lambda: result.append(co.submit_raw(fc.RawChunkEvent(4, wav, digest, row), stop_event=stop)),
                    daemon=True,
                )
                th.start()
                deadline = time.monotonic() + 2.0
                while co.admitted_chunks < 4 and time.monotonic() < deadline:
                    time.sleep(0.01)
                stop.set()
                th.join(timeout=0.8)
                self.assertFalse(th.is_alive())
                self.assertEqual(result, [False])
                self.assertEqual(co._inflight_bytes, before_bytes)
            finally:
                co.cancel_event.set()
                gate.set()
                co.finish_and_join(expected_chunks=4, timeout_s=2)

    def test_default_profile_selects_mode_c_with_explicit_mlx_fallback_and_concurrency_off(self):
        from studio98.profiles import profile
        from studio98.text import atomic_json
        p6 = profile("it", quantization="6bit")
        self.assertEqual(p6["settings"].get("whisper_backend"), "whispercpp_coreml")
        self.assertTrue(p6["settings"].get("allow_backend_fallback"))
        self.assertFalse(p6["settings"].get("beta3_concurrent_pipeline", False))
        p4 = profile("it", quantization="4bit", low_memory=True)
        self.assertNotEqual(p4["settings"].get("whisper_backend"), "whispercpp_coreml")

        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            cfg = {
                "language": "it",
                "segment": "adaptive",
                "target": 100,
                "max_input": 200,
                "chars": 1000,
                "whisper_backend": "whispercpp_coreml",
                "allow_backend_fallback": True,
            }
            row = make_plan([("test", "Cap 1", "La parte di testo resta.")], cfg, len)[0]
            wav = _tone(d / "raw.wav", 330)
            with patch.object(pipeline, "checkpoint", return_value=(wav, {"sha256": sha(wav), "seconds": 1.0, "flags": []})):
                pipeline.windows(d, {"id": "job-fb", "chunks": [row], "config": cfg}, d / "verification")
            target = d / "verification"

            def fake_stage(store, ident, command, log, *a, **kw):
                atomic_json(target / "matched-whisper.json", {"segments": [], "recognizer": {"package": "mlx-whisper"}})

            with patch.object(b3, "resolve_whispercpp_coreml", return_value=(None, None)), patch.object(
                pipeline, "python", return_value=Path("/fixture/mlx-whisper-python")
            ):
                res = pipeline.score(None, "job-fb", target, stage_runner=fake_stage)
            self.assertEqual(res["requestedBackend"], "whispercpp_coreml")
            self.assertEqual(res["effectiveBackend"], "mlx-whisper")
            self.assertEqual(res["fallback"]["reason"], "coreml_runtime_or_model_unavailable")


if __name__ == "__main__":
    unittest.main()
