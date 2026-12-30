"""Experimental bounded producer-consumer concurrent TTS + ASR pipeline (Experiment B3).

Architecture:
  - Producer (Voxtral MLX GPU under existing mlx_lease Metal lock): renders chunks,
    atomically checkpoints WAV + receipt (SHA-256), and enqueues completed items
    into a bounded queue (maxsize=4).
  - Consumer (Resident non-Metal Whisper worker — whisper.cpp Core ML + CPU/ANE):
    verifies SHA-256 before inference, deduplicates (chunk_id, wav_sha256), persists
    atomic verification receipts bound to exact waveform SHA-256, and stops cleanly
    on memory pressure or worker failure (falling back to sequential reconciliation).
  - Reconciliation (post-TTS): validates every chunk's receipt matches the current
    committed WAV SHA-256, sequentially verifies any missing/stale chunks, escalates
    suspicious chunks to Qwen3-ASR, and preserves all Beta 2 reliability invariants.
"""
from dataclasses import dataclass
import json
from pathlib import Path
import queue
import socket
import subprocess
import threading
import time
import urllib.request

from studio98.recognize import comparisons
from studio98.text import atomic_json, load_json, sha

MIN_CONCURRENT_RAM_GB = 14.0
MIN_CONCURRENT_FREE_PCT = 18
MAX_CONCURRENT_SWAP_GROWTH_MIB = 1024.0


@dataclass(frozen=True)
class ChunkWorkItem:
    chunk_id: int
    wav_path: Path
    wav_sha256: str
    row: dict


def can_enable_concurrent_asr(*, ram_gb: float, free_pct: int, vm_pressure_level: int = 1,
                              worker_available: bool = True) -> tuple[bool, str]:
    """Hardware and runtime safety gate for concurrent TTS + ASR."""
    if not worker_available:
        return False, "asr_worker_unavailable"
    if ram_gb < MIN_CONCURRENT_RAM_GB:
        return False, f"insufficient_ram_{ram_gb:.1f}gb"
    if vm_pressure_level >= 2:
        return False, f"vm_pressure_level_{vm_pressure_level}"
    if free_pct < MIN_CONCURRENT_FREE_PCT:
        return False, f"low_free_memory_{free_pct}pct"
    return True, "eligible"


def receipt_path(verification_dir: Path, chunk_id: int, wav_sha256: str) -> Path:
    return verification_dir / "receipts" / f"{chunk_id:07d}-{wav_sha256[:16]}.json"


def load_valid_receipt(verification_dir: Path, chunk_id: int, wav_path: Path, expected_sha256: str) -> dict | None:
    """Return persisted receipt ONLY if it matches the exact current WAV SHA-256."""
    if not wav_path.is_file():
        return None
    actual_sha = sha(wav_path)
    if actual_sha != expected_sha256:
        return None
    rp = receipt_path(verification_dir, chunk_id, expected_sha256)
    if not rp.is_file():
        return None
    try:
        data = load_json(rp)
        if data.get("chunk_id") != chunk_id or data.get("wav_sha256") != actual_sha:
            return None
        if not isinstance(data.get("hypothesis"), str):
            return None
        return data
    except (OSError, ValueError, KeyError, TypeError):
        return None


