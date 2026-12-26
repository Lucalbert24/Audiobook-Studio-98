"""Progressive, bounded physical 8 GB MacBook Air diagnostic & qualification suite (Phase 23).

Reuses already-installed Voxtral 4-bit weights (never re-downloads unnecessarily).
Runs 6 strictly sequential subprocess stages under the adaptive phase-aware memory guard:
  1. Short Italian synthesis (it_male)
  2. Short English synthesis (neutral_male)
  3. 6 consecutive literary chunks (swap slope & peak stability)
  4. Bounded continuous narration (default 10 minutes audio target or --sustained-minutes N / --quick)
  5. Sequential dual-ASR verification (Whisper -> exit -> Qwen3-ASR -> exit + quality.screening)
  6. Sentence-split recovery + M4B assembly & ffprobe validation

Saves incremental telemetry to ~/Library/Application Support/Studio98 Public/diagnostics-8gb.json
after every stage so an emergency abort preserves all preceding evidence.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from studio98.book import RATE, probe
from studio98.recovery import check_join_quality, join_audio_parts
from studio98.runtime import GateStop, ROOT, hardware_capabilities, python, studio_home
from studio98.text import atomic_json
from studio98.voxtral import REPO_4BIT, REVISION_4BIT

CACHE_4BIT = 32 * 1024**2

REQUIRED_STAGES = (
    "stage1_it_short",
    "stage2_en_short",
    "stage3_consecutive_chunks",
    "stage4_sustained_narration",
    "stage5_dual_asr",
    "stage6_recovery_and_m4b",
)


def classify_failure(exc: BaseException, *, substage: str = "unknown") -> str:
    if isinstance(exc, GateStop):
        return "memory_guard"
    exc_name = type(exc).__name__
    if isinstance(exc, OSError) or exc_name == "LibsndfileError" or substage == "filesystem_write":
        return "filesystem"
    if isinstance(exc, subprocess.CalledProcessError) or substage in {"assembly", "validation"}:
        return "assembly"
    if substage in {"synthesis", "asr"}:
        return substage
    return "unknown"


def write_and_assemble_recovery_m4b(
    parts: list,
    work_dir: Path,
    *,
    native_bin: Path | None = None,
) -> dict:
    """Join recovered audio parts, write recovered.wav, encode diagnostic.m4b, and validate via ffprobe."""
    import numpy as np
    import soundfile as sf

    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    joined = join_audio_parts([np.asarray(p, dtype=np.float32) for p in parts])
    jq = check_join_quality(parts, joined)

    wav = work / "recovered.wav"
    m4b = work / "diagnostic.m4b"
    sf.write(str(wav), joined, RATE, subtype="PCM_16")
    if not wav.is_file() or wav.stat().st_size <= 44:
        raise OSError(f"Recovered WAV was not written cleanly: {wav}")

    native_dir = Path(native_bin) if native_bin is not None else None
    ffmpeg_path = (native_dir / "ffmpeg") if (native_dir and (native_dir / "ffmpeg").is_file()) else None
    ffmpeg = str(ffmpeg_path) if ffmpeg_path else shutil.which("ffmpeg")
    if not ffmpeg:
        raise FileNotFoundError(f"ffmpeg binary not found in {native_dir} or PATH")

    proc = subprocess.run(
        [
            ffmpeg, "-y", "-v", "error", "-i", str(wav),
            "-c:a", "aac", "-b:a", "64k", "-ac", "1", "-ar", str(RATE),
            "-f", "mp4", str(m4b),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise subprocess.CalledProcessError(
            proc.returncode, proc.args, output=proc.stdout, stderr=proc.stderr
        )
    if not m4b.is_file() or m4b.stat().st_size <= 0:
        raise OSError(f"Assembled M4B file missing or empty: {m4b}")

    orig_path = os.environ.get("PATH", "")
    if native_dir and native_dir.is_dir():
        os.environ["PATH"] = f"{native_dir}:{orig_path}"
    try:
        media = probe(m4b)
    finally:
        os.environ["PATH"] = orig_path

    audio_streams = [s for s in media.get("streams", []) if s.get("codec_type") == "audio"]
    ok = bool(jq["ok"] and len(audio_streams) == 1 and audio_streams[0].get("codec_name") == "aac")
    result = {
        "passed": ok,
        "joinQuality": jq,
        "wavPath": str(wav),
        "wavBytes": wav.stat().st_size,
        "m4bPath": str(m4b),
        "m4bBytes": m4b.stat().st_size,
        "audioDurationS": round(len(joined) / RATE, 2),
        "audioStreams": audio_streams,
    }
    if not ok:
        result["failureCategory"] = "assembly"
        result["errorMessage"] = (
            "Join quality or AAC M4B stream validation failed"
            if not jq["ok"]
            else f"Unexpected M4B audio streams: {audio_streams}"
        )
    return result


def finalize_report(report: dict, *, is_8gb_physical: bool, stage6_only: bool = False) -> dict:
    """Compute canonical failedStage, failureCategory, allStagesPassed, and physicalAcceptanceStatus."""
    stages = report.get("stages") or {}
    if stage6_only:
        s6 = stages.get("stage6_recovery_and_m4b") or {}
        s6_ok = bool(s6.get("passed"))
        report["mode"] = "stage6_only"
        report["stage6Passed"] = s6_ok
        report["allStagesPassed"] = False
        report["failedStage"] = None if s6_ok else "stage6_recovery_and_m4b"
        report["failureCategory"] = None if s6_ok else (s6.get("failureCategory") or "unknown")
        if is_8gb_physical:
            report["host"]["physicalAcceptanceStatus"] = (
                "STAGE6_ONLY_PASSED_PENDING_FULL_RUN" if s6_ok else "FAILED_ON_PHYSICAL_8GB"
            )
        else:
            report["host"]["physicalAcceptanceStatus"] = "PENDING_PHYSICAL_8GB_RUN"
        return report

    report["mode"] = "full"
    failed_stage = None
    failure_category = None
    for name in REQUIRED_STAGES:
        st = stages.get(name)
        if not isinstance(st, dict) or not st.get("passed"):
            failed_stage = name
            if isinstance(st, dict):
                failure_category = st.get("failureCategory")
                if not failure_category and name == "stage5_dual_asr":
                    for sub_key in ("whisper", "peer"):
                        sub = st.get(sub_key) or {}
                        if not sub.get("passed") and sub.get("failureCategory"):
                            failure_category = sub["failureCategory"]
                            break
            failure_category = failure_category or "unknown"
            break

    all_ok = failed_stage is None
    report["allStagesPassed"] = all_ok
    report["failedStage"] = failed_stage
    report["failureCategory"] = None if all_ok else failure_category
    if is_8gb_physical:
        report["host"]["physicalAcceptanceStatus"] = (
            "PASSED_ON_PHYSICAL_8GB" if all_ok else "FAILED_ON_PHYSICAL_8GB"
        )
    else:
        report["host"]["physicalAcceptanceStatus"] = "PENDING_PHYSICAL_8GB_RUN"
    return report

IT_SHORT = "Benvenuti in Audiobook Studio. La pesante porta di legno si apre lentamente sulla biblioteca."
EN_SHORT = "Welcome to Audiobook Studio. The heavy oak door opens slowly onto the quiet reading room."

CONSECUTIVE_CHUNKS = [
    "Quando il vento scendeva dalle colline verso il fiume, tutte le imposte del borgo vibravano appena. I ragazzi rientravano dal cortile con i quaderni sotto il braccio.",
    "Sul tavolo di noce restava soltanto un quaderno rilegato in tela scura, una penna d'acciaio e un biglietto piegato in quattro con cura vicino alla finestra.",
    "Nel silenzio della sala di lettura si udiva soltanto il ticchettio regolare dell'orologio a pendolo, mentre la pioggia d'autunno batteva piano sui vetri antichi.",
    "Il quattordici ottobre millenovecentoventotto partirono trecentoventi casse di libri rari dirette al porto di Genova, arrivate dopo dodici giorni di traversata.",
    "Nel Capitolo quattordicesimo del manoscritto, l'autore descrive il viaggio verso Torino e la lunga attesa sotto la pioggia prima che il treno lasciasse la stazione.",
    "Le lampade di ottone cominciavano a disegnare lunghi cerchi dorati sui pavimenti in pietra antica e sulle scale strette della torre affacciata sulla valle.",
]


def _run_py(interpreter: Path, script: str, payload: dict, *, home: Path, timeout_s: int = 900) -> dict:
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "scripts"),
        "STUDIO98_HOME": str(home),
        "PYTHONNOUSERSITE": "1",
    }
    proc = subprocess.run(
        [str(interpreter), "-sB", "-c", script],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout_s,
    )
    lines = [ln for ln in (proc.stdout or "").splitlines() if ln.startswith("DIAG_JSON:")]
    parsed = json.loads(lines[-1][len("DIAG_JSON:"):]) if lines else None
    if proc.returncode != 0:
        stderr_tail = (proc.stderr or "").strip()[-4000:]
        if parsed is not None:
            out = {**parsed, "passed": False, "exitCode": proc.returncode}
            if stderr_tail and not out.get("traceback"):
                out["stderr"] = stderr_tail
            return out
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        return {
            "passed": False,
            "exitCode": proc.returncode,
            "failureCategory": "unknown",
            "errorMessage": err[-1] if err else f"Subprocess exited {proc.returncode}",
            "traceback": stderr_tail or None,
        }
    return parsed or {"passed": False, "failureCategory": "unknown", "errorMessage": "Missing DIAG_JSON telemetry"}


TTS_STAGE_SCRIPT = r"""
import gc, json, resource, sys, time, traceback
from pathlib import Path
import soundfile as sf
import mlx.core as mx
from studio98.book import RATE, waveform
from studio98.qualify_8gb import classify_failure
from studio98.runtime import GateStop, mlx_lease, sample_host
from studio98.voxtral import StudioVoxtral

