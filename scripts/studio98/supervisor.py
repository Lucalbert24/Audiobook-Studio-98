"""Adaptive Synthesis Supervisor, safe worker recycling, and persistent memory telemetry.

Keeps the Voxtral inference worker subprocess strictly separate from the persistent
job supervisor. Active ONLY when `adaptive_memory` is enabled (8 GB 4-bit profile);
Mac mini 6-bit (`adaptive_memory=False`) production behavior is untouched.
"""
from __future__ import annotations

import json
import os
import resource
import time
from pathlib import Path
from typing import Any, Callable

from studio98.runtime import GateStop, gpu_utilization, sample_host
from studio98.store import StudioError
from studio98.text import atomic_json, load_json

WORKER_RECYCLE_EXIT_CODE = 75
DEFAULT_MAX_RECYCLES_PER_JOB = 32
DEFAULT_MAX_CONSECUTIVE_NO_PROGRESS = 3
BACKOFF_SCHEDULE_S = (5.0, 15.0, 30.0, 60.0)
STABILIZE_TIMEOUT_S = 180.0
STABILIZE_POLL_S = 2.0

# Proactive recycle thresholds (below hard emergency stops so worker exits cleanly
# at a committed checkpoint boundary before swap thrashing or GateStop).
PROACTIVE_TOTAL_SWAP_GROWTH_MIB = 2048.0      # 80% of 2560 MiB emergency ceiling
PROACTIVE_INFERENCE_SWAP_GROWTH_MIB = 288.0   # 75% of 384 MiB post-load limit
PROACTIVE_HYGIENE_CHUNKS = 40                 # Hygiene recycle after 40 chunks under elevated swap
PROACTIVE_HYGIENE_SWAP_MIB = 1280.0
PROACTIVE_DEGRADE_RATIO = 0.72                # >28% sustained throughput drop
PROACTIVE_DEGRADE_MIN_CHUNKS = 15
PROACTIVE_DEGRADE_SWAP_MIB = 1024.0

JOB_EMERGENCY_SWAP_CEILING_MIB = 2560.0


class WorkerRecycleRequested(Exception):
    """Raised cleanly inside a synthesis worker after committing a checkpoint group."""

    def __init__(self, reason: str, telemetry: dict[str, Any] | None = None):
        super().__init__(reason)
        self.reason = reason
        self.telemetry = dict(telemetry) if isinstance(telemetry, dict) else {}


def append_memory_telemetry(directory: Path, record: dict[str, Any]) -> None:
    """Append one JSONL telemetry record persistently to memory-telemetry.jsonl."""
    path = Path(directory) / "memory-telemetry.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"ts": round(time.time(), 3), **record}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, sort_keys=True) + "\n")
        handle.flush()


def should_proactively_recycle(
    *,
    host_sample: dict[str, Any],
    guard_summary: dict[str, Any],
    chunks_in_worker: int,
    initial_chars_per_sec: float | None = None,
    rolling_chars_per_sec: float | None = None,
) -> tuple[bool, str | None]:
    """Decide whether the adaptive 4-bit worker should recycle at a committed checkpoint."""
    total_swap = float(guard_summary.get("totalSwapGrowthMib") or 0.0)
    inf_swap = float(guard_summary.get("inferenceSwapGrowthMib") or 0.0)
    free_pct = int(host_sample.get("free_pct", 100))
    vm_lvl = int(host_sample.get("vm_pressure_level", 1))

    if total_swap >= PROACTIVE_TOTAL_SWAP_GROWTH_MIB:
        return True, f"proactive_total_swap_growth ({total_swap:.0f} MiB >= {PROACTIVE_TOTAL_SWAP_GROWTH_MIB:.0f} MiB)"
    if inf_swap >= PROACTIVE_INFERENCE_SWAP_GROWTH_MIB:
        return True, f"proactive_inference_swap_growth ({inf_swap:.0f} MiB >= {PROACTIVE_INFERENCE_SWAP_GROWTH_MIB:.0f} MiB)"
    if vm_lvl >= 2 and free_pct < 20:
        return True, f"proactive_vm_pressure_warn (free={free_pct}%, vm={vm_lvl})"
    if chunks_in_worker >= PROACTIVE_HYGIENE_CHUNKS and total_swap >= PROACTIVE_HYGIENE_SWAP_MIB:
        return True, f"proactive_longform_hygiene ({chunks_in_worker} chunks, swap_growth={total_swap:.0f} MiB)"
    if (
        chunks_in_worker >= PROACTIVE_DEGRADE_MIN_CHUNKS
        and initial_chars_per_sec
        and rolling_chars_per_sec
        and initial_chars_per_sec > 0
        and (rolling_chars_per_sec / initial_chars_per_sec) < PROACTIVE_DEGRADE_RATIO
        and total_swap >= PROACTIVE_DEGRADE_SWAP_MIB
    ):
        return True, (
            f"proactive_throughput_degradation ({rolling_chars_per_sec:.2f} vs "
            f"{initial_chars_per_sec:.2f} chars/s, swap_growth={total_swap:.0f} MiB)"
        )
    return False, None


