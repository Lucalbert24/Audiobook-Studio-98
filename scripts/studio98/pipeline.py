"""Resumable narration, book verification and assembly."""
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import partial
import gc
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time

from studio98.text import atomic_json, load_json, sha
from studio98.manifest import checked_manifest, digest, initialize
from studio98.book import AssemblyProof, RATE, assemble, checkpoint, final_verified, make_plan, processed_checkpoint, save_audio, save_processed_audio, temporary_file
from studio98.engine import InvalidOutput
from studio98.runtime import GateStop, mlx_lease, python, thermal_status
from studio98.supervisor import (
    BACKOFF_SCHEDULE_S,
    WORKER_RECYCLE_EXIT_CODE,
    WorkerRecycleRequested,
    append_memory_telemetry,
    build_manual_intervention_error,
    current_process_rss_mb,
    load_supervisor_state,
    save_supervisor_state,
    should_proactively_recycle,
    supervise_adaptive_worker,
    wait_for_memory_stabilization,
)
from studio98 import voxtral
from studio98.store import StudioError


def narration_identity(config):
    return voxtral.identity(config)


def narration_counter(config):
    return len


def narration_factory(config, guard):
    return voxtral.StudioVoxtral(config, guard)


def cancel_guard(store, ident, guard, force=False):
    store.check_cancel(ident)
    guard(force)


def wrap_cancel_guard(store, ident, guard):
    """Wrap a host memory guard with cancellation checking while preserving phase/summary API."""
    def checked(force=False):
        store.check_cancel(ident)
        guard(force)

    if hasattr(guard, "enter_phase"):
        checked.enter_phase = guard.enter_phase
    if hasattr(guard, "summary"):
        checked.summary = guard.summary
    return checked


def group_receipt(directory, offset):
    return directory / "groups" / f"{offset:07}.json"


def pcm_hash(audio):
    import hashlib
    import numpy as np
    return hashlib.sha256(np.asarray(audio, dtype="<f4").tobytes()).hexdigest()


def read_groups(directory, manifest):
    receipts, index = [], 0
    rows = manifest["chunks"]
    width = manifest["config"]["batch"]
    while (path := group_receipt(directory, index)).is_file():
        record = load_json(path)
        match = rows[index:index + width]
        if not match or record["manifest"] != manifest["id"] or record["ids"] != [r["id"] for r in match]:
            raise StudioError("checkpoint_conflict", "Stored synthesis group differs from the frozen source.")
        for row, expected in zip(match, record["wavs"], strict=True):
            _, saved = checkpoint(directory, row, manifest["id"])
            if saved is None or saved["sha256"] != expected:
                # A verified recovery can supersede individual WAVs after synthesis.
                folder = directory / "recovery" / f"{row['id']:07}"
                history = folder / "acceptance.json"
                if not history.is_file() or saved is None:
                    raise StudioError("checkpoint_conflict", "A committed waveform is missing or changed.")
                decision = load_json(history)
                if decision["original"] != expected or decision["selected"] != saved["sha256"]:
                    raise StudioError("checkpoint_conflict", "Recovery evidence disagrees with a committed waveform.")
        receipts.append(record)
        index += len(match)
    if {p.name for p in (directory / "groups").glob("*.json")} != {
            group_receipt(directory, start).name for start in range(0, index, width)}:
        raise StudioError("checkpoint_conflict", "Synthesis checkpoints have a gap.")
    return receipts, index


def render_group(engine, directory, manifest, rows, *, on_chunk_committed=None):
    import soundfile as sf
    from studio98.book import waveform

    saved, pending = {}, {}
    for row in rows:
        path, record = checkpoint(directory, row, manifest["id"])
        if record:
            prior, rate = sf.read(path, dtype="float32")
            if rate != RATE or waveform(prior)["samples"] != record["samples"]:
                raise StudioError("checkpoint_conflict", "A partial checkpoint has inconsistent audio.")
            saved[row["id"]] = record
            continue
        if path.with_suffix(".json").exists():
            raise StudioError("checkpoint_conflict", "A partial checkpoint failed its checksum.")
        if path.is_file():
            orphan = directory / "uncommitted-wav" / f"{row['id']:07}-{sha(path)}.wav"
            if not orphan.exists():
                temporary_file(orphan, lambda target: shutil.copyfile(path, target))
        pending[row["id"]] = row

    if pending:
        from studio98.nonspeech import classify_non_speech, render_deterministic_pause
        from studio98.normalize import normalize_for_narration

        lang = manifest["config"].get("language", "it")
        to_render = []
        for row in pending.values():
            spoken = row.get("spoken_text") or normalize_for_narration(row["text"], lang)["spoken"]
            ns = row.get("non_speech") or classify_non_speech(spoken, lang)
            if ns and ns["action"] == "silence":
                pause_pcm = render_deterministic_pause(ns["pause_ms"], RATE)
                saved[row["id"]] = save_audio(directory, row, manifest["id"],
                                              pause_pcm, 0, "deterministic_pause")
            else:
                render_text = ns["spoken"] if ns and ns.get("spoken") else spoken
                to_render.append({**row, "text": render_text})
        if to_render:
            for output in engine.render(to_render, len(to_render), 1):
                if output.id not in pending or output.id in saved:
                    raise InvalidOutput("Missing, duplicate or unassigned narration output")
                saved[output.id] = save_audio(directory, pending[output.id], manifest["id"],
                                              output.audio, output.frames, "studio")
                if on_chunk_committed is not None:
                    wav_path = directory / "wav" / f"{output.id:07}.wav"
                    on_chunk_committed(pending[output.id], wav_path, saved[output.id])
    if len(saved) != len(rows):
        raise InvalidOutput("The narration engine returned an incomplete group")
    return [saved[r["id"]] for r in rows]