cfg_in = json.loads(sys.stdin.read())
out_dir = Path(cfg_in["outDir"])
out_dir.mkdir(parents=True, exist_ok=True)
chunks = cfg_in["chunks"]
target_audio_s = float(cfg_in.get("targetAudioS") or 0.0)
max_wall_s = float(cfg_in.get("maxWallS") or 900.0)

def snap():
    s = sample_host()
    return {
        "freePct": s["free_pct"],
        "vmPressureLevel": s.get("vm_pressure_level", 1),
        "swapMib": round(s["swap_mib"], 2),
        "mlxActiveMb": round(mx.get_active_memory() / (1024**2), 2),
        "mlxPeakMb": round(mx.get_peak_memory() / (1024**2), 2),
        "mlxCacheMb": round(mx.get_cache_memory() / (1024**2), 2),
        "rssPeakMb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024**2), 2),
    }

t0 = time.monotonic()
per_chunk = []
total_audio_s = 0.0
total_chars = 0
load_s = decode_s = 0.0
load_peak_mb = 0.0
mem_before = mem_after_load = mem_after = None
guard_sum = None
backend = None

try:
    with mlx_lease(deadline=t0 + max_wall_s, adaptive=True) as (guard, samples):
        mem_before = snap()
        vcfg = {
            "voice": cfg_in["voice"],
            "language": cfg_in["language"],
            "seed": 2026,
            "max_tokens": 2048,
            "cache_bytes": int(cfg_in["cacheBytes"]),
            "low_memory": True,
            "repository": cfg_in["repo"],
            "revision": cfg_in["revision"],
        }
        backend = StudioVoxtral(vcfg, guard=guard)
        load_s = round(backend.load_s, 3)
        load_peak_mb = round(backend.load_peak_mlx_bytes / (1024**2), 2)
        mem_after_load = snap()

        idx = 0
        while True:
            if target_audio_s > 0 and total_audio_s >= target_audio_s:
                break
            if target_audio_s <= 0 and idx >= len(chunks):
                break
            text = chunks[idx % len(chunks)]
            idx += 1
            ct0 = time.monotonic()
            renders = list(backend.render([{"id": idx, "text": text}], batch_size=1, attempt=0))
            c_dec = time.monotonic() - ct0
            audio = renders[0].audio
            stats = waveform(audio)
            wav_path = out_dir / f"chunk_{idx:04d}.wav"
            sf.write(str(wav_path), audio, RATE, subtype="PCM_16")
            total_audio_s += stats["seconds"]
            total_chars += len(text)
            c_snap = snap()
            per_chunk.append({
                "index": idx,
                "chars": len(text),
                "audioS": round(stats["seconds"], 2),
                "decodeS": round(c_dec, 2),
                "charsPerSec": round(len(text) / max(1e-6, c_dec), 2),
                "freePct": c_snap["freePct"],
                "vmPressureLevel": c_snap["vmPressureLevel"],
                "swapMib": c_snap["swapMib"],
                "mlxPeakMb": c_snap["mlxPeakMb"],
                "mlxActiveMb": c_snap["mlxActiveMb"],
                "mlxCacheMb": c_snap["mlxCacheMb"],
                "wavPath": str(wav_path),
                "text": text,
            })
        decode_s = round(backend.decode_s, 3)
        mem_after = snap()
        guard_sum = guard.summary()
        backend.clear()
        del backend
        backend = None
        gc.collect()

    print("DIAG_JSON:" + json.dumps({
        "passed": True,
        "chunksRendered": len(per_chunk),
        "totalAudioS": round(total_audio_s, 2),
        "totalChars": total_chars,
        "loadS": load_s,
        "decodeS": decode_s,
        "elapsedS": round(time.monotonic() - t0, 2),
        "charsPerSec": round(total_chars / max(1e-6, decode_s), 2),
        "rtf": round(decode_s / max(1e-6, total_audio_s), 3),
        "loadPeakMlxMb": load_peak_mb,
        "memoryBeforeLoad": mem_before,
        "memoryAfterLoad": mem_after_load,
        "memoryAfterInference": mem_after,
        "guardSummary": guard_sum,
        "chunks": per_chunk,
    }))