def load_supervisor_state(directory: Path, *, sampler: Callable[[], dict] = sample_host) -> dict[str, Any]:
    """Load or initialize persistent job-wide supervisor safety accounting.

    Never resets `jobInitialSwapMib` across worker restarts so the emergency swap
    ceiling cannot be bypassed by recycling.
    """
    path = Path(directory) / "supervisor-state.json"
    if path.is_file():
        try:
            state = load_json(path)
            if isinstance(state, dict) and "jobInitialSwapMib" in state:
                return state
        except (OSError, ValueError):
            pass

    initial_swap = 0.0
    try:
        initial_swap = round(float(sampler()["swap_mib"]), 2)
    except Exception:
        initial_swap = 0.0

    state = {
        "schema": "studio98-supervisor-v1",
        "createdAt": time.time(),
        "jobInitialSwapMib": initial_swap,
        "jobEmergencySwapCeilingMib": JOB_EMERGENCY_SWAP_CEILING_MIB,
        "workerRuns": 0,
        "recycleCount": 0,
        "proactiveRecycles": 0,
        "reactiveRecycles": 0,
        "consecutiveNoProgressRestarts": 0,
        "maxRecyclesPerJob": DEFAULT_MAX_RECYCLES_PER_JOB,
        "maxConsecutiveNoProgress": DEFAULT_MAX_CONSECUTIVE_NO_PROGRESS,
        "lastReason": None,
        "history": [],
    }
    atomic_json(path, state)
    return state


def save_supervisor_state(directory: Path, state: dict[str, Any]) -> None:
    atomic_json(Path(directory) / "supervisor-state.json", state)