def synthesise(store, ident, directory, manifest, preview, *, factory=narration_factory, lease=mlx_lease, on_chunk_committed=None):
    rows = manifest["chunks"]
    groups, offset = read_groups(directory, manifest)
    preview_samples = sum(g["samples"] for g in groups)
    if offset == len(rows) or (preview and preview_samples >= 45 * RATE):
        return groups
    before_thermal = thermal_status()
    use_adaptive = bool(manifest["config"].get("adaptive_memory"))
    lease_cm = lease(adaptive=use_adaptive) if lease is mlx_lease else lease()
    with lease_cm as (guard, samples):
        checked = wrap_cancel_guard(store, ident, guard)
        engine = factory(manifest["config"], checked)
        try:
            if groups:
                engine.restore_rng(groups[-1]["rng"])
            directory.joinpath("groups").mkdir(exist_ok=True)
            worker_chunks = 0
            worker_speeds = []
            while offset < len(rows) and (not preview or preview_samples < 45 * RATE):
                checked()
                batch = rows[offset:offset + manifest["config"]["batch"]]
                started = time.monotonic()
                try:
                    records = render_group(engine, directory, manifest, batch, on_chunk_committed=on_chunk_committed)
                except GateStop as gate_err:
                    append_memory_telemetry(directory, {
                        "event": "gate_stop",
                        "offset": offset,
                        "totalChunks": len(rows),
                        "chunkIds": [r["id"] for r in batch],
                        "mlxActiveMb": round(engine.mx.get_active_memory() / (1024**2), 2),
                        "mlxCacheMb": round(engine.mx.get_cache_memory() / (1024**2), 2),
                        "mlxPeakMb": round(engine.mx.get_peak_memory() / (1024**2), 2),
                        "rssPeakMb": current_process_rss_mb(),
                        "gcObjects": len(gc.get_objects()),
                        "error": str(gate_err),
                        "telemetry": gate_err.telemetry,
                    })
                    raise
                if not manifest["config"].get("low_memory") and engine.mx.get_cache_memory() > manifest["config"].get("cache_bytes", 384 * 1024**2):
                    engine.clear()
                group_s = time.monotonic() - started
                group_chars = sum(len(r["text"]) for r in batch)
                group_cps = group_chars / max(1e-6, group_s)
                worker_chunks += len(batch)
                worker_speeds.append(group_cps)
                record = {"manifest": manifest["id"], "ids": [r["id"] for r in batch], "rng": engine.rng_state(),
                          "wavs": [r["sha256"] for r in records], "samples": sum(r["samples"] for r in records),
                          "words": sum(len(r["text"].split()) for r in batch),
                          "chars": group_chars, "seconds": group_s,
                          "cacheBytes": engine.mx.get_cache_memory(), "activeBytes": engine.mx.get_active_memory(),
                          "peakBytes": engine.mx.get_peak_memory()}
                atomic_json(group_receipt(directory, offset), record)
                if record["peakBytes"] > 8 * 1024**3:
                    raise StudioError("memory_pressure", "The model exceeded the Studio MLX memory limit.")
                groups.append(record)
                preview_samples += record["samples"]
                offset += len(batch)
                elapsed = sum(g["seconds"] for g in groups)
                speed = sum(g["chars"] for g in groups) / elapsed
                remaining = sum(len(r["text"]) for r in rows[offset:])
                latest_host = samples[-1] if samples else {}
                g_sum = guard.summary() if hasattr(guard, "summary") else {}
                rolling_cps = sum(worker_speeds[-5:]) / len(worker_speeds[-5:])
                initial_cps = sum(worker_speeds[:5]) / len(worker_speeds[:5])
                append_memory_telemetry(directory, {
                    "event": "group",
                    "offset": offset,
                    "totalChunks": len(rows),
                    "chunkIds": record["ids"],
                    "chars": group_chars,
                    "seconds": round(group_s, 3),
                    "charsPerSec": round(group_cps, 2),
                    "rollingCharsPerSec": round(rolling_cps, 2),
                    "phase": g_sum.get("phase"),
                    "postLoadFreePct": g_sum.get("postLoadFreePct"),
                    "postLoadSwapMib": g_sum.get("postLoadSwapMib"),
                    "mlxActiveMb": round(record["activeBytes"] / (1024**2), 2),
                    "mlxCacheMb": round(record["cacheBytes"] / (1024**2), 2),
                    "mlxPeakMb": round(record["peakBytes"] / (1024**2), 2),
                    "rssPeakMb": current_process_rss_mb(),
                    "gcObjects": len(gc.get_objects()),
                    "freePct": latest_host.get("free_pct"),
                    "vmPressureLevel": latest_host.get("vm_pressure_level"),
                    "swapMib": round(latest_host["swap_mib"], 2) if "swap_mib" in latest_host else None,
                    "loadSwapGrowthMib": g_sum.get("loadSwapGrowthMib"),
                    "inferenceSwapGrowthMib": g_sum.get("inferenceSwapGrowthMib"),
                    "totalSwapGrowthMib": g_sum.get("totalSwapGrowthMib"),
                    "accelerator": engine.stats().get("accelerator") if hasattr(engine, "stats") else None,
                })
                store.progress(ident, "synthesizing", subState="synthesizing", stageLabel="Synthesizing",
                               progress=12 + 62 * offset / len(rows), completedChunks=offset,
                               totalChunks=len(rows), currentChapter=batch[-1]["chapter"], chapterTitle=batch[-1]["title"],
                               totalChapters=rows[-1]["chapter"], elapsedSeconds=elapsed,
                               throughputCharsPerSec=speed, etaSeconds=remaining / speed if speed else None)
                if use_adaptive and offset < len(rows) and (not preview or preview_samples < 45 * RATE):
                    recycle, reason = should_proactively_recycle(
                        host_sample=latest_host,
                        guard_summary=g_sum,
                        chunks_in_worker=worker_chunks,
                        initial_chars_per_sec=initial_cps if len(worker_speeds) >= 5 else None,
                        rolling_chars_per_sec=rolling_cps if len(worker_speeds) >= 5 else None,
                    )
                    if recycle:
                        append_memory_telemetry(directory, {
                            "event": "proactive_recycle",
                            "offset": offset,
                            "totalChunks": len(rows),
                            "reason": reason,
                            "guardSummary": g_sum,
                            "mlxActiveMb": round(record["activeBytes"] / (1024**2), 2),
                            "mlxPeakMb": round(record["peakBytes"] / (1024**2), 2),
                        })
                        raise WorkerRecycleRequested(reason or "proactive_memory_recycle", g_sum)
        finally:
            resources = {**engine.stats(), "host_samples": samples,
                         "thermalBefore": before_thermal, "thermalAfter": thermal_status()}
            atomic_json(directory / "resources.json", resources)
            history = directory / "resource-history"
            history.mkdir(exist_ok=True)
            atomic_json(history / f"{time.time_ns()}.json", resources)
            engine.clear()
    return groups


def render_postprocess(directory, manifest, postprocess_id):
    import soundfile as sf
    from studio98.postprocess import apply_postprocess

    if not postprocess_id or postprocess_id == "none":
        return
    for row in manifest["chunks"]:
        wav, raw_rec = checkpoint(directory, row, manifest["id"])
        if raw_rec is None:
            raise StudioError("missing_chunk", "Post-processing requires verified raw synthesis checkpoints.")
        _, existing = processed_checkpoint(directory, row, manifest["id"], postprocess_id, raw_rec["sha256"])
        if existing is not None:
            continue
        audio, rate = sf.read(wav, dtype="float32")
        if rate != RATE:
            raise StudioError("invalid_chunk", f"Unexpected sample rate {rate} in chunk {row['id']}.")
        is_pause = raw_rec.get("attempt") == "deterministic_pause"
        processed = audio if is_pause else apply_postprocess(audio, RATE, postprocess_id)
        save_processed_audio(directory, row, manifest["id"], postprocess_id, raw_rec["sha256"], processed, is_pause=is_pause)


def preview_artifact(directory, manifest, postprocess_id="none"):
    import numpy as np
    import soundfile as sf
    from studio98.postprocess import apply_postprocess

    postprocess_id = postprocess_id or "none"
    path = directory / "preview.wav"
    receipt = directory / "preview.json"
    if receipt.is_file() and path.is_file():
        saved = load_json(receipt)
        if saved["manifest"] == manifest["id"] and saved.get("postprocess", "none") == postprocess_id and saved["sha256"] == sha(path):
            return saved
    frames = 0

    def write(pending):
        nonlocal frames
        with sf.SoundFile(pending, "w", samplerate=RATE, channels=1, subtype="PCM_16", format="WAV") as handle:
            rows = manifest["chunks"]
            for index, row in enumerate(rows):
                wav, check = checkpoint(directory, row, manifest["id"])
                if not check or frames >= 45 * RATE:
                    break
                audio, _ = sf.read(wav, dtype="float32", frames=45 * RATE - frames)
                if postprocess_id != "none" and check.get("attempt") != "deterministic_pause":
                    audio = apply_postprocess(audio, RATE, postprocess_id)
                handle.write(audio)
                frames += audio.size
                if row["boundary"] == 9 and index + 1 < len(rows) and rows[index + 1]["chapter"] == row["chapter"]:
                    _, following = checkpoint(directory, rows[index + 1], manifest["id"])
                    if following:
                        pause = max(0, round((manifest["config"]["paragraph_ms"] / 1000 -
                                    (check.get("trailing_quiet_s") or 0.0) - (following.get("leading_quiet_s") or 0.0)) * RATE))
                        take = min(pause, 45 * RATE - frames)
                        handle.write(np.zeros(take, dtype=np.float32))
                        frames += take
        if not frames:
            raise StudioError("invalid_preview", "No preview audio was rendered.")

    temporary_file(path, write)
    data = {"size": path.stat().st_size, "sha256": sha(path), "filename": "Narrator preview.wav",
            "durationSeconds": frames / RATE, "manifest": manifest["id"], "postprocess": postprocess_id}
    atomic_json(receipt, data)
    return data