except GateStop as exc:
    cur = snap() if mem_before is not None else None
    if backend is not None:
        try:
            backend.clear()
        except Exception:
            pass
    print("DIAG_JSON:" + json.dumps({
        "passed": False,
        "failureCategory": "memory_guard",
        "errorMessage": str(exc),
        "telemetry": exc.telemetry,
        "chunksRendered": len(per_chunk),
        "totalAudioS": round(total_audio_s, 2),
        "loadS": load_s,
        "decodeS": decode_s,
        "elapsedS": round(time.monotonic() - t0, 2),
        "loadPeakMlxMb": load_peak_mb,
        "memoryBeforeLoad": mem_before,
        "memoryAfterLoad": mem_after_load,
        "memoryAfterAbort": cur,
        "chunks": per_chunk[-5:],
    }))
    sys.exit(20)
except Exception as exc:
    print("DIAG_JSON:" + json.dumps({
        "passed": False,
        "failureCategory": classify_failure(exc, substage="synthesis"),
        "errorMessage": f"{type(exc).__name__}: {exc}",
        "traceback": traceback.format_exc(),
        "chunksRendered": len(per_chunk),
        "elapsedS": round(time.monotonic() - t0, 2),
    }))
    sys.exit(21)
"""

ASR_STAGE_SCRIPT = r"""
import gc, json, sys, time, traceback
from studio98.metrics import rates
from studio98.qualify_8gb import classify_failure
from studio98.recognize import comparisons
from studio98.runtime import GateStop, mlx_lease, snapshot

