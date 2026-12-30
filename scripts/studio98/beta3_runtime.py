"""Feature-gated Beta 3 production integration helpers (default OFF).

Connects:
  1. Sequential zero-Metal whisper.cpp Core ML/ANE scoring into pipeline.score()
     producing exact Beta 2 matched-whisper.json and per-window receipts.
  2. Generation-fenced FullConcurrentCoordinator into pipeline.execute() so raw ASR,
     CPU DSP, and processed-audio ASR run progressively behind Voxtral GPU synthesis
     while flowing into the UNMODIFIED Beta 2 quality.screening(), Qwen3-ASR, recovery,
     AssemblyProof, book.assemble(), and Store.publish_ready() publication boundary.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import tempfile
import threading
import time

from studio98.concurrent_pipeline import WhisperCppServerClient, can_enable_concurrent_asr
from studio98.full_concurrent_pipeline import (
    FullConcurrentCoordinator,
    RawChunkEvent,
    reference_digest,
    verified_wav_snapshot,
)
from studio98.metrics import rates
from studio98.recognize import comparisons, pcm_key
from studio98.runtime import HOME, ROOT, hardware_capabilities, sample_host
from studio98.text import atomic_json, sha

COREML_REPO_DIR = "ggerganov--whisper.cpp"
COREML_REVISION = "5359861c739e955e79d9a303bcbc70fb988958b1"
COREML_MODEL_FILE = "ggml-large-v3-turbo-q5_0.bin"
COREML_ENCODER_DIR = "ggml-large-v3-turbo-encoder.mlmodelc"


def _studio_home() -> Path:
    env = os.environ.get("STUDIO98_HOME", "").strip()
    return Path(env) if env else HOME


def resolve_whispercpp_coreml(config: dict | None = None) -> tuple[Path | None, Path | None]:
    """Resolve provisioned zero-Metal whisper-server binary and Core ML-paired GGML model path."""
    cfg = config or {}
    home = _studio_home()
    env_bin = os.environ.get("STUDIO98_WHISPERCPP_SERVER", "").strip()
    env_mod = os.environ.get("STUDIO98_WHISPERCPP_MODEL", "").strip()
    candidates_bin = [
        Path(cfg["whispercpp_server"]) if cfg.get("whispercpp_server") else None,
        Path(env_bin) if env_bin else None,
        home / "runtime" / "whispercpp" / "bin" / "whisper-server",
        ROOT / "whispercpp" / "bin" / "whisper-server",
    ]
    candidates_mod = [
        Path(cfg["whispercpp_model"]) if cfg.get("whispercpp_model") else None,
        Path(env_mod) if env_mod else None,
        home / "models" / COREML_REPO_DIR / COREML_REVISION / COREML_MODEL_FILE,
    ]
    server_bin = next((p for p in candidates_bin if p is not None and p.is_file()), None)
    model_path = next(
        (
            p
            for p in candidates_mod
            if p is not None and p.is_file() and (p.parent / COREML_ENCODER_DIR).is_dir()
        ),
        None,
    )
    return server_bin, model_path


def score_windows_with_whispercpp(
    directory: Path,
    win_manifest: dict,
    *,
    server: WhisperCppServerClient | None = None,
    precomputed: dict[tuple[str, str], str] | None = None,
    threads: int = 4,
) -> dict:
    """Score windows.json with resident zero-Metal whisper.cpp Core ML/ANE.

    Writes exact Beta 2 per-window receipts and matched-whisper.json so downstream
    quality.screening(), Qwen3-ASR escalation, recovery, and AssemblyProof work unchanged.
    """
    started = time.monotonic()
    language = win_manifest["language"]
    postprocess_id = win_manifest.get("postprocess", "none") or "none"
    phase = "processed" if postprocess_id != "none" else "raw"
    expected = {"windows_sha256": sha(directory / "windows.json")}
    runtime_meta = {
        "package": "whisper.cpp-coreml-nogpu",
        "options": f"temperature=0,threads={threads},metal=0,coreml=1",
    }

    owned_server = None
    if server is None:
        server_bin, model_path = resolve_whispercpp_coreml(win_manifest.get("config"))
        if server_bin is None or model_path is None:
            raise FileNotFoundError("whisper.cpp Core ML server or model not found")
        owned_server = WhisperCppServerClient(
            server_bin, model_path, threads=threads, log_path=directory / "whispercpp-coreml.log"
        )
        owned_server.start(timeout_s=90.0)
        server = owned_server

    records = []
    known_pcm: dict[str, str] = {}
    cache = precomputed or {}
    precomputed_hits = 0
    fresh_inferences = 0
    try:
        for row in win_manifest["windows"]:
            wav_path = directory / "windows" / row["file"]
            try:
                with verified_wav_snapshot(wav_path, row["sha256"], prefix="studio98-score-") as (snap_path, _, actual_sha):
                    pkey = pcm_key(snap_path)
                    rsha = reference_digest(row, language, phase, postprocess_id)
                    tick = time.monotonic()
                    reused = False
                    if (pkey, rsha) in cache:
                        transcript = cache[(pkey, rsha)]
                        reused = True
                        precomputed_hits += 1
                    elif pkey in known_pcm:
                        transcript = known_pcm[pkey]
                        reused = True
                        precomputed_hits += 1
                    else:
                        transcript = server.transcribe(snap_path, language)
                        fresh_inferences += 1
                        # Fail-closed TOCTOU guard: verify BOTH the immutable snapshot AND the window file!
                        if not snap_path.is_file() or sha(snap_path) != actual_sha:
                            raise ValueError(f"Scoring snapshot mutated during transcription for chunk {row['chapter']}")
                        if not wav_path.is_file() or sha(wav_path) != actual_sha:
                            raise ValueError(f"Scoring window WAV mutated during transcription for chunk {row['chapter']}")
            except ValueError as exc:
                msg = str(exc)
                if msg.startswith("Missing WAV file"):
                    raise ValueError(f"Missing window WAV {row['file']}") from exc
                if msg.startswith("wav_sha_mismatch"):
                    raise ValueError(f"Stale window WAV {row['file']}") from exc
                raise
            known_pcm[pkey] = transcript
            comp = comparisons(row, transcript)
            record = {
                **row,
                "asr_s": 0.0 if reused else round(time.monotonic() - tick, 4),
                "reused_from_wav_sha256": row["sha256"] if reused else None,
                "hypothesis": transcript,
                "word_intervals": [],
                **comp,
            }
            receipt_dir = directory / "matched-whisper-receipts"
            receipt_dir.mkdir(parents=True, exist_ok=True)
            atomic_json(
                receipt_dir / f"{row['chapter']:07d}-{row['sha256'][:16]}.json",
                {"inputs": expected, "measurement": record, "recognizer": runtime_meta},
            )
            records.append(record)
    finally:
        if owned_server is not None:
            owned_server.stop()

    result = {
        **expected,
        "segments": records,
        "totals": rates(records),
        "wall_s": round(time.monotonic() - started, 4),
        "recognizer": runtime_meta,
        "requestedBackend": (win_manifest.get("config") or {}).get("whisper_backend", "whispercpp_coreml"),
        "effectiveBackend": "whispercpp_coreml",
        "precomputedHits": precomputed_hits,
        "freshInferences": fresh_inferences,
    }
    atomic_json(directory / "matched-whisper.json", result)
    return result


class ProductionConcurrentSession:
    """Manages a generation-fenced concurrent ASR + CPU DSP session inside pipeline.execute()."""

    def __init__(self, directory: Path, manifest: dict, postprocess_id: str, *, threads: int = 4, dsp_workers: int = 4):
        self.directory = Path(directory)
        self.manifest = manifest
        self.language = manifest["config"].get("language", "it")
        self.postprocess_id = postprocess_id or "none"
        self.threads = int(threads)
        self.dsp_workers = int(dsp_workers)
        self.server: WhisperCppServerClient | None = None
        self.coord: FullConcurrentCoordinator | None = None
        self.precomputed_raw: dict[tuple[str, str], str] = {}
        self.precomputed_proc: dict[tuple[str, str], str] = {}
        self.active = False
        self.skip_reason = "not_started"
        self._h0 = None
        self._watcher_stop = threading.Event()
        self._watcher_thread: threading.Thread | None = None
        self._watcher_checkpoint_fn = None
        self._submitted_ids: set[int] = set()
        self._submitted_count = 0
        self.synth_started_at: float | None = None
        self.synth_finished_at: float | None = None
        self.first_raw_submitted_at: float | None = None
        self.first_raw_asr_done_at: float | None = None
        self.first_proc_asr_done_at: float | None = None

    def mark_synth_finished(self):
        """Record the exact instant isolated synthesis child returns (before watcher teardown)."""
        if self.synth_finished_at is None:
            self.synth_finished_at = time.monotonic()

    def _sweep_checkpoints(self, checkpoint_fn, *, interruptible: bool, stop_event: threading.Event | None = None):
        stop_ev = stop_event if stop_event is not None else (self._watcher_stop if interruptible else None)
        for row in self.manifest["chunks"]:
            if stop_ev is not None and stop_ev.is_set():
                return
            cid = row["id"]
            if cid in self._submitted_ids:
                continue
            wav_path, rec = checkpoint_fn(self.directory, row, self.manifest["id"])
            if rec is not None:
                if rec.get("attempt") == "deterministic_pause":
                    self._submitted_ids.add(cid)
                    continue
                if self.on_chunk_committed(row, wav_path, rec, stop_event=stop_ev):
                    self._submitted_ids.add(cid)

    def start_checkpoint_watcher(self, checkpoint_fn, poll_interval_s: float = 0.15):
        """Watch durable committed WAV checkpoints produced by isolated_synthesis child workers."""
        if not self.active or self.coord is None:
            return
        self._watcher_checkpoint_fn = checkpoint_fn
        self._watcher_stop.clear()

        def _loop():
            while not self._watcher_stop.is_set() and self.active:
                self._sweep_checkpoints(checkpoint_fn, interruptible=True)
                self._watcher_stop.wait(poll_interval_s)

        self._watcher_thread = threading.Thread(target=_loop, name="studio98-ckpt-watcher", daemon=True)
        self._watcher_thread.start()

    def stop_checkpoint_watcher(self, *, reconcile_remaining: bool = True, reconcile_timeout_s: float = 5.0):
        self._watcher_stop.set()
        if self._watcher_thread is not None:
            self._watcher_thread.join(timeout=5.0)
            if self._watcher_thread.is_alive():
                # Positive ownership guarantee: fail closed and cancel coordinator so the watcher cannot linger.
                if self.coord is not None:
                    self.coord._trigger_fallback("watcher_stop_timeout")
                    self.coord.cancel_event.set()
                self._watcher_thread.join(timeout=2.0)
            if not self._watcher_thread.is_alive():
                self._watcher_thread = None
        # Bounded final synchronous sweep after watcher exits cleanly so no valid checkpoint is dropped
        # while a stalled recognizer cannot block teardown indefinitely.
        if (
            reconcile_remaining
            and self._watcher_thread is None
            and self.active
            and self.coord is not None
            and not self.coord.fallback_triggered
            and not self.coord.cancel_event.is_set()
            and self._watcher_checkpoint_fn is not None
        ):
            reconcile_stop = threading.Event()
            timer = threading.Timer(reconcile_timeout_s, reconcile_stop.set)
            timer.daemon = True
            timer.start()
            try:
                self._sweep_checkpoints(self._watcher_checkpoint_fn, interruptible=True, stop_event=reconcile_stop)
                if reconcile_stop.is_set() and not self.coord.fallback_triggered:
                    self.coord._trigger_fallback("reconcile_timeout")
            finally:
                timer.cancel()

    def try_start(self) -> bool:
        server_bin, model_path = resolve_whispercpp_coreml(self.manifest.get("config"))
        hw = hardware_capabilities()
        host = sample_host()
        ok, reason = can_enable_concurrent_asr(
            ram_gb=hw.get("ramGb", 0.0),
            free_pct=host.get("free_pct", 0),
            vm_pressure_level=host.get("vm_pressure_level", 1),
            worker_available=(server_bin is not None and model_path is not None),
        )
        if not ok:
            self.skip_reason = reason
            self._write_telemetry()
            return False
        self._h0 = host
        self.synth_started_at = time.monotonic()
        self.server = WhisperCppServerClient(
            server_bin, model_path, threads=self.threads, log_path=self.directory / "concurrent-whispercpp.log"
        )
        self.server.start(timeout_s=90.0)

        def _mem_check():
            s = sample_host()
            swap_g = s["swap_mib"] - self._h0["swap_mib"]
            if s["vm_pressure_level"] >= 2:
                return False, f"vm_pressure_{s['vm_pressure_level']}"
            if s["free_pct"] < 15:
                return False, f"low_free_{s['free_pct']}pct"
            if swap_g > 1024.0:
                return False, f"swap_growth_{swap_g:.0f}mib"
            return True, "ok"

        self.coord = FullConcurrentCoordinator(
            self.directory / "concurrent-stage",
            self.language,
            self.postprocess_id,
            self.server.transcribe,
            dsp_workers=self.dsp_workers,
            max_queue_size=4,
            memory_check_fn=_mem_check,
        )
        self.coord.start()
        self.active = True
        self.skip_reason = "active"
        return True

    def on_chunk_committed(self, row: dict, wav_path: Path, raw_rec: dict, *, stop_event: threading.Event | None = None) -> bool:
        if not self.active or self.coord is None:
            return False
        if raw_rec.get("attempt") == "deterministic_pause":
            return True
        if self.first_raw_submitted_at is None:
            self.first_raw_submitted_at = time.monotonic()
        if self.coord.submit_raw(RawChunkEvent(row["id"], wav_path, raw_rec["sha256"], row), stop_event=stop_event):
            self._submitted_count += 1
            return True
        return False

    def _write_telemetry(self):
        coord = self.coord
        first_raw_done = coord.first_raw_asr_done_at if coord is not None else self.first_raw_asr_done_at
        first_proc_done = coord.first_proc_asr_done_at if coord is not None else self.first_proc_asr_done_at
        overlap = (
            first_raw_done is not None
            and self.synth_finished_at is not None
            and first_raw_done < self.synth_finished_at
        )
        proc_overlap = (
            first_proc_done is not None
            and self.synth_finished_at is not None
            and first_proc_done < self.synth_finished_at
        )
        total_chunks = len(self.manifest.get("chunks", []))
        incomplete_reason = None
        if self.skip_reason != "active":
            incomplete_reason = self.skip_reason
        elif coord is not None and coord.fallback_triggered:
            incomplete_reason = coord.fallback_reason or "fallback"
        elif not overlap and total_chunks > 0:
            incomplete_reason = "no_asr_completed_before_synth_exit"
        elif coord is not None and len(coord.raw_receipts) < self._submitted_count:
            incomplete_reason = "partial_raw_completion"
        atomic_json(
            self.directory / "beta3-concurrency-telemetry.json",
            {
                "requestedConcurrency": True,
                "activated": self.skip_reason == "active",
                "activationReason": self.skip_reason,
                "postprocess": self.postprocess_id,
                "dspWorkers": self.dsp_workers,
                "totalChunks": total_chunks,
                "submittedChunks": self._submitted_count,
                "admittedChunks": coord.admitted_chunks if coord is not None else 0,
                "completedRawChunks": len(coord.raw_receipts) if coord is not None else 0,
                "completedProcChunks": len(coord.proc_receipts) if coord is not None else 0,
                "skippedChunks": coord.skipped_chunks if coord is not None else 0,
                "maxInflightBytes": coord.max_inflight_bytes if coord is not None else 0,
                "highWaterInflightBytes": coord.high_water_inflight_bytes if coord is not None else 0,
                "endInflightBytes": coord._inflight_bytes if coord is not None else 0,
                "rawPrecomputedCount": len(self.precomputed_raw),
                "procPrecomputedCount": len(self.precomputed_proc),
                "overlapObserved": overlap,
                "processedOverlapObserved": proc_overlap,
                "incompleteOverlapReason": incomplete_reason,
                "synthStartedAt": self.synth_started_at,
                "synthFinishedAt": self.synth_finished_at,
                "firstRawSubmittedAt": self.first_raw_submitted_at,
                "firstRawAsrDoneAt": first_raw_done,
                "firstProcAsrDoneAt": first_proc_done,
                "fallbackTriggered": bool(coord.fallback_triggered) if coord is not None else False,
                "fallbackReason": coord.fallback_reason if coord is not None else None,
            },
        )

    def finish_and_promote(self, save_processed_fn):
        """Wait finitely for concurrent workers, promote valid processed checkpoints, and collect verified ASR caches."""
        if not self.active or self.coord is None:
            return
        self.mark_synth_finished()
        try:
            expected = self._submitted_count
            self.coord.finish_and_join(expected_chunks=expected, timeout_s=120.0)
            by_id = {r["id"]: r for r in self.manifest["chunks"]}
            # Collect raw ASR hypotheses bound to exact consumed (pcm_key, reference_digest)
            for cid, rec in self.coord.raw_receipts.items():
                row = by_id.get(cid)
                if row is None:
                    continue
                wav_path = self.directory / "wav" / f"{cid:07d}.wav"
                expected_raw_sha = rec.get("raw_sha256")
                if not expected_raw_sha or not wav_path.is_file():
                    continue
                try:
                    with verified_wav_snapshot(wav_path, expected_raw_sha, prefix="studio98-raw-reuse-") as (snap_path, _, _):
                        current_pkey = pcm_key(snap_path)
                except ValueError:
                    continue
                if rec.get("pcm_key") and rec["pcm_key"] != current_pkey:
                    continue
                rsha = reference_digest(row, self.language, "raw", "none")
                if rec.get("reference_sha256") == rsha:
                    self.precomputed_raw[(current_pkey, rsha)] = rec["hypothesis"]
            # Promote valid processed WAVs from immutable verified snapshots & verify exact emitted PCM match
            if self.postprocess_id != "none":
                import soundfile as sf
                for cid, pev in self.coord.proc_events.items():
                    row = by_id.get(cid)
                    if row is None or not pev.proc_wav_path.is_file():
                        continue
                    try:
                        with verified_wav_snapshot(pev.proc_wav_path, pev.proc_sha256, prefix="studio98-promote-") as (snap_path, _, _):
                            consumed_pkey = pcm_key(snap_path)
                            audio, _ = sf.read(str(snap_path), dtype="float32")
                    except ValueError:
                        continue
                    saved_proc = save_processed_fn(
                        self.directory, row, self.manifest["id"], self.postprocess_id, pev.raw_sha256, audio, is_pause=False
                    )
                    prec = self.coord.proc_receipts.get(cid)
                    if prec is not None and prec.get("proc_sha256") == pev.proc_sha256:
                        proc_wav_prod = self.directory / "processed" / self.postprocess_id / f"{cid:07d}.wav"
                        saved_sha = saved_proc.get("sha256") if isinstance(saved_proc, dict) else None
                        if proc_wav_prod.is_file() and saved_sha:
                            try:
                                with verified_wav_snapshot(proc_wav_prod, saved_sha, prefix="studio98-prod-chk-") as (prod_snap, _, _):
                                    prod_pkey = pcm_key(prod_snap)
                            except ValueError:
                                continue
                            # Attach precomputed hypothesis ONLY if emitted production PCM matches exact scored PCM!
                            if prod_pkey == consumed_pkey and (not prec.get("pcm_key") or prec["pcm_key"] == consumed_pkey):
                                rsha_p = reference_digest(row, self.language, "processed", self.postprocess_id)
                                if prec.get("reference_sha256") == rsha_p:
                                    self.precomputed_proc[(prod_pkey, rsha_p)] = prec["hypothesis"]
        finally:
            self._write_telemetry()
            self.active = False

    def close(self):
        self.stop_checkpoint_watcher(reconcile_remaining=False)
        if self.coord is not None and self.active:
            try:
                self.coord.cancel_event.set()
                self.coord.finish_and_join(expected_chunks=len(self._submitted_ids), timeout_s=2.0)
            except Exception:
                pass
            self.active = False
        if self.server is not None:
            self.server.stop()
            self.server = None