def windows(directory, manifest, target, ids=None, *, originals=False, postprocess_id="none"):
    target.joinpath("windows").mkdir(parents=True, exist_ok=True)
    records = []
    for row in manifest["chunks"]:
        if ids is not None and row["id"] not in ids:
            continue
        if originals:
            from studio98.recovery import original_checkpoint
            wav, saved = original_checkpoint(directory, row, manifest)
        elif postprocess_id and postprocess_id != "none":
            _, raw_rec = checkpoint(directory, row, manifest["id"])
            if raw_rec is None:
                raise StudioError("missing_chunk", "A verification window has no valid raw audio.")
            wav, saved = processed_checkpoint(directory, row, manifest["id"], postprocess_id, raw_rec["sha256"])
        else:
            wav, saved = checkpoint(directory, row, manifest["id"])
        if saved is None:
            raise StudioError("missing_chunk", "A verification window has no valid audio.")
        filename = f'{row["id"]:07}-{saved["sha256"]}.wav'
        destination = target / "windows" / filename
        if not destination.is_file() or sha(destination) != saved["sha256"]:
            temporary_file(destination, lambda path: shutil.copyfile(wav, path))
        win_row = {"chapter": row["id"], "sourceChapter": row["chapter"], "start": row["start"],
                   "end": row["end"], "text": row["text"], "file": filename, "sha256": saved["sha256"],
                   "seconds": saved["seconds"], "flags": saved.get("flags", [])}
        if row.get("normalizer"):
            win_row["normalizer"] = row["normalizer"]
            win_row["spoken_text"] = row.get("spoken_text") or row["text"]
        records.append(win_row)
    cfg = manifest.get("config") or {}
    is_adaptive = bool(cfg.get("adaptive_memory"))
    execution_profile = (
        "low-memory-4bit" if is_adaptive
        else ("low-memory-6bit" if cfg.get("low_memory") else "standard")
    )
    atomic_json(target / "windows.json", {
        "language": cfg["language"],
        "manifest": manifest["id"],
        "postprocess": postprocess_id or "none",
        "executionProfile": execution_profile,
        "config": {
            "language": cfg["language"],
            "adaptive_memory": is_adaptive,
            "low_memory": bool(cfg.get("low_memory")),
            "executionProfile": execution_profile,
            **({"whisper_backend": cfg["whisper_backend"]} if cfg.get("whisper_backend") else {}),
            **({"allow_backend_fallback": bool(cfg["allow_backend_fallback"])} if "allow_backend_fallback" in cfg else {}),
            **({"whispercpp_server": cfg["whispercpp_server"]} if cfg.get("whispercpp_server") else {}),
            **({"whispercpp_model": cfg["whispercpp_model"]} if cfg.get("whispercpp_model") else {}),
        },
        "windows": records,
    })
    return records


def process_stage(store, ident, args, log_path, code, message, python=None, on_poll=None, idle_seconds=None, heartbeat=None):
    command = [str(python or sys.executable), "-B", "-m", "studio98.cli", *map(str, args)]
    log_location = str(log_path.relative_to(store.directory(ident)))
    with log_path.open("ab") as log:
        initial_size = log.tell()
        proc = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        last_progress = time.monotonic()
        last_size = (log_path.stat().st_size, heartbeat() if heartbeat else None)
        try:
            while proc.poll() is None:
                store.check_cancel(ident)
                size = (log_path.stat().st_size, heartbeat() if heartbeat else None)
                if size != last_size:
                    last_progress, last_size = time.monotonic(), size
                if idle_seconds is not None and time.monotonic() - last_progress >= idle_seconds:
                    error = StudioError("recognizer_stalled" if code == "recognizer_failed" else code, f"No subprocess progress for {idle_seconds} seconds.")
                    error.diagnostics = {"log": log_location, "category": "inactivity"}
                    raise error
                if on_poll:
                    on_poll()
                try:
                    proc.wait(1)
                except subprocess.TimeoutExpired:
                    pass
            if on_poll:
                on_poll()
            if proc.returncode:
                with log_path.open("rb") as diagnostics:
                    diagnostics.seek(max(initial_size, log_path.stat().st_size - 8192))
                    lines = diagnostics.read().decode("utf-8", "replace").splitlines()
                error = StudioError(code, message)
                error.diagnostics = {"log": log_location, "exitStatus": proc.returncode}
                if proc.returncode == WORKER_RECYCLE_EXIT_CODE:
                    error.diagnostics["category"] = "worker_recycle"
                    for line in reversed(lines):
                        if line.startswith("STUDIO98_WORKER_RECYCLE: "):
                            error.diagnostics["recycleReason"] = line.split(": ", 1)[1]
                            break
                else:
                    for line in reversed(lines):
                        if line.startswith("studio98.runtime.GateStop: "):
                            error.diagnostics.update(category="resource_gate", originalMessage=line.split(": ", 1)[1])
                            break
                raise error
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(8)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()


def directory_stamp(path):
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return None