def wait_for_memory_stabilization(
    *,
    check_cancel: Callable[[], None],
    on_status: Callable[[str, str, dict[str, Any]], None],
    sampler: Callable[[], dict] = sample_host,
    gpu_reader: Callable[[], int] = gpu_utilization,
    timeout_s: float = STABILIZE_TIMEOUT_S,
    poll_s: float = STABILIZE_POLL_S,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[bool, dict[str, Any], float]:
    """Wait until macOS memory pressure, free %, swap slope, and GPU actually stabilize."""
    started = time.monotonic()
    consecutive_stable = 0
    prev_swap: float | None = None
    last_sample: dict[str, Any] = {}

    on_status("optimizing_memory", "Optimizing memory", {"waitedSeconds": 0.0})

    while True:
        check_cancel()
        waited = time.monotonic() - started
        try:
            sample = sampler()
        except GateStop:
            sample = {"free_pct": 0, "vm_pressure_level": 4, "swap_mib": prev_swap or 0.0}
        try:
            gpu_pct = int(gpu_reader())
        except GateStop:
            gpu_pct = 0

        free_pct = int(sample.get("free_pct", 0))
        vm_lvl = int(sample.get("vm_pressure_level", 1))
        swap_mib = float(sample.get("swap_mib", 0.0))
        swap_delta = (swap_mib - prev_swap) if prev_swap is not None else 0.0
        prev_swap = swap_mib

        last_sample = {
            "freePct": free_pct,
            "vmPressureLevel": vm_lvl,
            "swapMib": round(swap_mib, 2),
            "swapDeltaMib": round(swap_delta, 2),
            "gpuPct": gpu_pct,
            "waitedSeconds": round(waited, 1),
        }

        min_free = 28 if waited < 30.0 else 25
        is_stable = (
            vm_lvl == 1
            and free_pct >= min_free
            and gpu_pct <= 20
            and swap_delta <= 16.0
        )
        if is_stable:
            consecutive_stable += 1
        else:
            consecutive_stable = 0

        on_status("waiting_for_memory", "Waiting for memory", last_sample)

        if consecutive_stable >= 2:
            return True, last_sample, round(waited, 2)
        if waited >= timeout_s:
            return False, last_sample, round(waited, 2)

        sleep_fn(poll_s)


def build_manual_intervention_error(
    reason: str,
    *,
    state: dict[str, Any],
    completed_chunks: int,
    total_chunks: int,
    last_sample: dict[str, Any] | None = None,
) -> StudioError:
    err = StudioError(
        "manual_intervention_required",
        f"Manual intervention required: {reason}. {completed_chunks} of {total_chunks} chunks are safely checkpointed and can be resumed.",
    )
    err.diagnostics = {
        "category": "manual_intervention_required",
        "manualInterventionRequired": True,
        "synthesisResumable": True,
        "reason": reason,
        "completedChunks": completed_chunks,
        "remainingChunks": max(0, total_chunks - completed_chunks),
        "recycleCount": state.get("recycleCount", 0),
        "maxRecyclesPerJob": state.get("maxRecyclesPerJob", DEFAULT_MAX_RECYCLES_PER_JOB),
        "consecutiveNoProgressRestarts": state.get("consecutiveNoProgressRestarts", 0),
        "jobInitialSwapMib": state.get("jobInitialSwapMib"),
        "lastMemorySample": last_sample,
        "log": "synthesis.log",
    }
    return err


def supervise_adaptive_worker(
    *,
    worker_kind: str,
    state_dir: Path,
    total_units: int,
    read_completed: Callable[[], int],
    run_worker: Callable[[], Any],
    check_cancel: Callable[[], None],
    on_status: Callable[[str, str, dict[str, Any]], None] | None = None,
    stabilizer: Callable[..., tuple[bool, dict[str, Any], float]] = wait_for_memory_stabilization,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Any:
    """Unified adaptive low-memory worker supervisor for TTS, Whisper, and Qwen3-ASR.

    Preserves job-wide safety accounting in `supervisor-state.json` (never resets
    `jobInitialSwapMib`), enforces bounded recycles and no-progress detection, waits
    for actual macOS memory stabilization, preserves cancellation, and never repeats
    committed checkpoints/receipts.
    """
    sup = load_supervisor_state(state_dir)
    emit = on_status or (lambda *_: None)

    while True:
        check_cancel()
        before_offset = read_completed()
        if sup["workerRuns"] > 0:
            info = {
                "workerKind": worker_kind,
                "recycleCount": sup["recycleCount"],
                "maxRecycles": sup["maxRecyclesPerJob"],
                "completedUnits": before_offset,
                "totalUnits": total_units,
                "reason": sup.get("lastReason"),
            }
            emit("restarting_worker", "Restarting inference worker", info)
            emit("resuming_checkpoint", "Resuming from checkpoint", info)

        sup["workerRuns"] += 1
        save_supervisor_state(state_dir, sup)
        append_memory_telemetry(state_dir, {
            "event": "worker_start",
            "workerKind": worker_kind,
            "workerRun": sup["workerRuns"],
            "recycleCount": sup["recycleCount"],
            "offset": before_offset,
            "totalUnits": total_units,
        })

        try:
            return run_worker()
        except StudioError as err:
            diag = getattr(err, "diagnostics", None) or {}
            cat = diag.get("category")
            if cat not in {"worker_recycle", "resource_gate"}:
                raise

            after_offset = read_completed()
            made_progress = after_offset > before_offset
            is_proactive = (cat == "worker_recycle")
            reason = diag.get("recycleReason") or diag.get("originalMessage") or str(err)

            sup["recycleCount"] += 1
            if is_proactive:
                sup["proactiveRecycles"] += 1
            else:
                sup["reactiveRecycles"] += 1
            sup["consecutiveNoProgressRestarts"] = 0 if made_progress else (sup["consecutiveNoProgressRestarts"] + 1)
            sup["lastReason"] = reason
            sup["history"] = (sup.get("history") or [])[-31:] + [{
                "ts": round(time.time(), 3),
                "workerKind": worker_kind,
                "workerRun": sup["workerRuns"],
                "category": cat,
                "reason": reason,
                "beforeOffset": before_offset,
                "afterOffset": after_offset,
                "madeProgress": made_progress,
            }]
            save_supervisor_state(state_dir, sup)
            append_memory_telemetry(state_dir, {
                "event": "worker_exit",
                "workerKind": worker_kind,
                "workerRun": sup["workerRuns"],
                "recycleCount": sup["recycleCount"],
                "category": cat,
                "reason": reason,
                "beforeOffset": before_offset,
                "afterOffset": after_offset,
                "madeProgress": made_progress,
            })

            if sup["recycleCount"] > sup["maxRecyclesPerJob"]:
                emit("manual_intervention_required", "Manual intervention required", {
                    "workerKind": worker_kind, "completedUnits": after_offset, "totalUnits": total_units,
                })
                raise build_manual_intervention_error(
                    f"Reached maximum bounded worker recycles ({sup['maxRecyclesPerJob']})",
                    state=sup, completed_chunks=after_offset, total_chunks=total_units,
                ) from err

            if sup["consecutiveNoProgressRestarts"] >= sup["maxConsecutiveNoProgress"]:
                emit("manual_intervention_required", "Manual intervention required", {
                    "workerKind": worker_kind, "completedUnits": after_offset, "totalUnits": total_units,
                })
                raise build_manual_intervention_error(
                    f"No {worker_kind} progress across {sup['consecutiveNoProgressRestarts']} consecutive memory recoveries",
                    state=sup, completed_chunks=after_offset, total_chunks=total_units,
                ) from err

            backoff_idx = max(0, min(len(BACKOFF_SCHEDULE_S) - 1, sup["consecutiveNoProgressRestarts"]))
            backoff_s = 5.0 if is_proactive else BACKOFF_SCHEDULE_S[backoff_idx]
            rem = backoff_s
            while rem > 0:
                check_cancel()
                step = min(1.0, rem)
                sleep_fn(step)
                rem -= step

            def _on_mem_status(sub_state: str, label: str, info: dict[str, Any]) -> None:
                emit(sub_state, label, {
                    "workerKind": worker_kind,
                    "recycleCount": sup["recycleCount"],
                    "maxRecycles": sup["maxRecyclesPerJob"],
                    "completedUnits": after_offset,
                    "totalUnits": total_units,
                    "reason": reason,
                    **info,
                })

            stabilized, last_sample, waited_s = stabilizer(
                check_cancel=check_cancel,
                on_status=_on_mem_status,
            )

            job_swap_growth = (
                float(last_sample.get("swapMib", 0.0)) - float(sup.get("jobInitialSwapMib", 0.0))
                if last_sample
                else 0.0
            )
            ceiling_breached = (
                job_swap_growth > float(sup.get("jobEmergencySwapCeilingMib", JOB_EMERGENCY_SWAP_CEILING_MIB))
                and int(last_sample.get("freePct", 100)) < 22
            )
            if not stabilized or ceiling_breached:
                fail_reason = (
                    f"Job-wide swap remains above emergency ceiling (+{job_swap_growth:.0f} MiB) after worker exit"
                    if ceiling_breached
                    else f"System memory did not stabilize within {waited_s:.0f}s"
                )
                append_memory_telemetry(state_dir, {
                    "event": "manual_intervention",
                    "workerKind": worker_kind,
                    "reason": fail_reason,
                    "offset": after_offset,
                    "lastSample": last_sample,
                    "jobSwapGrowthMib": round(job_swap_growth, 2),
                })
                emit("manual_intervention_required", "Manual intervention required", {
                    "workerKind": worker_kind, "completedUnits": after_offset, "totalUnits": total_units,
                })
                raise build_manual_intervention_error(
                    fail_reason, state=sup, completed_chunks=after_offset,
                    total_chunks=total_units, last_sample=last_sample,
                ) from err

            append_memory_telemetry(state_dir, {
                "event": "stabilized",
                "workerKind": worker_kind,
                "workerRun": sup["workerRuns"],
                "recycleCount": sup["recycleCount"],
                "offset": after_offset,
                "waitedS": waited_s,
                "lastSample": last_sample,
            })


def current_process_rss_mb() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024**2), 2)