class WhisperCppServerClient:
    """Resident non-Metal whisper.cpp HTTP server wrapper (Core ML + CPU/ANE)."""

    def __init__(self, server_bin: Path, model_path: Path, *, threads: int = 4, log_path: Path | None = None):
        self.server_bin = Path(server_bin)
        self.model_path = Path(model_path)
        self.threads = int(threads)
        self.log_path = log_path
        self.port = self._free_port()
        self.proc = None
        self.load_s = 0.0
        self._log_file = None

    @staticmethod
    def _free_port() -> int:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def start(self, timeout_s: float = 90.0):
        t0 = time.monotonic()
        cmd = [
            str(self.server_bin),
            "-m", str(self.model_path),
            "--host", "127.0.0.1",
            "--port", str(self.port),
            "-t", str(self.threads),
            "-nt",
        ]
        if self.log_path is not None:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_file = self.log_path.open("w", encoding="utf-8")
            stdout_target = self._log_file
        else:
            stdout_target = subprocess.DEVNULL
        self.proc = subprocess.Popen(cmd, stdout=stdout_target, stderr=subprocess.STDOUT)
        while time.monotonic() - t0 < timeout_s:
            if self.proc.poll() is not None:
                raise RuntimeError(f"whisper-server exited early with code {self.proc.returncode}")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=1.0) as r:
                    if r.status == 200:
                        self.load_s = round(time.monotonic() - t0, 3)
                        return self.load_s
            except Exception:
                time.sleep(0.1)
        self.stop()
        raise TimeoutError(f"whisper-server did not become ready within {timeout_s}s")

    def transcribe(self, wav_path: Path, language: str) -> str:
        if self.proc is None or self.proc.poll() is not None:
            raise RuntimeError("whisper-server is not running")
        boundary = "----Studio98ConcurrentBoundary"
        wav_bytes = Path(wav_path).read_bytes()
        parts = [
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="{Path(wav_path).name}"\r\n'
                f"Content-Type: audio/wav\r\n\r\n"
            ).encode("utf-8") + wav_bytes + b"\r\n"
        ]
        for k, v in (("temperature", "0.0"), ("response_format", "json"), ("language", language)):
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
            )
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/inference",
            data=b"".join(parts),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        return payload.get("text", "").strip()

    def pid_rss_mb(self) -> float | None:
        if self.proc is None or self.proc.poll() is not None:
            return None
        try:
            out = subprocess.check_output(["ps", "-o", "rss=", "-p", str(self.proc.pid)], text=True).strip()
            return round(int(out) / 1024.0, 2) if out else None
        except Exception:
            return None

    def stop(self):
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except Exception:
                    self.proc.kill()
            self.proc = None
        if self._log_file is not None:
            try:
                self._log_file.close()
            except Exception:
                pass
            self._log_file = None


class ConcurrentVerificationCoordinator:
    """Bounded producer-consumer ASR coordinator with fail-closed sequential fallback."""

    def __init__(
        self,
        verification_dir: Path,
        language: str,
        transcribe_fn,
        *,
        max_queue_size: int = 4,
        memory_check_fn=None,
        cancel_event: threading.Event | None = None,
    ):
        self.verification_dir = Path(verification_dir)
        self.language = language
        self.transcribe_fn = transcribe_fn
        self.memory_check_fn = memory_check_fn
        self.cancel_event = cancel_event or threading.Event()
        self.q: queue.Queue[ChunkWorkItem | None] = queue.Queue(maxsize=max_queue_size)
        self._seen_keys: set[tuple[int, str]] = set()
        self._lock = threading.Lock()
        self.receipts: dict[int, dict] = {}
        self.fallback_triggered = False
        self.fallback_reason: str | None = None
        self.duplicate_events_skipped = 0
        self.stale_events_rejected = 0
        self.inferences_run = 0
        self.max_backlog = 0
        self._worker_thread: threading.Thread | None = None
        self._started_at: float | None = None
        self.worker_finished_at: float | None = None

    def start(self):
        self._started_at = time.monotonic()
        self._worker_thread = threading.Thread(target=self._run_consumer, name="studio98-asr-consumer", daemon=True)
        self._worker_thread.start()

    def submit(self, item: ChunkWorkItem) -> bool:
        """Enqueue a checkpointed chunk for concurrent ASR. Returns False if fallback active."""
        if self.fallback_triggered or self.cancel_event.is_set():
            return False
        key = (item.chunk_id, item.wav_sha256)
        with self._lock:
            if key in self._seen_keys:
                self.duplicate_events_skipped += 1
                return False
            self._seen_keys.add(key)
        # Bounded blocking put with cancellation/fallback check
        while not self.fallback_triggered and not self.cancel_event.is_set():
            try:
                self.q.put(item, timeout=0.2)
                self.max_backlog = max(self.max_backlog, self.q.qsize())
                return True
            except queue.Full:
                continue
        return False

    def finish_and_join(self, timeout_s: float = 120.0):
        if not self.fallback_triggered and not self.cancel_event.is_set():
            while True:
                try:
                    self.q.put(None, timeout=0.2)
                    break
                except queue.Full:
                    if self.fallback_triggered or self.cancel_event.is_set():
                        break
        if self._worker_thread is not None:
            self._worker_thread.join(timeout=timeout_s)
        self.worker_finished_at = time.monotonic()

    def _trigger_fallback(self, reason: str):
        self.fallback_triggered = True
        self.fallback_reason = reason

    def _run_consumer(self):
        while not self.cancel_event.is_set() and not self.fallback_triggered:
            try:
                item = self.q.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None:
                self.q.task_done()
                break
            try:
                # 1. Check host memory safety before running inference
                if self.memory_check_fn is not None:
                    safe, reason = self.memory_check_fn()
                    if not safe:
                        self._trigger_fallback(reason or "memory_pressure")
                        break

                # 2. Strict SHA-256 waveform binding verification BEFORE inference
                if not item.wav_path.is_file() or sha(item.wav_path) != item.wav_sha256:
                    self.stale_events_rejected += 1
                    continue

                # 3. Reuse valid persisted receipt if already verified for exact WAV SHA-256
                cached = load_valid_receipt(self.verification_dir, item.chunk_id, item.wav_path, item.wav_sha256)
                if cached is not None:
                    with self._lock:
                        self.receipts[item.chunk_id] = cached
                    continue

                # 4. Run ASR inference
                t0 = time.monotonic()
                hypothesis = self.transcribe_fn(item.wav_path, self.language)
                asr_s = round(time.monotonic() - t0, 3)
                self.inferences_run += 1

                # 5. Re-verify SHA-256 AFTER inference so a mid-inference WAV mutation can NEVER bind!
                if not item.wav_path.is_file() or sha(item.wav_path) != item.wav_sha256:
                    self.stale_events_rejected += 1
                    continue

                comp = comparisons(item.row, hypothesis)
                rec = {
                    "chunk_id": item.chunk_id,
                    "wav_sha256": item.wav_sha256,
                    "hypothesis": hypothesis,
                    "asr_s": asr_s,
                    **comp,
                }
                atomic_json(receipt_path(self.verification_dir, item.chunk_id, item.wav_sha256), rec)
                with self._lock:
                    self.receipts[item.chunk_id] = rec
            except Exception as exc:
                self._trigger_fallback(f"worker_error:{type(exc).__name__}:{exc}")
                break
            finally:
                self.q.task_done()