def isolated_synthesis(
    store,
    ident,
    directory,
    manifest,
    preview,
    *,
    stage_runner=process_stage,
    stabilizer=wait_for_memory_stabilization,
    sleep_fn=time.sleep,
):
    groups, before = read_groups(directory, manifest)
    total_chunks = len(manifest["chunks"])
    if before >= total_chunks or (preview and sum(g["samples"] for g in groups) >= 45 * RATE):
        return groups

    args = ["synth", "--state", store.root, ident]
    if preview:
        args.append("--preview")

    # Keep Mac mini 6-bit (adaptive_memory=False) production behavior 100% unchanged.
    if not manifest["config"].get("adaptive_memory"):
        stage_runner(store, ident, args, directory / "synthesis.log", "synthesis_failed",
                     "Synthesis stopped. Complete groups and diagnostics are retained.",
                     python=python("tts"),
                     idle_seconds=900, heartbeat=lambda: directory_stamp(directory / "groups"))
        return read_groups(directory, manifest)[0]

    # Adaptive Synthesis Supervisor (8 GB 4-bit long-form reliability).
    sup = load_supervisor_state(directory)
    while True:
        store.check_cancel(ident)
        groups, before_offset = read_groups(directory, manifest)
        preview_samples = sum(g["samples"] for g in groups)
        if before_offset >= total_chunks or (preview and preview_samples >= 45 * RATE):
            return groups

        pct = 12 + 62 * before_offset / max(1, total_chunks)
        if sup["workerRuns"] > 0:
            store.progress(
                ident, "synthesizing",
                subState="restarting_worker",
                stageLabel="Restarting inference worker",
                progress=pct,
                completedChunks=before_offset,
                totalChunks=total_chunks,
                recoveryInfo={
                    "recycleCount": sup["recycleCount"],
                    "maxRecycles": sup["maxRecyclesPerJob"],
                    "completedChunks": before_offset,
                    "totalChunks": total_chunks,
                    "reason": sup.get("lastReason"),
                },
            )
            store.progress(
                ident, "synthesizing",
                subState="resuming_checkpoint",
                stageLabel="Resuming from checkpoint",
                progress=pct,
                completedChunks=before_offset,
                totalChunks=total_chunks,
                recoveryInfo={
                    "recycleCount": sup["recycleCount"],
                    "maxRecycles": sup["maxRecyclesPerJob"],
                    "completedChunks": before_offset,
                    "totalChunks": total_chunks,
                },
            )

        sup["workerRuns"] += 1
        save_supervisor_state(directory, sup)
        append_memory_telemetry(directory, {
            "event": "worker_start",
            "workerRun": sup["workerRuns"],
            "recycleCount": sup["recycleCount"],
            "offset": before_offset,
            "totalChunks": total_chunks,
        })

        try:
            stage_runner(store, ident, args, directory / "synthesis.log", "synthesis_failed",
                         "Synthesis stopped. Complete groups and diagnostics are retained.",
                         python=python("tts"),
                         idle_seconds=900, heartbeat=lambda: directory_stamp(directory / "groups"))
            return read_groups(directory, manifest)[0]
        except StudioError as err:
            diag = getattr(err, "diagnostics", None) or {}
            cat = diag.get("category")
            if cat not in {"worker_recycle", "resource_gate"}:
                raise

            after_groups, after_offset = read_groups(directory, manifest)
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
                "workerRun": sup["workerRuns"],
                "category": cat,
                "reason": reason,
                "beforeOffset": before_offset,
                "afterOffset": after_offset,
                "madeProgress": made_progress,
            }]
            save_supervisor_state(directory, sup)
            append_memory_telemetry(directory, {
                "event": "worker_exit",
                "workerRun": sup["workerRuns"],
                "recycleCount": sup["recycleCount"],
                "category": cat,
                "reason": reason,
                "beforeOffset": before_offset,
                "afterOffset": after_offset,
                "madeProgress": made_progress,
            })

            if sup["recycleCount"] > sup["maxRecyclesPerJob"]:
                store.progress(ident, "synthesizing", subState="manual_intervention_required",
                               stageLabel="Manual intervention required",
                               progress=12 + 62 * after_offset / max(1, total_chunks),
                               completedChunks=after_offset, totalChunks=total_chunks)
                raise build_manual_intervention_error(
                    f"Reached maximum bounded worker recycles ({sup['maxRecyclesPerJob']})",
                    state=sup, completed_chunks=after_offset, total_chunks=total_chunks,
                ) from err

            if sup["consecutiveNoProgressRestarts"] >= sup["maxConsecutiveNoProgress"]:
                store.progress(ident, "synthesizing", subState="manual_intervention_required",
                               stageLabel="Manual intervention required",
                               progress=12 + 62 * after_offset / max(1, total_chunks),
                               completedChunks=after_offset, totalChunks=total_chunks)
                raise build_manual_intervention_error(
                    f"No synthesis progress across {sup['consecutiveNoProgressRestarts']} consecutive memory recoveries",
                    state=sup, completed_chunks=after_offset, total_chunks=total_chunks,
                ) from err

            # Bounded backoff with cancellation polling
            backoff_idx = max(0, min(len(BACKOFF_SCHEDULE_S) - 1, sup["consecutiveNoProgressRestarts"]))
            backoff_s = 5.0 if is_proactive else BACKOFF_SCHEDULE_S[backoff_idx]
            rem = backoff_s
            while rem > 0:
                store.check_cancel(ident)
                step = min(1.0, rem)
                sleep_fn(step)
                rem -= step

            # Wait for actual macOS memory stabilization
            def _on_mem_status(sub_state: str, label: str, info: dict):
                store.progress(
                    ident, "synthesizing",
                    subState=sub_state,
                    stageLabel=label,
                    progress=12 + 62 * after_offset / max(1, total_chunks),
                    completedChunks=after_offset,
                    totalChunks=total_chunks,
                    recoveryInfo={
                        "recycleCount": sup["recycleCount"],
                        "maxRecycles": sup["maxRecyclesPerJob"],
                        "completedChunks": after_offset,
                        "totalChunks": total_chunks,
                        "reason": reason,
                        **info,
                    },
                )

            stabilized, last_sample, waited_s = stabilizer(
                check_cancel=lambda: store.check_cancel(ident),
                on_status=_on_mem_status,
            )

            # Job-wide emergency swap ceiling check across restarts (never reset baseline to bypass).
            job_swap_growth = (
                float(last_sample.get("swapMib", 0.0)) - float(sup.get("jobInitialSwapMib", 0.0))
                if last_sample
                else 0.0
            )
            ceiling_breached = (
                job_swap_growth > float(sup.get("jobEmergencySwapCeilingMib", 2560.0))
                and int(last_sample.get("freePct", 100)) < 22
            )
            if not stabilized or ceiling_breached:
                fail_reason = (
                    f"Job-wide swap remains above emergency ceiling (+{job_swap_growth:.0f} MiB) after worker exit"
                    if ceiling_breached
                    else f"System memory did not stabilize within {waited_s:.0f}s"
                )
                append_memory_telemetry(directory, {
                    "event": "manual_intervention",
                    "reason": fail_reason,
                    "offset": after_offset,
                    "lastSample": last_sample,
                    "jobSwapGrowthMib": round(job_swap_growth, 2),
                })
                store.progress(ident, "synthesizing", subState="manual_intervention_required",
                               stageLabel="Manual intervention required",
                               progress=12 + 62 * after_offset / max(1, total_chunks),
                               completedChunks=after_offset, totalChunks=total_chunks)
                raise build_manual_intervention_error(
                    fail_reason, state=sup, completed_chunks=after_offset,
                    total_chunks=total_chunks, last_sample=last_sample,
                ) from err

            append_memory_telemetry(directory, {
                "event": "stabilized",
                "workerRun": sup["workerRuns"],
                "recycleCount": sup["recycleCount"],
                "offset": after_offset,
                "waitedS": waited_s,
                "lastSample": last_sample,
            })


def score(
    store,
    ident,
    directory,
    peer=False,
    *,
    stage_runner=process_stage,
    stabilizer=wait_for_memory_stabilization,
    sleep_fn=time.sleep,
    whispercpp_server=None,
    precomputed_asr=None,
):
    from studio98.recognize import count_valid_receipts, resolve_adaptive_memory

    win_manifest = load_json(directory / "windows.json")
    win_cfg = win_manifest.get("config") or {}
    backend_fallback_meta = None
    if not peer and win_cfg.get("whisper_backend") == "whispercpp_coreml":
        from studio98.beta3_runtime import resolve_whispercpp_coreml, score_windows_with_whispercpp
        srv_bin, mod_path = resolve_whispercpp_coreml(win_cfg)
        if whispercpp_server is not None or (srv_bin is not None and mod_path is not None):
            return score_windows_with_whispercpp(
                directory, win_manifest, server=whispercpp_server, precomputed=precomputed_asr
            )
        if not win_cfg.get("allow_backend_fallback"):
            raise StudioError(
                "recognizer_unavailable",
                "Requested whispercpp_coreml backend is unavailable (server binary or Core ML model missing).",
            )
        backend_fallback_meta = {
            "requested": "whispercpp_coreml",
            "effective": "mlx-whisper",
            "reason": "coreml_runtime_or_model_unavailable",
        }

    exe = python("peer" if peer else "whisper")
    command = ["score", directory]
    if peer:
        command.append("--peer")
    expected = len(win_manifest["windows"])
    name = "matched-peer" if peer else "matched-whisper"
    progress_file = directory / (name + "-progress.json")
    progress_file.unlink(missing_ok=True)
    seen = -1
    use_adaptive = resolve_adaptive_memory(directory, win_manifest)
    log_path = directory / ("peer.log" if peer else "whisper.log")

    def progress():
        nonlocal seen
        done = load_json(progress_file)["completed"] if progress_file.is_file() else 0
        if done > seen and expected:
            seen = done
            checked = len(load_json(directory.parent / "windows.json")["windows"]) if peer else done
            total = checked if peer else expected
            store.progress(ident, "verifying", progress=(83 if peer else 75) + (1 if peer else 8) * done / expected,
                           verificationProgress=done / expected, verifiedChunks=checked,
                           verificationTotalChunks=total, recognizer="qwen-asr" if peer else "whisper")

    def _finalize_matched():
        res = load_json(directory / (name + ".json"))
        if backend_fallback_meta is not None:
            res = {
                **res,
                "requestedBackend": backend_fallback_meta["requested"],
                "effectiveBackend": backend_fallback_meta["effective"],
                "fallback": backend_fallback_meta,
            }
            atomic_json(directory / (name + ".json"), res)
        return res

    if not use_adaptive:
        stage_runner(store, ident, command, log_path,
                     "recognizer_failed", "The local recognizer did not finish. Check job diagnostics.",
                     python=exe, on_poll=progress if directory.name in {"verification", "secondary"} else None,
                     idle_seconds=900)
        return _finalize_matched()

    state_dir = store.directory(ident)

    def _on_status(sub_state, label, info):
        store.progress(
            ident, "verifying",
            subState=sub_state,
            stageLabel=label,
            progress=(83 if peer else 75) + (1 if peer else 8) * (info.get("completedUnits", 0) / max(1, expected)),
            recognizer="qwen-asr" if peer else "whisper",
            recoveryInfo=info,
        )

    supervise_adaptive_worker(
        worker_kind="peer" if peer else "whisper",
        state_dir=state_dir,
        total_units=expected,
        read_completed=lambda: count_valid_receipts(directory, peer=peer, expected_total=expected),
        run_worker=lambda: stage_runner(
            store, ident, command, log_path,
            "recognizer_failed", "The local recognizer did not finish. Check job diagnostics.",
            python=exe, on_poll=progress if directory.name in {"verification", "secondary"} else None,
            idle_seconds=900,
        ),
        check_cancel=lambda: store.check_cancel(ident),
        on_status=_on_status,
        stabilizer=stabilizer,
        sleep_fn=sleep_fn,
    )
    return _finalize_matched()