cfg = json.loads(sys.stdin.read())
peer = bool(cfg["peer"])
repo = "mlx-community/Qwen3-ASR-0.6B-8bit" if peer else "mlx-community/whisper-large-v3-turbo"
t0 = time.monotonic()
try:
    with mlx_lease(adaptive=True) as (guard, samples):
        model = snapshot(repo)
        guard.enter_phase("loading")
        if peer:
            from mlx_audio.stt import load
            engine = load(model)
            guard.enter_phase("stabilizing")
            guard.enter_phase("inference")
            def transcribe(wav_path, lang):
                return engine.generate(str(wav_path), language={"en": "English", "it": "Italian"}[lang]).text.strip()
        else:
            import mlx_whisper
            def transcribe(wav_path, lang):
                r = mlx_whisper.transcribe(str(wav_path), path_or_hf_repo=str(model), language=lang, temperature=0.0, condition_on_previous_text=False)
                return r["text"].strip()
        rows = []
        for idx, item in enumerate(cfg["items"], 1):
            hyp = transcribe(item["wavPath"], item["language"])
            if idx == 1 and not peer:
                guard.enter_phase("stabilizing")
                guard.enter_phase("inference")
            guard(force=True)
            rows.append({"id": idx, "text": item["text"], "hypothesis": hyp, **comparisons({"text": item["text"]}, hyp)})
        summary = guard.summary()
        gc.collect()
    print("DIAG_JSON:" + json.dumps({
        "passed": True,
        "recognizer": "qwen3-asr-0.6b-8bit" if peer else "whisper-large-v3-turbo",
        "totals": rates(rows),
        "elapsedS": round(time.monotonic() - t0, 2),
        "guardSummary": summary,
        "segments": rows,
    }))
