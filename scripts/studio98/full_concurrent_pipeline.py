"""Phase 2: Full progressive bounded concurrent pipeline (Voxtral GPU + Core ML/ANE ASR + CPU DSP pool).

Stages:
  1. Voxtral GPU synthesis (exclusive mlx_lease) -> atomic raw WAV + SHA-256.
  2. Resident zero-Metal Whisper Core ML/ANE raw-audio verification (bounded queue).
  3. CPU acoustic analysis (waveform/flags) + CPU DSP post-processing (configurable ProcessPoolExecutor 1..6).
  4. Async SHA-256 & atomic processed WAV write.
  5. Processed-audio ASR verification (separate receipt bound to (raw_sha256, proc_sha256);
     raw ASR approval NEVER substitutes for processed-audio approval).
  6. Early recovery candidate scheduling (suspicious chunks skip speculative DSP;
     if raw audio changes during recovery, any speculative DSP/processed receipts are invalidated).
  7. Final deterministic chunk-order reconciliation, AssemblyProof construction, and M4B publication.
"""
from collections import deque
from concurrent.futures import Future, ProcessPoolExecutor
import contextlib
from dataclasses import dataclass
import hashlib
import io
import json
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import wave

from studio98.quality import suspicion
from studio98.recognize import comparisons, pcm_key
from studio98.text import atomic_json, load_json, sha


@contextlib.contextmanager
def verified_wav_snapshot(source_path: Path, expected_sha: str, *, prefix: str = "studio98-snap-"):
    """Read source_path once, verify SHA-256 of the exact bytes, and yield a private immutable snapshot.

    The private TemporaryDirectory snapshot is disposed of immediately on exit.
    """
    src = Path(source_path)
    if not src.is_file():
        raise ValueError(f"Missing WAV file {src.name}")
    raw_bytes = src.read_bytes()
    actual_sha = hashlib.sha256(raw_bytes).hexdigest()
    if actual_sha != expected_sha:
        raise ValueError(f"wav_sha_mismatch:{actual_sha}!={expected_sha}")
    with tempfile.TemporaryDirectory(prefix=prefix) as snap_dir_str:
        snap_path = Path(snap_dir_str) / src.name
        snap_path.write_bytes(raw_bytes)
        yield snap_path, raw_bytes, actual_sha


@dataclass(frozen=True)
class RawChunkEvent:
    chunk_id: int
    wav_path: Path
    raw_sha256: str
    row: dict


@dataclass(frozen=True)
class ProcessedChunkEvent:
    chunk_id: int
    raw_sha256: str
    proc_wav_path: Path
    proc_sha256: str
    acoustic_flags: list[str]
    dsp_s: float
    row: dict