def stamp():
    return datetime.now(timezone.utc).isoformat()


def scan_audio(directory, manifest):
    from studio98.manifest import verify_checkpoints
    verify_checkpoints(directory, manifest)
    import soundfile as sf
    seen = {}
    for row in manifest["chunks"]:
        path, _ = checkpoint(directory, row, manifest["id"])
        digest = pcm_hash(sf.read(path, dtype="float32")[0])
        if digest in seen and row["text"] != seen[digest]:
            raise StudioError("duplicate_waveform", "Different source spans share the same audio.")
        seen[digest] = row["text"]


def verify_content(store, ident, directory, manifest, *, whispercpp_server=None, precomputed_raw=None):
    from studio98.recovery import recover, recovery_status
    from studio98.quality import screening, suspicion

    started = time.monotonic()
    target = directory / "verification"
    records = windows(directory, manifest, target, originals=True)
    primary = {
        row["chapter"]: row
        for row in score(store, ident, target, whispercpp_server=whispercpp_server, precomputed_asr=precomputed_raw)["segments"]
    }
    flagged = {row["chapter"] for row in records if suspicion(primary[row["chapter"]], row["flags"])}
    secondary = {}
    if flagged:
        desk = target / "secondary"
        windows(directory, manifest, desk, flagged, originals=True)
        secondary = {row["chapter"]: row for row in score(store, ident, desk, peer=True)["segments"]}
    issues, uncertain, rate_advisories = screening(records, primary, secondary, manifest["config"].get("language", "it"))
    problems = {issue["chunkId"] for issue in issues}
    decisions, recovered = recover(store, ident, directory, manifest, issues, len(primary))
    remaining = sorted(problems - recovered)
    screen = "needs_review" if remaining else "passed_with_warnings" if uncertain or rate_advisories else "passed"
    content = {"sourceComplete": True, "chapterStructureChecked": True, "waveformsChecked": True,
               "asrContentScreen": screen, "unresolved": remaining,
               "reviewIssues": [issue for issue in issues if issue["chunkId"] in remaining],
               "recognizerUncertaintyChunks": uncertain, "rateAdvisoryChunks": rate_advisories,
               "pronunciationVerified": False, "recovery": decisions,
               **recovery_status(len(primary), problems, recovered, remaining),
               "seconds": time.monotonic() - started, "windowManifestSha256": sha(target / "windows.json")}
    path = directory / "verification.json"
    if path.is_file():
        prior = directory / "verification" / "history" / (sha(path) + ".json")
        if not prior.is_file():
            temporary_file(prior, lambda pending: shutil.copyfile(path, pending))
    atomic_json(path, content)
    return content


def book_metadata(extracted, job):
    title = job["titleOverride"] or (
        extracted["title"] if extracted["title"] != "source" else Path(job["sourceName"]).stem
    )
    author = job["authorOverride"] or extracted["author"]
    return {"title": " ".join(title.split())[:300], "author": " ".join(author.split())[:300]}


def extract_cached(directory, source, expected):
    from studio98.ingest import ingest
    saved = directory / "extracted.json"
    cover = directory / "extracted.cover"
    if saved.is_file():
        value = load_json(saved)
        if value["source_sha256"] != expected:
            raise StudioError("source_conflict", "Cached extraction belongs to another source.")
        payload = cover.read_bytes() if value.get("coverSha256") else None
        if payload is not None and sha(cover) != value["coverSha256"]:
            raise StudioError("source_conflict", "Cached cover differs from extraction evidence.")
        analysis = directory / "chapter-analysis.json"
        if not analysis.is_file():
            atomic_json(analysis, value["analysis"])
        return {**value, "cover": payload}
    value = ingest(source)
    if value["source_sha256"] != expected:
        raise StudioError("source_conflict", "Source changed while extracting its chapters.")
    payload = value.pop("cover")
    if payload is not None:
        temporary_file(cover, lambda path: path.write_bytes(payload))
        value["coverSha256"] = sha(cover)
    atomic_json(saved, value)
    atomic_json(directory / "chapter-analysis.json", value["analysis"])
    return {**value, "cover": payload}


@dataclass(frozen=True)
class VerifiedReviewEvidence:
    """Genuinely validated review evidence snapshot produced only by validate_review_evidence."""

    job_id: str
    evidence_sha256: str
    audio_binding_sha256: str
    phase: str
    narrator_id: str
    postprocess_id: str
    verified: dict
    ordered_chunks: tuple[tuple[int, str, str], ...]


def audio_binding_snapshot(directory, manifest, job_id, narrator_id, postprocess_id, phase):
    """Compute canonical waveform binding digest and exact ordered chunk hashes ((id, raw_sha, out_sha), ...)."""
    if not isinstance(manifest, dict) or not manifest.get("id"):
        return None, None
    rows = []
    ordered = []
    effective_pp = "none" if phase == "raw" else (postprocess_id or "none")
    for row in manifest.get("chunks", []):
        _, raw_rec = checkpoint(directory, row, manifest["id"])
        if raw_rec is None:
            return None, None
        if phase == "raw" or effective_pp == "none":
            out_sha = raw_rec["sha256"]
        else:
            _, pp_rec = processed_checkpoint(directory, row, manifest["id"], effective_pp, raw_rec["sha256"])
            if pp_rec is None:
                return None, None
            out_sha = pp_rec["sha256"]
        rows.append([row["id"], raw_rec["sha256"], out_sha])
        ordered.append((int(row["id"]), raw_rec["sha256"], out_sha))
    return digest([job_id, manifest["id"], narrator_id or "", effective_pp, phase, rows]), tuple(ordered)


def audio_binding_sha256(directory, manifest, job_id, narrator_id, postprocess_id, phase):
    """Compute a deterministic digest binding review/verification evidence to exact chunk WAV bytes."""
    binding, _ = audio_binding_snapshot(directory, manifest, job_id, narrator_id, postprocess_id, phase)
    return binding