except GateStop as exc:
    print("DIAG_JSON:" + json.dumps({
        "passed": False,
        "failureCategory": "memory_guard",
        "errorMessage": str(exc),
        "telemetry": exc.telemetry,
        "elapsedS": round(time.monotonic() - t0, 2),
    }))
    sys.exit(20)
except Exception as exc:
    print("DIAG_JSON:" + json.dumps({
        "passed": False,
        "failureCategory": classify_failure(exc, substage="asr"),
        "errorMessage": f"{type(exc).__name__}: {exc}",
        "traceback": traceback.format_exc(),
        "elapsedS": round(time.monotonic() - t0, 2),
    }))
    sys.exit(21)
"""

RECOVERY_M4B_SCRIPT = r"""
import gc, json, sys, time, traceback
from pathlib import Path
import numpy as np
from studio98.qualify_8gb import classify_failure, write_and_assemble_recovery_m4b
from studio98.recovery import recovery_parts
from studio98.runtime import GateStop, mlx_lease
from studio98.voxtral import StudioVoxtral

cfg = json.loads(sys.stdin.read())
work = Path(cfg["workDir"])
t0 = time.monotonic()
substage = "filesystem_write"
try:
    work.mkdir(parents=True, exist_ok=True)
    substage = "synthesis"
    with mlx_lease(adaptive=True) as (guard, _):
        vcfg = {
            "voice": "it_male", "language": "it", "seed": 2026, "max_tokens": 2048,
            "cache_bytes": int(cfg["cacheBytes"]), "low_memory": True,
            "repository": cfg["repo"], "revision": cfg["revision"],
        }
        backend = StudioVoxtral(vcfg, guard=guard)
        text = cfg["text"]
        row = {"id": 1, "start": 0, "end": len(text), "raw": text, "text": text}
        spans = recovery_parts(row, {"chars": 340, "segment": "linguistic"}, attempt=2)
        parts = []
        for idx, (_, _, piece) in enumerate(spans):
            out, = backend.render([{"id": 100 + idx, "text": piece}], batch_size=1, attempt=2)
            parts.append(np.asarray(out.audio, dtype=np.float32))
        summary = guard.summary()
        backend.clear()
        del backend
        gc.collect()

    substage = "assembly"
    assembled = write_and_assemble_recovery_m4b(parts, work, native_bin=Path(cfg["nativeBin"]))
    print("DIAG_JSON:" + json.dumps({
        **assembled,
        "splitParts": len(spans),
        "guardSummary": summary,
        "elapsedS": round(time.monotonic() - t0, 2),
    }))
    if not assembled.get("passed"):
        sys.exit(22)
except GateStop as exc:
    print("DIAG_JSON:" + json.dumps({
        "passed": False,
        "failureCategory": "memory_guard",
        "substage": substage,
        "errorMessage": str(exc),
        "telemetry": exc.telemetry,
        "elapsedS": round(time.monotonic() - t0, 2),
    }))
    sys.exit(20)
except Exception as exc:
    print("DIAG_JSON:" + json.dumps({
        "passed": False,
        "failureCategory": classify_failure(exc, substage=substage),
        "substage": substage,
        "errorMessage": f"{type(exc).__name__}: {exc}",
        "traceback": traceback.format_exc(),
        "elapsedS": round(time.monotonic() - t0, 2),
    }))
    sys.exit(21)