def reconcile_verification(
    chunks: list[ChunkWorkItem],
    verification_dir: Path,
    language: str,
    sequential_transcribe_fn,
) -> tuple[dict[int, dict], list[int]]:
    """Final fail-closed reconciliation before publication.

    Verifies every chunk has a receipt bound to its exact current committed WAV SHA-256.
    Any chunk missing a valid receipt (e.g. due to fallback, crash, or WAV regeneration)
    is verified sequentially right here.
    Returns (verified_by_id, sequentially_reconciled_ids).
    """
    verified: dict[int, dict] = {}
    reconciled_ids: list[int] = []
    for item in chunks:
        if not item.wav_path.is_file():
            raise FileNotFoundError(f"Missing committed WAV for chunk {item.chunk_id}: {item.wav_path}")
        actual_sha = sha(item.wav_path)
        if actual_sha != item.wav_sha256:
            raise ValueError(f"Committed WAV hash mismatch for chunk {item.chunk_id}: expected {item.wav_sha256}, got {actual_sha}")
        rec = load_valid_receipt(verification_dir, item.chunk_id, item.wav_path, actual_sha)
        if rec is None:
            t0 = time.monotonic()
            hypothesis = sequential_transcribe_fn(item.wav_path, language)
            asr_s = round(time.monotonic() - t0, 3)
            # Re-verify hash after sequential inference
            if sha(item.wav_path) != actual_sha:
                raise ValueError(f"WAV modified during sequential reconciliation for chunk {item.chunk_id}")
            rec = {
                "chunk_id": item.chunk_id,
                "wav_sha256": actual_sha,
                "hypothesis": hypothesis,
                "asr_s": asr_s,
                **comparisons(item.row, hypothesis),
            }
            atomic_json(receipt_path(verification_dir, item.chunk_id, actual_sha), rec)
            reconciled_ids.append(item.chunk_id)
        verified[item.chunk_id] = rec
    return verified, reconciled_ids