def reference_digest(row: dict, language: str, phase: str, postprocess_id: str = "none") -> str:
    """Bind receipt identity to canonical source+spoken reference, normalizer fingerprint, language, phase, policy, and DSP."""
    norm = row.get("normalizer") or {}
    canonical_text = row.get("text", "")
    effective_spoken = row.get("spoken_text") or canonical_text
    payload = {
        "text": canonical_text,
        "spoken_text": effective_spoken,
        "normalizer_version": norm.get("version", ""),
        "normalizer_fp": norm.get("fingerprint", ""),
        "language": language,
        "phase": phase,
        "postprocess_id": postprocess_id or "none",
        "quality_policy": "beta3-semantic-v1",
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _receipt_metrics_consistent(rec: dict, row: dict | None) -> bool:
    """Revalidate stored receipt metrics against its stored hypothesis under current policy."""
    if row is None:
        return True
    fresh = comparisons(row, rec["hypothesis"])
    for key in ("insertions", "deletions", "substitutions", "multiword_deletions", "repeated_trigrams"):
        if rec.get(key) != fresh.get(key):
            return False
    if rec.get("source_guard") != fresh.get("source_guard"):
        return False
    return True


def raw_receipt_path(ver_dir: Path, chunk_id: int, raw_sha: str, ref_sha: str = "") -> Path:
    suffix = f"-{ref_sha[:12]}" if ref_sha else ""
    return ver_dir / "raw-receipts" / f"{chunk_id:07d}-{raw_sha[:16]}{suffix}.json"


def proc_receipt_path(ver_dir: Path, chunk_id: int, raw_sha: str, proc_sha: str, ref_sha: str = "") -> Path:
    suffix = f"-{ref_sha[:12]}" if ref_sha else ""
    return ver_dir / "proc-receipts" / f"{chunk_id:07d}-{raw_sha[:12]}-{proc_sha[:12]}{suffix}.json"


def processed_wav_path(proc_dir: Path, chunk_id: int, raw_sha: str, postprocess_id: str) -> Path:
    return proc_dir / postprocess_id / f"{chunk_id:07d}-{raw_sha[:16]}.wav"


def load_valid_raw_receipt(
    ver_dir: Path,
    chunk_id: int,
    wav_path: Path,
    expected_raw_sha: str,
    *,
    expected_ref_sha: str | None = None,
    row: dict | None = None,
) -> dict | None:
    if not wav_path.is_file() or sha(wav_path) != expected_raw_sha:
        return None
    rp = raw_receipt_path(ver_dir, chunk_id, expected_raw_sha, expected_ref_sha or "")
    if not rp.is_file():
        return None
    try:
        d = load_json(rp)
        if (
            d.get("chunk_id") == chunk_id
            and d.get("raw_sha256") == expected_raw_sha
            and d.get("phase") == "raw"
            and isinstance(d.get("hypothesis"), str)
            and (expected_ref_sha is None or d.get("reference_sha256") == expected_ref_sha)
            and _receipt_metrics_consistent(d, row)
        ):
            return d
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def load_valid_proc_receipt(
    ver_dir: Path,
    chunk_id: int,
    raw_sha: str,
    proc_wav: Path,
    expected_proc_sha: str,
    *,
    expected_ref_sha: str | None = None,
    row: dict | None = None,
) -> dict | None:
    """Processed-audio receipt MUST bind current raw_sha256, proc_sha256, reference_sha256, and valid metrics."""
    if not proc_wav.is_file() or sha(proc_wav) != expected_proc_sha:
        return None
    rp = proc_receipt_path(ver_dir, chunk_id, raw_sha, expected_proc_sha, expected_ref_sha or "")
    if not rp.is_file():
        return None
    try:
        d = load_json(rp)
        if (
            d.get("chunk_id") == chunk_id
            and d.get("raw_sha256") == raw_sha
            and d.get("proc_sha256") == expected_proc_sha
            and d.get("phase") == "processed"
            and isinstance(d.get("hypothesis"), str)
            and (expected_ref_sha is None or d.get("reference_sha256") == expected_ref_sha)
            and _receipt_metrics_consistent(d, row)
        ):
            return d
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _cpu_acoustic_and_dsp_worker(raw_wav_str: str, raw_sha: str, proc_wav_str: str, postprocess_id: str) -> dict:
    """Top-level picklable worker for ProcessPoolExecutor (CPU acoustic analysis + DSP + SHA-256)."""
    import numpy as np
    import soundfile as sf
    from studio98.postprocess import POSTPROCESS_CONFIGS, apply_postprocess

    t0 = time.monotonic()
    raw_path = Path(raw_wav_str)
    proc_path = Path(proc_wav_str)
    proc_path.parent.mkdir(parents=True, exist_ok=True)

    # Read once, verify exact SHA-256, and decode from a private immutable snapshot (immune to public-path races).
    with verified_wav_snapshot(raw_path, raw_sha, prefix="studio98-dsp-") as (snap_path, _, _):
        audio, sr = sf.read(str(snap_path), dtype="float32")
    if audio.ndim > 1:
        audio = audio[:, 0]

    # CPU acoustic analysis (lightweight waveform integrity + clipping/silence flags)
    flags = []
    if len(audio) == 0 or not np.isfinite(audio).all():
        flags.append("corrupt_waveform")
    else:
        peak = float(np.max(np.abs(audio)))
        rms = float(np.sqrt(np.mean(audio.astype(np.float64) ** 2)))
        if peak >= 0.995:
            flags.append("clipping")
        if rms < 1e-4:
            flags.append("near_silence")

    # CPU DSP post-processing
    if postprocess_id and postprocess_id != "none" and POSTPROCESS_CONFIGS.get(postprocess_id) is not None:
        out_audio = apply_postprocess(audio, sr, postprocess_id)
    else:
        out_audio = audio

    tmp = proc_path.with_name(f".{proc_path.name}.tmp")
    sf.write(str(tmp), out_audio, sr, subtype="PCM_16", format="WAV")
    tmp.replace(proc_path)
    proc_sha = sha(proc_path)
    return {
        "proc_wav": str(proc_path),
        "proc_sha256": proc_sha,
        "flags": flags,
        "dsp_s": round(time.monotonic() - t0, 3),
        "samples": int(len(out_audio)),
    }


def invalidate_speculative_dsp(ver_dir: Path, proc_dir: Path, chunk_id: int, stale_raw_sha: str, postprocess_id: str):
    """Invalidate speculative DSP output & processed ASR receipts when raw WAV changes during recovery."""
    stale_wav = processed_wav_path(proc_dir, chunk_id, stale_raw_sha, postprocess_id)
    stale_wav.unlink(missing_ok=True)
    proc_rec_dir = ver_dir / "proc-receipts"
    if proc_rec_dir.is_dir():
        prefix = f"{chunk_id:07d}-{stale_raw_sha[:12]}-"
        for f in proc_rec_dir.glob(f"{prefix}*.json"):
            f.unlink(missing_ok=True)


class FullConcurrentCoordinator:
    """Progressive bounded coordinator for raw ASR + CPU DSP pool + processed ASR."""

    def __init__(
        self,
        work_dir: Path,
        language: str,
        postprocess_id: str,
        transcribe_fn,
        *,
        dsp_workers: int = 2,
        max_queue_size: int = 4,
        max_inflight_bytes: int = 64 * 1024 * 1024,
        memory_check_fn=None,
        cancel_event: threading.Event | None = None,
        dsp_fn=None,
    ):
        self.work_dir = Path(work_dir)
        self.ver_dir = self.work_dir / "verification"
        self.proc_dir = self.work_dir / "processed"
        self.language = language
        self.postprocess_id = postprocess_id or "none"
        self.transcribe_fn = transcribe_fn
        self.dsp_workers = max(1, int(dsp_workers))
        self.max_queue_size = max(1, int(max_queue_size))
        self.max_inflight_bytes = max(1024 * 1024, int(max_inflight_bytes))
        self.memory_check_fn = memory_check_fn
        self.cancel_event = cancel_event or threading.Event()
        self._custom_dsp_fn = dsp_fn
        self.generation_id = uuid.uuid4().hex[:12]
        self._generation_active = True

        # Bounded raw input queue; completed DSP outputs flow into a separate bounded
        # completion queue (_proc_q) and pending DSP work sits in _dsp_pending so the ASR
        # consumer thread NEVER blocks on _dsp_sem and DSP callbacks NEVER block on _asr_q.
        self._asr_q: queue.PriorityQueue = queue.PriorityQueue(maxsize=self.max_queue_size * 2)
        self._proc_q: queue.Queue = queue.Queue(maxsize=max(4, self.dsp_workers * 4))
        self._dsp_pending: deque[RawChunkEvent] = deque()
        self._reserved_bytes: dict[tuple[int, str], int] = {}
        self._inflight_bytes = 0
        self.high_water_inflight_bytes = 0
        self.admitted_chunks = 0
        self.skipped_chunks = 0
        self._seq = 0
        self._lock = threading.Lock()
        self._seen_raw: set[tuple[int, str]] = set()
        self._dsp_pool: ProcessPoolExecutor | None = None
        self._dsp_sem = threading.BoundedSemaphore(self.dsp_workers * 2)
        self._dsp_futures: dict[int, tuple[RawChunkEvent, Future]] = {}

        self.raw_receipts: dict[int, dict] = {}
        self.proc_events: dict[int, ProcessedChunkEvent] = {}
        self.proc_receipts: dict[int, dict] = {}
        self.early_recovery_candidates: set[int] = set()
        self.fallback_triggered = False
        self.fallback_reason: str | None = None
        self.raw_asr_inferences = 0
        self.proc_asr_inferences = 0
        self.dsp_jobs_run = 0
        self.max_asr_backlog = 0
        self.first_raw_asr_done_at: float | None = None
        self.first_proc_asr_done_at: float | None = None
        self._asr_thread: threading.Thread | None = None
        self.finished_at: float | None = None

    def start(self):
        if self._custom_dsp_fn is None:
            self._dsp_pool = ProcessPoolExecutor(max_workers=self.dsp_workers)
        self._asr_thread = threading.Thread(target=self._run_asr_loop, name="studio98-full-asr", daemon=True)
        self._asr_thread.start()

    def _enqueue_asr(self, priority: int, kind: str, payload, *, stop_event: threading.Event | None = None) -> bool:
        if self.fallback_triggered or self.cancel_event.is_set() or (stop_event is not None and stop_event.is_set()):
            return False
        with self._lock:
            self._seq += 1
            seq = self._seq
        while (
            not self.fallback_triggered
            and not self.cancel_event.is_set()
            and (stop_event is None or not stop_event.is_set())
        ):
            try:
                self._asr_q.put((priority, seq, kind, payload), timeout=0.05)
                self.max_asr_backlog = max(self.max_asr_backlog, self._asr_q.qsize())
                return True
            except queue.Full:
                continue
        return False

    def _staged_proc_wav_path(self, chunk_id: int, raw_sha: str) -> Path:
        return self.proc_dir / self.postprocess_id / f".gen-{self.generation_id}" / f"{chunk_id:07d}-{raw_sha[:16]}.wav"

    def submit_raw(self, ev: RawChunkEvent, *, stop_event: threading.Event | None = None) -> bool:
        if self.fallback_triggered or self.cancel_event.is_set() or not self._generation_active:
            return False
        key = (ev.chunk_id, ev.raw_sha256)
        wav_bytes = ev.wav_path.stat().st_size if ev.wav_path.is_file() else 0
        # Global bounded admission backpressure on pending DSP deque and in-flight bytes;
        # interruptible by stop_event / cancel_event / fallback.
        while (
            not self.fallback_triggered
            and not self.cancel_event.is_set()
            and self._generation_active
            and (stop_event is None or not stop_event.is_set())
        ):
            with self._lock:
                if key in self._seen_raw:
                    return False
                pending_cap = max(4, self.max_queue_size * 2 + self.dsp_workers * 2)
                if len(self._dsp_pending) < pending_cap and (
                    self._inflight_bytes == 0 or self._inflight_bytes + wav_bytes <= self.max_inflight_bytes
                ):
                    self._seen_raw.add(key)
                    self._reserved_bytes[key] = wav_bytes
                    self._inflight_bytes += wav_bytes
                    self.admitted_chunks += 1
                    self.high_water_inflight_bytes = max(self.high_water_inflight_bytes, self._inflight_bytes)
                    break
            time.sleep(0.02)
        else:
            return False
        if not self._enqueue_asr(1, "raw", ev, stop_event=stop_event):
            with self._lock:
                self._seen_raw.discard(key)
                self.admitted_chunks = max(0, self.admitted_chunks - 1)
            self._release_key(key)
            return False
        return True

    def _trigger_fallback(self, reason: str):
        self._generation_active = False
        self.fallback_triggered = True
        self.fallback_reason = reason

    def _release_key(self, key: tuple[int, str]):
        """Release the exact admitted byte reservation for key at most once."""
        with self._lock:
            sz = self._reserved_bytes.pop(key, 0)
            if sz:
                self._inflight_bytes = max(0, self._inflight_bytes - sz)

    def _release_all_inflight(self):
        with self._lock:
            self._reserved_bytes.clear()
            self._inflight_bytes = 0

    def _make_proc_event(self, ev: RawChunkEvent, res: dict) -> ProcessedChunkEvent | None:
        # Generation fence: NEVER promote staged DSP output if fallback/cancel occurred!
        with self._lock:
            if not self._generation_active or self.fallback_triggered or self.cancel_event.is_set():
                return None
        staged_path = Path(res["proc_wav"])
        committed_path = processed_wav_path(self.proc_dir, ev.chunk_id, ev.raw_sha256, self.postprocess_id)
        if staged_path != committed_path:
            committed_path.parent.mkdir(parents=True, exist_ok=True)
            staged_path.replace(committed_path)
        self.dsp_jobs_run += 1
        pev = ProcessedChunkEvent(
            chunk_id=ev.chunk_id,
            raw_sha256=ev.raw_sha256,
            proc_wav_path=committed_path,
            proc_sha256=res["proc_sha256"],
            acoustic_flags=list(res.get("flags", [])),
            dsp_s=float(res.get("dsp_s", 0.0)),
            row=ev.row,
        )
        with self._lock:
            self.proc_events[ev.chunk_id] = pev
        return pev

    def _drain_dsp_submissions(self):
        """Submit pending DSP work non-blockingly whenever a semaphore slot is free."""
        if self._dsp_pool is None:
            return
        while not self.fallback_triggered and not self.cancel_event.is_set() and self._generation_active:
            with self._lock:
                if not self._dsp_pending:
                    return
            if not self._dsp_sem.acquire(blocking=False):
                return
            with self._lock:
                if not self._dsp_pending or not self._generation_active:
                    self._dsp_sem.release()
                    return
                ev = self._dsp_pending.popleft()
            staged_wav = self._staged_proc_wav_path(ev.chunk_id, ev.raw_sha256)
            try:
                fut = self._dsp_pool.submit(
                    _cpu_acoustic_and_dsp_worker,
                    str(ev.wav_path), ev.raw_sha256, str(staged_wav), self.postprocess_id,
                )
            except Exception as exc:
                self._dsp_sem.release()
                self._release_key((ev.chunk_id, ev.raw_sha256))
                self._trigger_fallback(f"dsp_submit_error:{type(exc).__name__}:{exc}")
                return
            with self._lock:
                self._dsp_futures[ev.chunk_id] = (ev, fut)

            def _cb(f: Future, _ev: RawChunkEvent = ev):
                enqueued_proc = False
                try:
                    if not self._generation_active or self.fallback_triggered or self.cancel_event.is_set():
                        return
                    pev = self._make_proc_event(_ev, f.result())
                    if pev is not None:
                        self._proc_q.put_nowait(pev)
                        enqueued_proc = True
                except Exception as exc:
                    if self._generation_active:
                        self._trigger_fallback(f"dsp_worker_error:{type(exc).__name__}:{exc}")
                finally:
                    if not enqueued_proc:
                        self._release_key((_ev.chunk_id, _ev.raw_sha256))
                    self._dsp_sem.release()

            fut.add_done_callback(_cb)

    def _schedule_dsp(self, ev: RawChunkEvent):
        if self.postprocess_id == "none" or self.fallback_triggered or self.cancel_event.is_set() or not self._generation_active:
            self._release_key((ev.chunk_id, ev.raw_sha256))
            return
        if self._custom_dsp_fn is not None:
            staged_wav = self._staged_proc_wav_path(ev.chunk_id, ev.raw_sha256)
            enqueued_proc = False
            try:
                res = self._custom_dsp_fn(str(ev.wav_path), ev.raw_sha256, str(staged_wav), self.postprocess_id)
                pev = self._make_proc_event(ev, res)
                if pev is not None:
                    self._proc_q.put_nowait(pev)
                    enqueued_proc = True
            except Exception as exc:
                self._trigger_fallback(f"dsp_error:{type(exc).__name__}:{exc}")
            finally:
                if not enqueued_proc:
                    self._release_key((ev.chunk_id, ev.raw_sha256))
            return
        with self._lock:
            self._dsp_pending.append(ev)
        self._drain_dsp_submissions()

    def _process_completed_proc_event(self, pev: ProcessedChunkEvent):
        key = (pev.chunk_id, pev.raw_sha256)
        try:
            ref_sha = reference_digest(pev.row, self.language, "processed", self.postprocess_id)
            rec = load_valid_proc_receipt(
                self.ver_dir, pev.chunk_id, pev.raw_sha256, pev.proc_wav_path, pev.proc_sha256,
                expected_ref_sha=ref_sha, row=pev.row,
            )
            if rec is None:
                try:
                    with verified_wav_snapshot(pev.proc_wav_path, pev.proc_sha256, prefix="studio98-proc-asr-") as (snap_path, _, actual_sha):
                        t0 = time.monotonic()
                        hyp = self.transcribe_fn(snap_path, self.language)
                        asr_s = round(time.monotonic() - t0, 3)
                        self.proc_asr_inferences += 1
                        if not snap_path.is_file() or sha(snap_path) != actual_sha:
                            return
                        consumed_pkey = pcm_key(snap_path)
                except ValueError:
                    return
                comp = comparisons(pev.row, hyp)
                rec = {
                    "chunk_id": pev.chunk_id,
                    "phase": "processed",
                    "raw_sha256": pev.raw_sha256,
                    "proc_sha256": pev.proc_sha256,
                    "pcm_key": consumed_pkey,
                    "reference_sha256": ref_sha,
                    "acoustic_flags": list(pev.acoustic_flags),
                    "hypothesis": hyp,
                    "asr_s": asr_s,
                    **comp,
                }
                atomic_json(
                    proc_receipt_path(self.ver_dir, pev.chunk_id, pev.raw_sha256, pev.proc_sha256, ref_sha),
                    rec,
                )
            self._release_key(key)
            with self._lock:
                if self.first_proc_asr_done_at is None:
                    self.first_proc_asr_done_at = time.monotonic()
                self.proc_receipts[pev.chunk_id] = rec
        finally:
            self._release_key(key)

    def _run_asr_loop(self):
        while not self.cancel_event.is_set() and not self.fallback_triggered:
            # 1. Dispatch any pending DSP work non-blockingly
            self._drain_dsp_submissions()
            # 2. Drain completed processed-audio events FIRST so backpressure always clears!
            try:
                pev = self._proc_q.get_nowait()
                try:
                    if self.memory_check_fn is not None:
                        safe, reason = self.memory_check_fn()
                        if not safe:
                            self._trigger_fallback(reason or "memory_pressure")
                            break
                    self._process_completed_proc_event(pev)
                except Exception as exc:
                    self._trigger_fallback(f"asr_worker_error:{type(exc).__name__}:{exc}")
                    break
                finally:
                    self._proc_q.task_done()
                continue
            except queue.Empty:
                pass

            # 3. Pull next raw chunk (short timeout so _proc_q & _dsp_pending stay responsive)
            try:
                _, _, kind, payload = self._asr_q.get(timeout=0.05)
            except queue.Empty:
                continue
            if kind == "stop":
                self._asr_q.task_done()
                break
            try:
                if self.memory_check_fn is not None:
                    safe, reason = self.memory_check_fn()
                    if not safe:
                        self._trigger_fallback(reason or "memory_pressure")
                        break
                if kind == "raw":
                    ev: RawChunkEvent = payload
                    raw_key = (ev.chunk_id, ev.raw_sha256)
                    ref_sha = reference_digest(ev.row, self.language, "raw", "none")
                    rec = load_valid_raw_receipt(
                        self.ver_dir, ev.chunk_id, ev.wav_path, ev.raw_sha256,
                        expected_ref_sha=ref_sha, row=ev.row,
                    )
                    if rec is None:
                        try:
                            with verified_wav_snapshot(ev.wav_path, ev.raw_sha256, prefix="studio98-raw-asr-") as (snap_path, _, actual_sha):
                                t0 = time.monotonic()
                                hyp = self.transcribe_fn(snap_path, self.language)
                                asr_s = round(time.monotonic() - t0, 3)
                                self.raw_asr_inferences += 1
                                if not snap_path.is_file() or sha(snap_path) != actual_sha:
                                    self.skipped_chunks += 1
                                    self._release_key(raw_key)
                                    continue
                                consumed_pkey = pcm_key(snap_path)
                        except ValueError:
                            self.skipped_chunks += 1
                            self._release_key(raw_key)
                            continue
                        comp = comparisons(ev.row, hyp)
                        rec = {
                            "chunk_id": ev.chunk_id,
                            "phase": "raw",
                            "raw_sha256": ev.raw_sha256,
                            "pcm_key": consumed_pkey,
                            "reference_sha256": ref_sha,
                            "hypothesis": hyp,
                            "asr_s": asr_s,
                            **comp,
                        }
                        atomic_json(raw_receipt_path(self.ver_dir, ev.chunk_id, ev.raw_sha256, ref_sha), rec)
                    with self._lock:
                        if self.first_raw_asr_done_at is None:
                            self.first_raw_asr_done_at = time.monotonic()
                        self.raw_receipts[ev.chunk_id] = rec
                    if not rec["hypothesis"].strip() and ev.row.get("text", "").strip():
                        self.early_recovery_candidates.add(ev.chunk_id)
                        self._release_key(raw_key)
                    elif suspicion(rec, [], source_text=ev.row.get("text"), default_language=self.language):
                        self.early_recovery_candidates.add(ev.chunk_id)
                        self._release_key(raw_key)
                    else:
                        self._schedule_dsp(ev)
                elif kind == "proc":
                    self._process_completed_proc_event(payload)
            except Exception as exc:
                self._trigger_fallback(f"asr_worker_error:{type(exc).__name__}:{exc}")
                break
            finally:
                self._asr_q.task_done()

    def finish_and_join(self, expected_chunks: int, timeout_s: float = 180.0):
        deadline = time.monotonic() + timeout_s
        completed = False
        while not self.fallback_triggered and not self.cancel_event.is_set() and time.monotonic() < deadline:
            with self._lock:
                raw_done = len(self.raw_receipts)
                futs = [f for _, f in self._dsp_futures.values()]
                dsp_pending_empty = len(self._dsp_pending) == 0
                need_proc = raw_done - len(self.early_recovery_candidates) if self.postprocess_id != "none" else 0
                proc_done = len(self.proc_receipts)
            if (
                raw_done >= expected_chunks
                and dsp_pending_empty
                and all(f.done() for f in futs)
                and proc_done >= need_proc
                and self._asr_q.empty()
                and self._proc_q.empty()
            ):
                completed = True
                break
            time.sleep(0.02)

        if not completed and not self.fallback_triggered and not self.cancel_event.is_set():
            self._trigger_fallback("finish_timeout")

        if not self.fallback_triggered and not self.cancel_event.is_set():
            try:
                with self._lock:
                    self._seq += 1
                    seq = self._seq
                self._asr_q.put((99, seq, "stop", None), timeout=0.1)
            except queue.Full:
                self._trigger_fallback("stop_sentinel_queue_full")

        if self._asr_thread is not None:
            join_wait = 0.5 if (self.fallback_triggered or self.cancel_event.is_set()) else max(1.0, min(5.0, deadline - time.monotonic()))
            self._asr_thread.join(timeout=join_wait)
        if self._dsp_pool is not None:
            abandoned = self.fallback_triggered or self.cancel_event.is_set()
            if abandoned:
                with self._lock:
                    self._generation_active = False
                # Explicitly terminate owned worker processes so abandoned workers cannot write late outputs!
                procs = list(getattr(self._dsp_pool, "_processes", {}).values())
                for proc in procs:
                    try:
                        if proc.is_alive():
                            proc.terminate()
                    except Exception:
                        pass
                for proc in procs:
                    try:
                        proc.join(timeout=0.15)
                        if proc.is_alive():
                            proc.kill()
                            proc.join(timeout=0.1)
                    except Exception:
                        pass
            self._dsp_pool.shutdown(wait=not abandoned, cancel_futures=abandoned)
            self._dsp_pool = None
        if self.fallback_triggered or self.cancel_event.is_set():
            self._release_all_inflight()
        # Clean up generation staging directory
        gen_dir = self.proc_dir / self.postprocess_id / f".gen-{self.generation_id}"
        shutil.rmtree(gen_dir, ignore_errors=True)
        self.finished_at = time.monotonic()


def build_assembly_proof(
    ordered_raw_events: list[RawChunkEvent],
    work_dir: Path,
    postprocess_id: str,
    language: str,
    transcribe_fn,
    *,
    dsp_fn=None,
    expected_chunk_ids: list[int] | None = None,
) -> dict:
    """Fail-closed reconciliation & immutable AssemblyProof builder in deterministic chunk order."""
    if not ordered_raw_events:
        raise ValueError("Cannot build AssemblyProof from empty chunk list")

    seen_ids: set[int] = set()
    for ev in ordered_raw_events:
        if not isinstance(ev.chunk_id, int) or ev.chunk_id <= 0:
            raise ValueError(f"Invalid chunk_id: {ev.chunk_id!r}")
        if ev.chunk_id in seen_ids:
            raise ValueError(f"Duplicate chunk_id detected in AssemblyProof: {ev.chunk_id}")
        seen_ids.add(ev.chunk_id)

    ordered = sorted(ordered_raw_events, key=lambda e: e.chunk_id)
    actual_ids = [e.chunk_id for e in ordered]
    if expected_chunk_ids is not None:
        expected_sorted = sorted(expected_chunk_ids)
        if actual_ids != expected_sorted:
            raise ValueError(f"Incomplete chunk coverage: expected {expected_sorted}, got {actual_ids}")
    else:
        expected_contiguous = list(range(1, len(ordered) + 1))
        if actual_ids != expected_contiguous:
            raise ValueError(f"Gapped chunk coverage without explicit manifest: expected {expected_contiguous}, got {actual_ids}")

    ver_dir = Path(work_dir) / "verification"
    proc_dir = Path(work_dir) / "processed"
    pp = postprocess_id or "none"
    dsp_runner = dsp_fn or _cpu_acoustic_and_dsp_worker

    proof_chunks = []
    reconciled_raw = []
    reconciled_proc = []

    for ev in ordered:
        actual_raw = sha(ev.wav_path)
        if actual_raw != ev.raw_sha256:
            raise ValueError(f"Chunk {ev.chunk_id} raw WAV hash mismatch during final reconciliation")

        raw_ref_sha = reference_digest(ev.row, language, "raw", "none")
        raw_rec = load_valid_raw_receipt(
            ver_dir, ev.chunk_id, ev.wav_path, actual_raw, expected_ref_sha=raw_ref_sha, row=ev.row
        )
        if raw_rec is None:
            hyp = transcribe_fn(ev.wav_path, language)
            if sha(ev.wav_path) != actual_raw:
                raise ValueError(f"Chunk {ev.chunk_id} raw WAV mutated during reconciliation")
            raw_rec = {
                "chunk_id": ev.chunk_id, "phase": "raw", "raw_sha256": actual_raw,
                "reference_sha256": raw_ref_sha, "hypothesis": hyp, **comparisons(ev.row, hyp),
            }
            atomic_json(raw_receipt_path(ver_dir, ev.chunk_id, actual_raw, raw_ref_sha), raw_rec)
            reconciled_raw.append(ev.chunk_id)

        if ev.row.get("text", "").strip() and not raw_rec.get("hypothesis", "").strip():
            raise ValueError(f"Chunk {ev.chunk_id} failed raw ASR quality gate: empty hypothesis")
        if suspicion(raw_rec, raw_rec.get("acoustic_flags", []), source_text=ev.row.get("text"), default_language=language):
            raise ValueError(f"Chunk {ev.chunk_id} failed raw ASR quality screening (unresolved suspicion)")

        if pp == "none":
            output_wav = ev.wav_path
            output_sha = actual_raw
            proc_verified = False
        else:
            pwav = processed_wav_path(proc_dir, ev.chunk_id, actual_raw, pp)
            dsp_flags: list[str] = []
            if not pwav.is_file():
                dsp_res = dsp_runner(str(ev.wav_path), actual_raw, str(pwav), pp)
                if isinstance(dsp_res, dict):
                    dsp_flags = list(dsp_res.get("flags", []))
            output_sha = sha(pwav)
            proc_ref_sha = reference_digest(ev.row, language, "processed", pp)
            proc_rec = load_valid_proc_receipt(
                ver_dir, ev.chunk_id, actual_raw, pwav, output_sha, expected_ref_sha=proc_ref_sha, row=ev.row
            )
            if proc_rec is None:
                hyp = transcribe_fn(pwav, language)
                if sha(pwav) != output_sha:
                    raise ValueError(f"Chunk {ev.chunk_id} processed WAV mutated during reconciliation")
                proc_rec = {
                    "chunk_id": ev.chunk_id, "phase": "processed", "raw_sha256": actual_raw,
                    "proc_sha256": output_sha, "reference_sha256": proc_ref_sha,
                    "acoustic_flags": dsp_flags,
                    "hypothesis": hyp, **comparisons(ev.row, hyp),
                }
                atomic_json(proc_receipt_path(ver_dir, ev.chunk_id, actual_raw, output_sha, proc_ref_sha), proc_rec)
                reconciled_proc.append(ev.chunk_id)

            merged_flags = list(dict.fromkeys([*dsp_flags, *list(proc_rec.get("acoustic_flags", []))]))
            if ev.row.get("text", "").strip() and not proc_rec.get("hypothesis", "").strip():
                raise ValueError(f"Chunk {ev.chunk_id} failed processed ASR quality gate: empty hypothesis")
            if suspicion(proc_rec, merged_flags, source_text=ev.row.get("text"), default_language=language):
                raise ValueError(f"Chunk {ev.chunk_id} failed processed ASR quality screening (unresolved suspicion)")

            output_wav = pwav
            proc_verified = True

        proof_chunks.append({
            "chunk_id": ev.chunk_id,
            "raw_sha256": actual_raw,
            "output_wav": str(output_wav),
            "output_sha256": output_sha,
            "raw_verified": True,
            "processed_verified": proc_verified,
        })

    proof_digest = hashlib.sha256(
        json.dumps(proof_chunks, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return {
        "postprocess": pp,
        "proof_sha256": proof_digest,
        "ordered_chunks": proof_chunks,
        "reconciled_raw": reconciled_raw,
        "reconciled_proc": reconciled_proc,
    }


def _decode_verified_wav_pcm(raw_bytes: bytes) -> tuple[bytes, int, int, int]:
    """Decode verified in-memory WAV bytes to raw PCM frames (returns frames, rate, channels, sampwidth)."""
    with wave.open(io.BytesIO(raw_bytes), "rb") as w:
        rate = w.getframerate()
        channels = w.getnchannels()
        sampwidth = w.getsampwidth()
        frames = w.readframes(w.getnframes())
    return frames, rate, channels, sampwidth


def assemble_m4b_from_proof(proof: dict, out_m4b: Path, ffmpeg_bin: Path) -> dict:
    """Assemble final M4B using bounded O(1)-chunk streaming into a private verified snapshot.

    Guarantees:
      - Authenticates proof_sha256 digest and every chunk's raw/processed approval verdicts (A06).
      - Reads and SHA-256-verifies ONE chunk at a time, streaming decoded PCM into a private
        0o700 temporary file (O(1) Python memory regardless of audiobook duration, closing M01).
      - ffmpeg reads ONLY the private verified PCM snapshot, never the mutable source WAV path
        (closing A05 TOCTOU file-substitution races).
    """
    t0 = time.monotonic()
    chunks = proof.get("ordered_chunks")
    if not isinstance(chunks, list) or not chunks:
        raise ValueError("AssemblyProof contains no ordered_chunks")

    expected_proof_sha = hashlib.sha256(
        json.dumps(chunks, sort_keys=True).encode("utf-8")
    ).hexdigest()
    if proof.get("proof_sha256") != expected_proof_sha:
        raise ValueError("AssemblyProof digest mismatch (proof tampered)")

    pp = proof.get("postprocess", "none") or "none"
    seen_ids: set[int] = set()
    for ch in chunks:
        cid = ch.get("chunk_id")
        if not isinstance(cid, int) or cid <= 0 or cid in seen_ids:
            raise ValueError(f"Invalid or duplicate chunk_id in AssemblyProof: {cid!r}")
        seen_ids.add(cid)
        if not ch.get("raw_verified"):
            raise ValueError(f"Chunk {cid} is not raw_verified in AssemblyProof")
        if pp != "none" and not ch.get("processed_verified"):
            raise ValueError(f"Chunk {cid} is not processed_verified in AssemblyProof")

    out_m4b = Path(out_m4b)
    out_m4b.parent.mkdir(parents=True, exist_ok=True)
    expected_fmt: tuple[int, int, int] | None = None
    total_pcm_bytes = 0

    with tempfile.TemporaryDirectory(prefix="studio98-asm-") as tmp_dir_str:
        verified_pcm = Path(tmp_dir_str) / "verified.pcm"
        with verified_pcm.open("wb") as pcm_out:
            for ch in chunks:
                p = Path(ch["output_wav"])
                if not p.is_file():
                    raise ValueError(f"AssemblyProof missing file for chunk {ch['chunk_id']}")
                raw_bytes = p.read_bytes()
                if hashlib.sha256(raw_bytes).hexdigest() != ch["output_sha256"]:
                    raise ValueError(f"AssemblyProof violation on chunk {ch['chunk_id']}")
                frames, rate, channels, sampwidth = _decode_verified_wav_pcm(raw_bytes)
                if expected_fmt is None:
                    expected_fmt = (rate, channels, sampwidth)
                elif (rate, channels, sampwidth) != expected_fmt:
                    raise ValueError(
                        f"Audio format mismatch on chunk {ch['chunk_id']}: {(rate, channels, sampwidth)} != {expected_fmt}"
                    )
                pcm_out.write(frames)
                total_pcm_bytes += len(frames)
                del frames, raw_bytes

        if expected_fmt is None or total_pcm_bytes == 0:
            raise ValueError("AssemblyProof contains no audio frames")

        rate, channels, sampwidth = expected_fmt
        fmt_map = {2: "s16le", 4: "s32le"}
        pcm_fmt = fmt_map.get(sampwidth)
        if pcm_fmt is None:
            raise ValueError(f"Unsupported WAV sample width: {sampwidth}")

        tmp_m4b = out_m4b.with_name(f".{out_m4b.name}.tmp.m4b")
        subprocess.run(
            [
                str(ffmpeg_bin), "-y", "-hide_banner", "-loglevel", "error",
                "-f", pcm_fmt, "-ar", str(rate), "-ac", str(channels), "-i", str(verified_pcm),
                "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart",
                str(tmp_m4b),
            ],
            check=True,
        )
        tmp_m4b.replace(out_m4b)

    return {
        "m4b": str(out_m4b),
        "m4b_sha256": sha(out_m4b),
        "pcm_bytes": total_pcm_bytes,
        "assemble_s": round(time.monotonic() - t0, 3),
    }