"""


def run_progressive_diagnostic(
    *,
    home: Path | None = None,
    sustained_minutes: float = 10.0,
    quick: bool = False,
    stage6_only: bool = False,
) -> dict:
    target_home = Path(home) if home is not None else studio_home()
    report_path = target_home / ("diagnostics-8gb-stage6.json" if stage6_only else "diagnostics-8gb.json")
    hw = hardware_capabilities(home=target_home)
    is_8gb_physical = bool(hw.get("ramGb") and hw["ramGb"] < 12.0)

    if not hw.get("lowMemory4BitReady"):
        raise GateStop(
            f"Pinned 4-bit model ({REPO_4BIT}@{REVISION_4BIT[:8]}) is not installed in {target_home / 'models'}. "
            "Run './installer/studio provision-4bit --skip-qualify' first."
        )

    tts_py = target_home / "runtime/tts/bin/python"
    whisper_py = target_home / "runtime/whisper/bin/python"
    peer_py = target_home / "runtime/peer/bin/python"
    native_bin = target_home / "runtime/native/bin"
    if not tts_py.is_file():
        tts_py = python("tts")
    if not whisper_py.is_file():
        whisper_py = python("whisper")
    if not peer_py.is_file():
        peer_py = python("peer")

    target_sustained_s = 60.0 if quick else max(60.0, sustained_minutes * 60.0)
    report: dict = {
        "schema": "studio98-8gb-diagnostic-v1",
        "mode": "stage6_only" if stage6_only else "full",
        "reportPath": str(report_path),
        "timestamp": time.time(),
        "host": {
            "arch": platform.machine(),
            "ramGb": hw.get("ramGb"),
            "diskFreeGb": hw.get("diskFreeGb"),
            "physical8GbHost": is_8gb_physical,
            "physicalAcceptanceStatus": "IN_PROGRESS" if is_8gb_physical else "PENDING_PHYSICAL_8GB_RUN",
        },
        "model": {
            "repo": REPO_4BIT,
            "revision": REVISION_4BIT,
            "cacheLimitMiB": CACHE_4BIT // (1024**2),
            "adaptiveMemoryGuard": True,
        },
        "stages": {},
        "allStagesPassed": False,
        "failedStage": None,
        "failureCategory": None,
    }

    def save():
        atomic_json(report_path, report)

    with tempfile.TemporaryDirectory(prefix="studio98_diag8gb_") as tmp:
        tmp_dir = Path(tmp)

        if not stage6_only:
            print("Stage 1/6: Short Italian synthesis (4-bit, 32 MiB cache, adaptive guard)...", flush=True)
            s1 = _run_py(tts_py, TTS_STAGE_SCRIPT, {
                "outDir": str(tmp_dir / "s1_it"), "voice": "it_male", "language": "it",
                "cacheBytes": CACHE_4BIT, "repo": REPO_4BIT, "revision": REVISION_4BIT,
                "chunks": [IT_SHORT], "maxWallS": 180,
            }, home=target_home, timeout_s=240)
            report["stages"]["stage1_it_short"] = s1
            save()
            if not s1.get("passed"):
                finalize_report(report, is_8gb_physical=is_8gb_physical)
                save()
                return report

            print("Stage 2/6: Short English synthesis (4-bit, 32 MiB cache, adaptive guard)...", flush=True)
            s2 = _run_py(tts_py, TTS_STAGE_SCRIPT, {
                "outDir": str(tmp_dir / "s2_en"), "voice": "neutral_male", "language": "en",
                "cacheBytes": CACHE_4BIT, "repo": REPO_4BIT, "revision": REVISION_4BIT,
                "chunks": [EN_SHORT], "maxWallS": 180,
            }, home=target_home, timeout_s=240)
            report["stages"]["stage2_en_short"] = s2
            save()
            if not s2.get("passed"):
                finalize_report(report, is_8gb_physical=is_8gb_physical)
                save()
                return report

            print("Stage 3/6: 6 consecutive literary chunks (swap trend & MLX stability)...", flush=True)
            s3 = _run_py(tts_py, TTS_STAGE_SCRIPT, {
                "outDir": str(tmp_dir / "s3_consec"), "voice": "it_male", "language": "it",
                "cacheBytes": CACHE_4BIT, "repo": REPO_4BIT, "revision": REVISION_4BIT,
                "chunks": CONSECUTIVE_CHUNKS, "maxWallS": 360,
            }, home=target_home, timeout_s=420)
            report["stages"]["stage3_consecutive_chunks"] = s3
            save()
            if not s3.get("passed"):
                finalize_report(report, is_8gb_physical=is_8gb_physical)
                save()
                return report

            print(f"Stage 4/6: Sustained narration ({target_sustained_s / 60:.1f} min target audio)...", flush=True)
            s4 = _run_py(tts_py, TTS_STAGE_SCRIPT, {
                "outDir": str(tmp_dir / "s4_sustained"), "voice": "it_male", "language": "it",
                "cacheBytes": CACHE_4BIT, "repo": REPO_4BIT, "revision": REVISION_4BIT,
                "chunks": CONSECUTIVE_CHUNKS, "targetAudioS": target_sustained_s, "maxWallS": max(600, target_sustained_s * 2.5),
            }, home=target_home, timeout_s=int(max(660, target_sustained_s * 3.0)))
            report["stages"]["stage4_sustained_narration"] = s4
            save()
            if not s4.get("passed"):
                finalize_report(report, is_8gb_physical=is_8gb_physical)
                save()
                return report

            print("Stage 5/6: Sequential dual-ASR verification (Whisper -> exit -> Qwen3-ASR)...", flush=True)
            asr_items = [{"wavPath": c["wavPath"], "text": c["text"], "language": "it"} for c in s3.get("chunks", [])[:4]]
            s5_w = _run_py(whisper_py, ASR_STAGE_SCRIPT, {"peer": False, "items": asr_items}, home=target_home, timeout_s=360)
            s5_p = _run_py(peer_py, ASR_STAGE_SCRIPT, {"peer": True, "items": asr_items}, home=target_home, timeout_s=360) if s5_w.get("passed") else {"passed": False, "skipped": True}
            s5 = {"passed": bool(s5_w.get("passed") and s5_p.get("passed")), "whisper": s5_w, "peer": s5_p}
            if not s5["passed"]:
                s5["failureCategory"] = s5_w.get("failureCategory") if not s5_w.get("passed") else s5_p.get("failureCategory", "asr")
            report["stages"]["stage5_dual_asr"] = s5
            save()
            if not s5["passed"]:
                finalize_report(report, is_8gb_physical=is_8gb_physical)
                save()
                return report

        print("Stage 6/6: Sentence-split recovery & M4B assembly validation...", flush=True)
        s6_dir = tmp_dir / "s6_rec"
        s6_dir.mkdir(parents=True, exist_ok=True)
        s6 = _run_py(tts_py, RECOVERY_M4B_SCRIPT, {
            "workDir": str(s6_dir),
            "nativeBin": str(native_bin),
            "cacheBytes": CACHE_4BIT,
            "repo": REPO_4BIT,
            "revision": REVISION_4BIT,
            "text": CONSECUTIVE_CHUNKS[0],
        }, home=target_home, timeout_s=300)
        report["stages"]["stage6_recovery_and_m4b"] = s6
        finalize_report(report, is_8gb_physical=is_8gb_physical, stage6_only=stage6_only)
        save()
        return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Progressive physical 8 GB MacBook Air 4-bit diagnostic suite")
    parser.add_argument("--home", type=Path, default=studio_home())
    parser.add_argument("--sustained-minutes", type=float, default=10.0, help="Target audio minutes for Stage 4 (default: 10.0)")
    parser.add_argument("--quick", action="store_true", help="Short 1-minute Stage 4 smoke check")
    parser.add_argument("--stage6-only", action="store_true", help="Run only Stage 6 (sentence-split recovery & M4B validation) for targeted debugging")
    args = parser.parse_args(argv)
    res = run_progressive_diagnostic(
        home=args.home,
        sustained_minutes=args.sustained_minutes,
        quick=args.quick,
        stage6_only=args.stage6_only,
    )
    ok = bool(res.get("stage6Passed")) if args.stage6_only else bool(res.get("allStagesPassed"))
    print(json.dumps({
        "mode": res.get("mode"),
        "allStagesPassed": res["allStagesPassed"],
        "stage6Passed": res.get("stage6Passed"),
        "physicalAcceptanceStatus": res["host"]["physicalAcceptanceStatus"],
        "reportPath": res.get("reportPath"),
        "failedStage": res.get("failedStage"),
        "failureCategory": res.get("failureCategory"),
    }, indent=2))
    return 0 if ok else 20


if __name__ == "__main__":
    raise SystemExit(main())