def archive_verification_snapshot(directory, evidence_path):
    """Persist an immutable copy of verification.json under verification/history/<sha>.json."""
    if not evidence_path.is_file():
        return None
    raw_bytes = evidence_path.read_bytes()
    ev_sha = hashlib.sha256(raw_bytes).hexdigest()
    history_dir = directory / "verification" / "history"
    history_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = history_dir / f"{ev_sha}.json"
    if not target.is_file():
        temporary_file(target, lambda path: path.write_bytes(raw_bytes))
    elif sha(target) != ev_sha:
        raise StudioError("artifact_conflict", "Archived verification history digest mismatch.")
    return ev_sha


def _verify_archived_raw_snapshot(directory, raw_sha):
    """Verify an archived raw verification snapshot exists by digest and passed/is valid."""
    if not isinstance(raw_sha, str) or not re.fullmatch(r"[a-f0-9]{64}", raw_sha):
        return False
    target = directory / "verification" / "history" / f"{raw_sha}.json"
    if not target.is_file() or sha(target) != raw_sha:
        return False
    try:
        archived = load_json(target)
    except (OSError, ValueError):
        return False
    if not isinstance(archived, dict):
        return False
    if not all(archived.get(field) is True for field in ("sourceComplete", "chapterStructureChecked", "waveformsChecked")):
        return False
    if _has_missing_peer_evidence(archived):
        return False
    return True


def validate_review_evidence(directory, job, *, expected_sha=None):
    """Verify that stored review evidence, manifest, peer checks, raw history, and current WAVs all match."""
    if job.get("pendingReset"):
        raise StudioError("conflict", "Job reset is in progress; review evidence is invalid.")
    evidence = directory / "verification.json"
    verification = job.get("verification") or {}
    target_sha = expected_sha or verification.get("reviewEvidenceSha256")
    if not target_sha or not evidence.is_file() or sha(evidence) != target_sha:
        raise StudioError("conflict", "This review evidence is stale or missing.")
    verified = load_json(evidence)
    if _has_missing_peer_evidence(verified):
        raise StudioError("conflict", "Missing peer ASR verification cannot be approved; resume verification.")
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file():
        raise StudioError("artifact_conflict", "Mandatory book manifest is missing; review evidence cannot be approved.")
    try:
        manifest = checked_manifest(directory)
    except (OSError, ValueError, KeyError) as error:
        raise StudioError("artifact_conflict", "Book manifest is invalid; review evidence cannot be approved.") from error
    from studio98.narrators import resolve_narrator
    lang = manifest["config"].get("language", job.get("language", "it"))
    narrator_meta = resolve_narrator(lang, job.get("narrator"))
    postprocess_id = narrator_meta["postprocess"]
    phase = "processed" if (postprocess_id != "none" and (verified.get("postprocessScreen") is not None or verified.get("reviewPhase") == "processed")) else "raw"
    expected_binding = verified.get("audioBindingSha256")
    if not isinstance(expected_binding, str) or len(expected_binding) != 64:
        raise StudioError("artifact_conflict", "Review evidence lacks a valid waveform binding; resume verification.")
    current_binding, ordered_chunks = audio_binding_snapshot(
        directory, manifest, job["jobId"], narrator_meta["id"], postprocess_id, phase
    )
    if current_binding is None or current_binding != expected_binding:
        raise StudioError("artifact_conflict", "The flagged audio changed or is missing; resume verification.")
    if phase == "processed":
        raw_ev_sha = verified.get("rawEvidenceSha256")
        if raw_ev_sha is not None and not _verify_archived_raw_snapshot(directory, raw_ev_sha):
            raise StudioError("artifact_conflict", "Archived raw verification snapshot is missing or invalid; resume verification.")
        raw_acc = verified.get("rawReviewAcceptance")
        if raw_acc is not None:
            if not isinstance(raw_acc, dict) or not _verify_archived_raw_snapshot(directory, raw_acc.get("evidenceSha256")):
                raise StudioError("artifact_conflict", "Archived raw review approval is missing or invalid; resume verification.")
    return VerifiedReviewEvidence(
        job_id=job["jobId"],
        evidence_sha256=target_sha,
        audio_binding_sha256=current_binding,
        phase=phase,
        narrator_id=narrator_meta["id"],
        postprocess_id=postprocess_id if phase == "processed" else "none",
        verified=verified,
        ordered_chunks=ordered_chunks,
    )


def accepted_review(job, evidence):
    approval = job.get("reviewAcceptance")
    return approval if approval and evidence.is_file() and approval["evidenceSha256"] == sha(evidence) else None


def _has_missing_peer_evidence(evidence):
    issues = evidence.get("reviewIssues")
    if not isinstance(issues, list):
        return False
    return any(isinstance(item, dict) and item.get("code") == "missing_peer_evidence" for item in issues)


def _raw_can_proceed(evidence, approval, directory=None):
    if not all(evidence.get(field) is True for field in ("sourceComplete", "chapterStructureChecked", "waveformsChecked")):
        return False
    if _has_missing_peer_evidence(evidence):
        return False
    screen = evidence.get("asrContentScreen")
    if screen in {"passed", "passed_with_warnings"}:
        return True
    if screen != "needs_review":
        return False
    if approval is not None and isinstance(approval, dict) and isinstance(approval.get("evidenceSha256"), str):
        return True
    raw_approval = evidence.get("rawReviewAcceptance")
    if not isinstance(raw_approval, dict):
        return False
    raw_sha = raw_approval.get("evidenceSha256")
    if not isinstance(raw_sha, str) or not re.fullmatch(r"[a-f0-9]{64}", raw_sha):
        return False
    if directory is not None:
        return _verify_archived_raw_snapshot(directory, raw_sha)
    return True


def can_publish(evidence, approval, directory=None):
    if not _raw_can_proceed(evidence, approval, directory=directory):
        return False
    postprocess_id = evidence.get("postprocess", "none") or "none"
    pp_screen = evidence.get("postprocessScreen")
    if postprocess_id != "none":
        if pp_screen is None:
            return False
        if pp_screen not in {"passed", "passed_with_warnings"}:
            if pp_screen != "needs_review" or approval is None:
                return False
    elif pp_screen is not None and pp_screen not in {"passed", "passed_with_warnings"}:
        if pp_screen != "needs_review" or approval is None:
            return False
    raw_approval = approval or evidence.get("rawReviewAcceptance")
    pp_unresolved = evidence.get("postprocessUnresolved") or []
    if pp_unresolved and approval is None:
        return False
    if evidence.get("unresolved") and raw_approval is None and approval is None:
        return False
    if evidence.get("unresolved") and postprocess_id != "none" and pp_screen == "needs_review" and approval is None:
        return False
    return True


def execute(store, job, *, synth=isolated_synthesis, verify=verify_content, counter=narration_counter, identify=narration_identity):
    ident = job["jobId"]
    directory = store.directory(ident)
    profile = job["profile"]
    config = profile["settings"]
    source = directory / ("source" + job["extension"])
    stage = "analyzing"
    store.progress(ident, stage, progress=3)
    started = time.monotonic()
    store.check_cancel(ident)
    if sha(source) != job["sourceSha256"]:
        raise StudioError("source_conflict", "The stored book differs from its upload checksum.")
    expected_analysis = job.get("analysisSha256")
    analysis_path = directory / "chapter-analysis.json"
    if expected_analysis and (not analysis_path.is_file() or sha(analysis_path) != expected_analysis):
        raise StudioError("analysis_conflict", "The selected source analysis does not match the saved receipt.")
    if (directory / "manifest.json").is_file():
        manifest = checked_manifest(directory)
        if (manifest["source_sha256"] != job["sourceSha256"] or manifest["config"] != config or
                manifest["model"]["studio_profile"]["fingerprint"] != profile["fingerprint"]):
            raise StudioError("profile_conflict", "The saved job belongs to another source or effective profile.")
        if expected_analysis and manifest.get("source_analysis_sha256") != expected_analysis:
            raise StudioError("analysis_conflict", "The saved synthesis manifest uses a different analysis.")
    else:
        extracted = extract_cached(directory, source, job["sourceSha256"])
        extraction = time.monotonic() - started
        prepare_start = time.monotonic()
        analysis = extracted["analysis"]
        if load_json(analysis_path) != analysis:
            raise StudioError("analysis_conflict", "The saved analysis does not match the extracted source.")
        if analysis.get("manual_review_required") or not analysis.get("completeness_verified", True):
            return store.update(ident, "needs_review", verification={"sourceComplete": False},
                                error={"code": "chapter_review", "message": "Source structure could not be verified."})
        metadata = book_metadata(extracted, job)
        book = (metadata["title"], metadata["author"], extracted["sections"], extracted["cover"])
        selection = job.get("chapterSelection", {})
        if selection.get("structure"):
            chosen = []
            for item in selection["structure"]:
                parts = []
                sources = []
                for src in item["sources"]:
                    sec_idx = src["section"]
                    sec_id, _, sec_text = book[2][sec_idx - 1]
                    start = src.get("start", 0)
                    end = src.get("end", len(sec_text))
                    parts.append(sec_text[start:end])
                    sources.append(sec_idx)
                combined = "\n\n".join(parts)
                chosen.append((sources[0], book[2][sources[0] - 1][0], item["title"], combined))
        else:
            excluded = set(selection.get("exclude", ()))
            names = selection.get("titles", {})
            chosen = [(index, source, names.get(str(index), title), text)
                      for index, (source, title, text) in enumerate(book[2], 1) if index not in excluded]
        rows = make_plan([section[1:] for section in chosen], config, counter(config))
        for row in rows:
            row["source_chapter"] = chosen[row["chapter"] - 1][0]
        runtime = identify(config)
        if runtime["revision"] != profile["revision"]:
            raise StudioError("profile_conflict", "Installed weights differ from the selected profile.")
        manifest = initialize(directory, source, book, config, rows, model={**runtime, "studio_profile": profile},
                              source_analysis_sha256=sha(analysis_path))
        store.update(ident, **metadata, extractionSeconds=extracted.get("extractionSeconds", extraction),
                     chapterAnalysisSeconds=extracted.get("chapterAnalysisSeconds"),
                     preparationSeconds=time.monotonic() - prepare_start,
                     totalChunks=len(rows), chapters=rows[-1]["chapter"])
    from studio98.recovery import finish_incomplete_recovery
    finish_incomplete_recovery(directory, manifest)
    from studio98.narrators import resolve_narrator

    narrator_meta = resolve_narrator(config["language"], job.get("narrator"))
    postprocess_id = narrator_meta["postprocess"]
    evidence = directory / "verification.json"
    approval = accepted_review(job, evidence)
    if not job["previewOnly"]:
        evidence_sha = sha(evidence) if evidence.is_file() else None
        if evidence.is_file():
            verified = load_json(evidence)
            phase = "processed" if postprocess_id != "none" else "raw"
            expected_binding = verified.get("audioBindingSha256")
            current_binding = audio_binding_sha256(directory, manifest, ident, narrator_meta["id"], postprocess_id, phase)
            binding_ok = (
                isinstance(expected_binding, str)
                and len(expected_binding) == 64
                and current_binding is not None
                and current_binding == expected_binding
            )
            final = (
                final_verified(
                    directory,
                    manifest,
                    postprocess_id,
                    expected_content_sha=evidence_sha,
                    expected_binding_sha=expected_binding,
                )
                if binding_ok
                else None
            )
            if (final
                    and final.get("contentSha256") == evidence_sha
                    and verified.get("postprocess", "none") == postprocess_id
                    and binding_ok
                    and can_publish(verified, approval, directory=directory)):
                return ready(store, ident, manifest, final, verified, approval)
    store.progress(ident, "synthesizing", progress=12, totalChunks=len(manifest["chunks"]),
                   totalChapters=manifest["chunks"][-1]["chapter"])
    conc_session = None
    if (
        manifest["config"].get("beta3_concurrent_pipeline")
        and not job["previewOnly"]
    ):
        from studio98.beta3_runtime import ProductionConcurrentSession
        conc_session = ProductionConcurrentSession(
            directory,
            manifest,
            postprocess_id,
            dsp_workers=int(manifest["config"].get("beta3_dsp_workers", 4)),
        )
        if not conc_session.try_start():
            conc_session = None
    try:
        if conc_session is not None:
            if synth is synthesise:
                groups = synth(store, ident, directory, manifest, job["previewOnly"], on_chunk_committed=conc_session.on_chunk_committed)
                conc_session.mark_synth_finished()
            else:
                # Production default (isolated_synthesis): keep isolated child TTS worker & supervisor intact
                # and drive concurrent ASR + DSP progressively from durable committed WAV checkpoints!
                conc_session.start_checkpoint_watcher(checkpoint)
                try:
                    groups = synth(store, ident, directory, manifest, job["previewOnly"])
                finally:
                    conc_session.mark_synth_finished()
                    conc_session.stop_checkpoint_watcher()
            conc_session.finish_and_promote(save_processed_audio)
        else:
            groups = synth(store, ident, directory, manifest, job["previewOnly"])
        if job["previewOnly"]:
            artifact = preview_artifact(directory, manifest, postprocess_id)
            return store.update(ident, "preview_ready", preview=artifact)
        store.check_cancel(ident)
        scan_audio(directory, manifest)
        store.progress(ident, "verifying", progress=75, verificationProgress=0,
                       completedChunks=len(manifest["chunks"]), totalChunks=len(manifest["chunks"]))
        if approval:
            verified = load_json(evidence)
        elif conc_session is not None and verify is verify_content:
            verified = verify(
                store, ident, directory, manifest,
                whispercpp_server=conc_session.server,
                precomputed_raw=conc_session.precomputed_raw,
            )
        else:
            verified = verify(store, ident, directory, manifest)
        if verified.get("recoveredChunks"):
            scan_audio(directory, manifest)
        # Archive raw snapshot before promoting to processed phase so raw approval/pass is backed by immutable history.
        raw_evidence_sha = verified.get("rawEvidenceSha256")
        if verified.get("postprocessScreen") is None:
            if not evidence.is_file():
                atomic_json(evidence, verified)
            raw_evidence_sha = archive_verification_snapshot(directory, evidence)
        if postprocess_id != "none" and _raw_can_proceed(verified, approval, directory=directory):
            pre_binding, _ = audio_binding_snapshot(directory, manifest, ident, narrator_meta["id"], postprocess_id, "processed")
            prior_valid = (
                verified.get("postprocess") == postprocess_id
                and verified.get("postprocessScreen") in {"passed", "passed_with_warnings", "needs_review"}
                and not _has_missing_peer_evidence(verified)
                and (
                    verified.get("audioBindingSha256") is not None
                    and pre_binding is not None
                    and verified.get("audioBindingSha256") == pre_binding
                )
            )
            if not prior_valid:
                (directory / "assembly.json").unlink(missing_ok=True)
                if verified.get("postprocessScreen") is not None:
                    store.clear_review_acceptance(ident)
            render_postprocess(directory, manifest, postprocess_id)
            post_binding, _ = audio_binding_snapshot(directory, manifest, ident, narrator_meta["id"], postprocess_id, "processed")
            same_binding = prior_valid and post_binding is not None and post_binding == pre_binding
            if not (approval and same_binding):
                (directory / "assembly.json").unlink(missing_ok=True)
                if verified.get("postprocessScreen") is not None:
                    store.clear_review_acceptance(ident)
                from studio98.quality import screening, suspicion
                lang = manifest["config"].get("language", "it")
                pp_target = directory / f"verification-{postprocess_id}"
                pp_records = windows(directory, manifest, pp_target, originals=False, postprocess_id=postprocess_id)
                pp_primary = {
                    row["chapter"]: row
                    for row in score(
                        store, ident, pp_target,
                        whispercpp_server=conc_session.server if conc_session is not None else None,
                        precomputed_asr=conc_session.precomputed_proc if conc_session is not None else None,
                    )["segments"]
                }
                if conc_session is not None:
                    conc_session.close()
                    conc_session = None
                pp_flagged = {
                    row["chapter"]
                    for row in pp_records
                    if suspicion(pp_primary[row["chapter"]], row["flags"], source_text=row["text"], default_language=lang)
                }
                pp_secondary = {}
                if pp_flagged:
                    pp_desk = pp_target / "secondary"
                    windows(directory, manifest, pp_desk, pp_flagged, originals=False, postprocess_id=postprocess_id)
                    pp_secondary = {row["chapter"]: row for row in score(store, ident, pp_desk, peer=True)["segments"]}
                # Verify processed waveforms did not drift while scoring windows.
                post_score_binding, _ = audio_binding_snapshot(directory, manifest, ident, narrator_meta["id"], postprocess_id, "processed")
                if post_binding is not None and post_score_binding != post_binding:
                    raise StudioError("artifact_conflict", "Processed waveforms changed during verification; resume verification.")
                pp_issues, pp_uncertain, pp_rates = screening(pp_records, pp_primary, pp_secondary, lang)
                pp_remaining = sorted({issue["chunkId"] for issue in pp_issues})
                pp_screen = (
                    "needs_review" if pp_remaining
                    else "passed_with_warnings" if pp_uncertain or pp_rates
                    else "passed"
                )
                prior_raw_approval = approval if (approval and verified.get("postprocessScreen") is None) else verified.get("rawReviewAcceptance")
                attempt = int(verified.get("reviewAttempt") or 0) + 1
                verified = {
                    **verified,
                    "postprocess": postprocess_id,
                    "postprocessScreen": pp_screen,
                    "postprocessUnresolved": pp_remaining,
                    "reviewPhase": "processed",
                    "reviewAttempt": attempt,
                    **({"audioBindingSha256": post_binding} if post_binding else {}),
                    **({"rawEvidenceSha256": raw_evidence_sha} if raw_evidence_sha else {}),
                    "unresolved": sorted(set(pp_remaining) if pp_remaining else (set(verified.get("unresolved", [])) if not prior_raw_approval else set())),
                    "reviewIssues": pp_issues,
                    **({"rawReviewAcceptance": prior_raw_approval} if prior_raw_approval else {}),
                }
                atomic_json(evidence, verified)
                # Re-bind approval to the updated processed-audio evidence checksum.
                approval = accepted_review(job, evidence)
        else:
            raw_binding, _ = audio_binding_snapshot(directory, manifest, ident, narrator_meta["id"], "none", "raw")
            verified = {
                **verified,
                "postprocess": postprocess_id,
                "reviewPhase": "raw",
                **({"audioBindingSha256": raw_binding} if raw_binding else {}),
            }
            atomic_json(evidence, verified)
            archive_verification_snapshot(directory, evidence)
    finally:
        if conc_session is not None:
            conc_session.close()
    if not can_publish(verified, approval, directory=directory):
        return store.update(ident, "needs_review", verification={**verified, "reviewEvidenceSha256": sha(evidence)},
                            error={"code": "content_review", "message": "Review the flagged audio before approving delivery."})
    store.check_cancel(ident)
    store.progress(ident, "assembling", progress=90, verificationProgress=1)
    content_sha = sha(evidence)
    final_phase = "processed" if postprocess_id != "none" else "raw"
    proof_binding, proof_chunks = audio_binding_snapshot(
        directory, manifest, ident, narrator_meta["id"], postprocess_id, final_phase
    )
    if proof_binding is None or proof_chunks is None or proof_binding != verified.get("audioBindingSha256"):
        raise StudioError("artifact_conflict", "Approved waveforms changed before assembly; resume verification.")
    proof = AssemblyProof(
        job_id=ident,
        manifest_id=manifest["id"],
        narrator_id=narrator_meta["id"],
        postprocess_id=postprocess_id,
        phase=final_phase,
        evidence_sha256=content_sha,
        audio_binding_sha256=proof_binding,
        ordered_chunks=proof_chunks,
    )
    final = assemble(directory, manifest, postprocess_id=postprocess_id, content_sha=content_sha, proof=proof)
    metadata = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags",
                               "-of", "json", str(directory / "audiobook.m4b")],
                              check=True, capture_output=True)
    tags = json.loads(metadata.stdout)["format"]["tags"]
    if (tags.get("title"), tags.get("artist", ""), tags.get("media_type")) != (
        manifest["title"], manifest["author"], "2"
    ):
        raise StudioError("metadata_mismatch", "The assembled M4B metadata differs from the book manifest.")
    store.check_cancel(ident)
    if not evidence.is_file() or sha(evidence) != content_sha or final.get("contentSha256") != content_sha:
        raise StudioError("artifact_conflict", "Assembled M4B receipt does not match current verified evidence.")
    if final.get("audioBindingSha256") != proof.audio_binding_sha256:
        raise StudioError("artifact_conflict", "Assembled M4B receipt does not match approved waveform binding.")
    total = sum(g["seconds"] for g in groups)
    job_metrics = store.get(ident)
    resources = [load_json(path) for path in (directory / "resource-history").glob("*.json")]
    store.update(ident, performance={"synthesisSeconds": total, "generatedAudioSeconds": final["audio_s"],
                 "extractionSeconds": job_metrics.get("extractionSeconds"),
                 "chapterAnalysisSeconds": job_metrics.get("chapterAnalysisSeconds"),
                 "preparationSeconds": job_metrics.get("preparationSeconds"),
                 "modelInitializationSeconds": sum(r["load_s"] for r in resources),
                 "endToEndWallSeconds": time.time() - job_metrics["createdAt"],
                 "recoverySynthesisSeconds": sum(r["seconds"] for r in verified.get("recovery", [])),
                 "sourceWordsPerSecond": sum(g["words"] for g in groups) / total if total else None,
                 "audioSecondsPerSynthesisSecond": final["audio_s"] / total if total else None,
                 "verificationSeconds": verified["seconds"], "assemblySeconds": final["assemble_s"]})
    return ready(store, ident, manifest, final, verified, approval)


def ready(store, ident, manifest, final, verified, approval=None):
    from studio98.cli import filename as safe_filename
    raw_name = f'{manifest["title"]} - {manifest["author"]}.m4b' if manifest["author"] else f'{manifest["title"]}.m4b'
    name = safe_filename(raw_name)
    quality = {key: verified[key] for key in ("verifiedChunks", "problematicChunks", "recoveredChunks", "manualReviewChunks")
               if key in verified}
    if approval and "manualReviewChunks" in quality:
        quality["manualReviewChunks"] = 0
    return store.publish_ready(
        ident,
        verification={
            **verified,
            **quality,
            "m4bValidated": True,
            **({"userAcceptedReview": approval} if approval else {}),
        },
        artifact={
            "filename": name,
            "size": final["bytes"],
            "sha256": final["sha256"],
            "durationSeconds": final["audio_s"],
            "chapters": len(final["chapters"]),
        },
        remote_completed_at=stamp(),
        **quality,
    )
