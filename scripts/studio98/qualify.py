"""Controlled local hardware qualification & consolidated optional voice sample generation."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from studio98.runtime import HOME, GateStop, python, studio_home
from studio98.text import atomic_json

QUALIFICATION_FILE = studio_home() / "qualification.json"
LOW_MEM_CACHE_BYTES = 64 * 1024**2
LOW_MEM_4BIT_CACHE_BYTES = 32 * 1024**2
STD_CACHE_BYTES = 384 * 1024**2

SAMPLE_LINES = {
    "it": "Benvenuti in Audiobook Studio. La biblioteca si apre e una nuova storia ha inizio.",
    "en": "Welcome to Audiobook Studio. The library doors open, and a new story begins.",
}

SUSTAINED_CHUNKS = (
    (
        "Quando il vento scendeva dalle colline verso il fiume, tutte le imposte del borgo vibravano appena. "
        "I ragazzi rientravano dal cortile con i quaderni sotto il braccio, mentre le lampade di ottone "
        "cominciavano a disegnare lunghi cerchi dorati sui pavimenti in pietra antica e sulle scale strette della torre."
    ),
    (
        "Sul tavolo di noce restava soltanto un quaderno rilegato in tela scura, una penna d'acciaio "
        "e un biglietto piegato in quattro con cura. Nessuno aveva toccato gli scaffali piu alti dalla sera "
        "precedente, eppure una sottile striscia di polvere si era raccolta proprio lungo il margine del registro."
    ),
    (
        "Nel silenzio della sala di lettura si udiva soltanto il ticchettio regolare dell'orologio a pendolo "
        "vicino alla finestra rivolta a ponente. La pioggia d'autunno batteva piano sui vetri, accompagnando "
        "con un ritmo costante le ultime pagine del diario prima che calasse definitivamente la notte."
    ),
)

SUSTAINED_CHUNKS_4BIT = (
    "Quando il vento scendeva dalle colline verso il fiume, tutte le imposte del borgo vibravano appena. I ragazzi rientravano dal cortile con i quaderni sotto il braccio.",
    "Sul tavolo di noce restava soltanto un quaderno rilegato in tela scura, una penna d'acciaio e un biglietto piegato in quattro con cura vicino alla finestra.",
    "Nel silenzio della sala di lettura si udiva soltanto il ticchettio regolare dell'orologio a pendolo, mentre la pioggia d'autunno batteva piano sui vetri antichi.",
)


def _write_qualification_atomic(target_qual: Path, result: dict) -> None:
    from studio98.provisioning import admission_lock
    with admission_lock(target_qual.parent):
        atomic_json(target_qual, result)


def _qual_path(qual_path: Path | None = None, home: Path | None = None) -> Path:
    if qual_path is not None:
        return Path(qual_path)
    base = Path(home) if home is not None else studio_home()
    return base / "qualification.json"


def _effective_home(qual_path: Path | None = None, home: Path | None = None) -> Path:
    if home is not None:
        return Path(home)
    if qual_path is not None and Path(qual_path).name == "qualification.json":
        return Path(qual_path).parent
    return studio_home()


def load_qualification(path: Path | None = None) -> dict | None:
    target = Path(path) if path is not None else (studio_home() / "qualification.json")
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "passed" in data:
            return data
    except (OSError, ValueError):
        pass
    return None


def load_samples_receipt(home: Path | None = None) -> dict | None:
    base = Path(home) if home is not None else studio_home()
    target = base / "samples.json"
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return None


def _parse_qual_json(stdout: str) -> dict | None:
    lines = [line for line in (stdout or "").splitlines() if line.startswith("QUAL_JSON:")]
    if not lines:
        return None
    try:
        payload = json.loads(lines[-1][len("QUAL_JSON:"):])
        return payload if isinstance(payload, dict) else None
    except ValueError:
        return None


def _probe_stage(stage_script: str, interpreter: Path, timeout_s: int = 240, *, home: Path | None = None) -> dict:
    env = dict(os.environ)
    env["PYTHONNOUSERSITE"] = "1"
    if home is not None:
        env["STUDIO98_HOME"] = str(home)
    proc = subprocess.run(
        [str(interpreter), "-sB", "-c", stage_script],
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout_s,
    )
    payload = _parse_qual_json(proc.stdout)
    if proc.returncode != 0:
        if payload is not None:
            msg = str(payload.get("errorMessage") or f"Qualification stage failed (exit {proc.returncode}).")
            raise GateStop(msg, telemetry=payload)
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise GateStop(
            err[-1] if err else f"Qualification stage failed (exit {proc.returncode}).",
            telemetry={"triggerCondition": "subprocess_exit", "exitCode": proc.returncode},
        )
    if payload is None:
        raise GateStop("Qualification stage returned no telemetry.", telemetry={"triggerCondition": "missing_telemetry"})
    if payload.get("ok") is False:
        raise GateStop(
            str(payload.get("errorMessage") or "Qualification stage reported failure."),
            telemetry=payload,
        )
    return payload


def _publish_samples(tmp_dir: Path, home: Path, stage1: dict, quantization: str) -> dict:
    """Atomically publish optional sample WAVs from Stage 1 without blocking qualification."""
    sample_error = stage1.get("sampleError")
    published = {}
    for lang in ("it", "en"):
        src = tmp_dir / f"sample-{lang}.wav"
        dst = home / f"sample-{lang}.wav"
        if src.is_file() and src.stat().st_size > 44:
            pending = home / f".sample-{lang}.{os.getpid()}.tmp"
            try:
                shutil.copyfile(src, pending)
                pending.replace(dst)
                published[lang] = True
            except OSError as exc:
                pending.unlink(missing_ok=True)
                published[lang] = False
                sample_error = sample_error or f"Could not save {lang} sample: {exc}"
        else:
            published[lang] = dst.is_file() and dst.stat().st_size > 44
    ok = bool(published.get("it") and published.get("en")) and not sample_error
    receipt = {
        "available": ok,
        "languages": published,
        "quantizationTier": quantization,
        "error": None if ok else (sample_error or "Optional voice sample generation did not produce both WAV files."),
        "timestamp": time.time(),
    }
    try:
        atomic_json(home / "samples.json", receipt)
    except OSError:
        pass
    return receipt


def _stage1_script(
    sample_it_path: Path,
    sample_en_path: Path,
    cache_bytes: int,
    low_memory: bool,
    repo: str,
    revision: str,
    *,
    adaptive: bool = False,
) -> str:
    return f"""
import gc, json, resource, sys, time
import soundfile as sf
import mlx.core as mx
from studio98.book import RATE, waveform
from studio98.runtime import GateStop, mlx_lease, sample_host
from studio98.voxtral import StudioVoxtral

def _snap():
    s = sample_host()
    return {{
        "freePct": s["free_pct"],
        "vmPressureLevel": s.get("vm_pressure_level", 1),
        "swapMib": round(s["swap_mib"], 2),
        "mlxActiveMb": round(mx.get_active_memory() / (1024**2), 2),
        "mlxPeakMb": round(mx.get_peak_memory() / (1024**2), 2),
        "mlxCacheMb": round(mx.get_cache_memory() / (1024**2), 2),
        "rssPeakMb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024**2), 2),
    }}

t_start = time.monotonic()
mem_before = mem_after_load = mem_after_inf = None
samples_list = []
guard_summary = None
load_s = decode_s = 0.0
load_peak_mb = 0.0
sample_error = None
backend = None
try:
    with mlx_lease(adaptive={repr(adaptive)}) as (guard, samples):
        samples_list = samples
        mem_before = _snap()
        cfg = {{
            "voice": "it_male", "language": "it", "seed": 2026,
            "max_tokens": 1024, "cache_bytes": {cache_bytes},
            "low_memory": {repr(low_memory)},
            "repository": {repr(repo)}, "revision": {repr(revision)},
        }}
        backend = StudioVoxtral(cfg, guard=guard)
        load_s = round(backend.load_s, 3)
        load_peak_mb = round(backend.load_peak_mlx_bytes / (1024**2), 2)
        mem_after_load = _snap()
        rows_it = [{{"id": 1, "text": {repr(SAMPLE_LINES["it"])}}}]
        renders_it = list(backend.render(rows_it, batch_size=1, attempt=0))
        waveform(renders_it[0].audio)
        sf.write({repr(str(sample_it_path))}, renders_it[0].audio, RATE, subtype="PCM_16")
        guard(force=True)
        # Reuse the loaded model for the optional English voice sample (no second model load).
        try:
            backend.set_voice("en", "neutral_male")
            rows_en = [{{"id": 2, "text": {repr(SAMPLE_LINES["en"])}}}]
            renders_en = list(backend.render(rows_en, batch_size=1, attempt=0))
            waveform(renders_en[0].audio)
            sf.write({repr(str(sample_en_path))}, renders_en[0].audio, RATE, subtype="PCM_16")
            guard(force=True)
        except GateStop:
            raise
        except Exception as exc:
            sample_error = f"English optional sample failed: {{exc}}"
        decode_s = round(backend.decode_s, 3)
        mem_after_inf = _snap()
        guard_summary = guard.summary() if hasattr(guard, "summary") else None
        backend.clear()
        del backend
        backend = None
        gc.collect()
    min_free = min(s["free_pct"] for s in samples_list) if samples_list else None
    max_swap_delta = round(max(s["swap_mib"] - samples_list[0]["swap_mib"] for s in samples_list), 2) if samples_list else None
    print("QUAL_JSON:" + json.dumps({{
        "ok": True,
        "adaptiveGuard": {repr(adaptive)},
        "load_s": load_s,
        "decode_s": decode_s,
        "peak_mlx_mb": mem_after_inf["mlxPeakMb"] if mem_after_inf else load_peak_mb,
        "min_free_pct": min_free,
        "max_swap_delta_mib": max_swap_delta,
        "loadSwapGrowthMib": guard_summary.get("loadSwapGrowthMib") if guard_summary else None,
        "inferenceSwapGrowthMib": guard_summary.get("inferenceSwapGrowthMib") if guard_summary else None,
        "maxVmPressureLevel": guard_summary.get("maxVmPressureLevel") if guard_summary else None,
        "sampleError": sample_error,
        "memoryBeforeLoad": mem_before,
        "memoryAfterLoad": mem_after_load,
        "memoryAfterInference": mem_after_inf,
        "mlxMemory": {{
            "loadPeakMb": load_peak_mb,
            "activeMb": mem_after_inf["mlxActiveMb"] if mem_after_inf else None,
            "peakMb": mem_after_inf["mlxPeakMb"] if mem_after_inf else None,
            "cacheMb": mem_after_inf["mlxCacheMb"] if mem_after_inf else None,
        }},
        "swap": {{
            "baselineMib": round(samples_list[0]["swap_mib"], 2) if samples_list else None,
            "postLoadMib": guard_summary.get("postLoadSwapMib") if guard_summary else None,
            "currentMib": round(samples_list[-1]["swap_mib"], 2) if samples_list else None,
            "growthMib": max_swap_delta,
            "loadGrowthMib": guard_summary.get("loadSwapGrowthMib") if guard_summary else None,
            "inferenceGrowthMib": guard_summary.get("inferenceSwapGrowthMib") if guard_summary else None,
        }},
        "timings": {{"loadS": load_s, "decodeS": decode_s, "elapsedS": round(time.monotonic() - t_start, 3)}},
    }}))
except GateStop as exc:
    cur = _snap() if mem_before is not None else None
    if backend is not None:
        try:
            backend.clear()
        except Exception:
            pass
    tel = dict(exc.telemetry or {{}})
    print("QUAL_JSON:" + json.dumps({{
        "ok": False,
        "errorMessage": str(exc),
        "triggerCondition": tel.get("triggerCondition") or "gate_stop",
        "gateTelemetry": tel,
        "memoryBeforeLoad": mem_before,
        "memoryAfterLoad": mem_after_load,
        "memoryAfterInference": cur,
        "mlxMemory": {{
            "loadPeakMb": load_peak_mb,
            "activeMb": cur["mlxActiveMb"] if cur else None,
            "peakMb": cur["mlxPeakMb"] if cur else None,
            "cacheMb": cur["mlxCacheMb"] if cur else None,
        }} if cur else None,
        "swap": {{
            "baselineMib": tel.get("baselineSwapMib", round(samples_list[0]["swap_mib"], 2) if samples_list else None),
            "currentMib": tel.get("currentSwapMib", cur["swapMib"] if cur else None),
            "growthMib": tel.get("swapGrowthMib"),
        }},
        "timings": {{"loadS": load_s, "decodeS": decode_s, "elapsedS": round(time.monotonic() - t_start, 3)}},
    }}))
    sys.exit(20)
except Exception as exc:
    print("QUAL_JSON:" + json.dumps({{
        "ok": False,
        "errorMessage": str(exc),
        "triggerCondition": type(exc).__name__,
        "memoryBeforeLoad": mem_before,
        "memoryAfterLoad": mem_after_load,
        "timings": {{"loadS": load_s, "decodeS": decode_s, "elapsedS": round(time.monotonic() - t_start, 3)}},
    }}))
    sys.exit(21)
"""


def _stage2_script(wav_path: Path, *, adaptive: bool = False) -> str:
    return f"""
import gc, json, sys, time, mlx_whisper
from studio98.runtime import GateStop, mlx_lease, sample_host, snapshot

t_start = time.monotonic()
samples_list = []
mem_before = mem_after = None
try:
    with mlx_lease(adaptive={repr(adaptive)}) as (guard, samples):
        samples_list = samples
        s0 = sample_host()
        mem_before = {{"freePct": s0["free_pct"], "vmPressureLevel": s0.get("vm_pressure_level", 1), "swapMib": round(s0["swap_mib"], 2)}}
        model = snapshot("mlx-community/whisper-large-v3-turbo")
        if hasattr(guard, "enter_phase"):
            guard.enter_phase("loading")
        res = mlx_whisper.transcribe(
            {repr(str(wav_path))},
            path_or_hf_repo=str(model),
            language="it",
            temperature=0.0,
            condition_on_previous_text=False,
        )
        if hasattr(guard, "enter_phase"):
            guard.enter_phase("stabilizing")
            guard.enter_phase("inference")
        guard(force=True)
        text = (res.get("text") or "").strip()
        if not text:
            raise RuntimeError("Empty ASR transcript during qualification")
        s1 = sample_host()
        mem_after = {{"freePct": s1["free_pct"], "swapMib": round(s1["swap_mib"], 2)}}
        gc.collect()
    min_free = min(s["free_pct"] for s in samples_list)
    max_swap_delta = round(max(s["swap_mib"] - samples_list[0]["swap_mib"] for s in samples_list), 2)
    print("QUAL_JSON:" + json.dumps({{
        "ok": True,
        "transcript_len": len(text),
        "min_free_pct": min_free,
        "max_swap_delta_mib": max_swap_delta,
        "memoryBeforeLoad": mem_before,
        "memoryAfterInference": mem_after,
        "swap": {{
            "baselineMib": round(samples_list[0]["swap_mib"], 2),
            "currentMib": round(samples_list[-1]["swap_mib"], 2),
            "growthMib": max_swap_delta,
        }},
        "timings": {{"elapsedS": round(time.monotonic() - t_start, 3)}},
    }}))
except GateStop as exc:
    tel = dict(exc.telemetry or {{}})
    print("QUAL_JSON:" + json.dumps({{
        "ok": False,
        "errorMessage": str(exc),
        "triggerCondition": tel.get("triggerCondition") or "gate_stop",
        "gateTelemetry": tel,
        "memoryBeforeLoad": mem_before,
        "timings": {{"elapsedS": round(time.monotonic() - t_start, 3)}},
    }}))
    sys.exit(20)
except Exception as exc:
    print("QUAL_JSON:" + json.dumps({{
        "ok": False,
        "errorMessage": str(exc),
        "triggerCondition": type(exc).__name__,
        "memoryBeforeLoad": mem_before,
        "timings": {{"elapsedS": round(time.monotonic() - t_start, 3)}},
    }}))
    sys.exit(21)
"""


def _stage3_script(cache_bytes: int, low_memory: bool, repo: str, revision: str, *, adaptive: bool = False) -> str:
    chosen_chunks = list(SUSTAINED_CHUNKS_4BIT if adaptive else SUSTAINED_CHUNKS)
    return f"""
import gc, json, resource, sys, time
import mlx.core as mx
from studio98.runtime import GateStop, mlx_lease, sample_host
from studio98.voxtral import StudioVoxtral

def _snap():
    s = sample_host()
    return {{
        "freePct": s["free_pct"],
        "vmPressureLevel": s.get("vm_pressure_level", 1),
        "swapMib": round(s["swap_mib"], 2),
        "mlxActiveMb": round(mx.get_active_memory() / (1024**2), 2),
        "mlxPeakMb": round(mx.get_peak_memory() / (1024**2), 2),
        "mlxCacheMb": round(mx.get_cache_memory() / (1024**2), 2),
        "rssPeakMb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024**2), 2),
    }}

t_start = time.monotonic()
mem_before = mem_after_load = mem_after_inf = None
samples_list = []
guard_summary = None
load_s = decode_s = 0.0
load_peak_mb = 0.0
backend = None
chunks = {repr(chosen_chunks)}
try:
    with mlx_lease(adaptive={repr(adaptive)}) as (guard, samples):
        samples_list = samples
        mem_before = _snap()
        cfg = {{
            "voice": "it_male", "language": "it", "seed": 2026,
            "max_tokens": 2048, "cache_bytes": {cache_bytes},
            "low_memory": {repr(low_memory)},
            "repository": {repr(repo)}, "revision": {repr(revision)},
        }}
        backend = StudioVoxtral(cfg, guard=guard)
        load_s = round(backend.load_s, 3)
        load_peak_mb = round(backend.load_peak_mlx_bytes / (1024**2), 2)
        mem_after_load = _snap()
        for idx, text in enumerate(chunks, 1):
            list(backend.render([{{"id": idx, "text": text}}], batch_size=1, attempt=0))
            guard(force=True)
            backend.clear()
            gc.collect()
        decode_s = round(backend.decode_s, 3)
        mem_after_inf = _snap()
        guard_summary = guard.summary() if hasattr(guard, "summary") else None
        backend.clear()
        del backend
        backend = None
        gc.collect()
    min_free = min(s["free_pct"] for s in samples_list)
    max_swap_delta = round(max(s["swap_mib"] - samples_list[0]["swap_mib"] for s in samples_list), 2)
    print("QUAL_JSON:" + json.dumps({{
        "ok": True,
        "adaptiveGuard": {repr(adaptive)},
        "chunks": len(chunks),
        "peak_mlx_mb": mem_after_inf["mlxPeakMb"],
        "min_free_pct": min_free,
        "max_swap_delta_mib": max_swap_delta,
        "loadSwapGrowthMib": guard_summary.get("loadSwapGrowthMib") if guard_summary else None,
        "inferenceSwapGrowthMib": guard_summary.get("inferenceSwapGrowthMib") if guard_summary else None,
        "maxVmPressureLevel": guard_summary.get("maxVmPressureLevel") if guard_summary else None,
        "memoryBeforeLoad": mem_before,
        "memoryAfterLoad": mem_after_load,
        "memoryAfterInference": mem_after_inf,
        "mlxMemory": {{
            "loadPeakMb": load_peak_mb,
            "activeMb": mem_after_inf["mlxActiveMb"],
            "peakMb": mem_after_inf["mlxPeakMb"],
            "cacheMb": mem_after_inf["mlxCacheMb"],
        }},
        "swap": {{
            "baselineMib": round(samples_list[0]["swap_mib"], 2),
            "postLoadMib": guard_summary.get("postLoadSwapMib") if guard_summary else None,
            "currentMib": round(samples_list[-1]["swap_mib"], 2),
            "growthMib": max_swap_delta,
            "loadGrowthMib": guard_summary.get("loadSwapGrowthMib") if guard_summary else None,
            "inferenceGrowthMib": guard_summary.get("inferenceSwapGrowthMib") if guard_summary else None,
        }},
        "timings": {{"loadS": load_s, "decodeS": decode_s, "elapsedS": round(time.monotonic() - t_start, 3)}},
    }}))
except GateStop as exc:
    cur = _snap() if mem_before is not None else None
    if backend is not None:
        try:
            backend.clear()
        except Exception:
            pass
    tel = dict(exc.telemetry or {{}})
    print("QUAL_JSON:" + json.dumps({{
        "ok": False,
        "errorMessage": str(exc),
        "triggerCondition": tel.get("triggerCondition") or "gate_stop",
        "gateTelemetry": tel,
        "memoryBeforeLoad": mem_before,
        "memoryAfterLoad": mem_after_load,
        "memoryAfterInference": cur,
        "mlxMemory": {{
            "loadPeakMb": load_peak_mb,
            "activeMb": cur["mlxActiveMb"] if cur else None,
            "peakMb": cur["mlxPeakMb"] if cur else None,
            "cacheMb": cur["mlxCacheMb"] if cur else None,
        }} if cur else None,
        "swap": {{
            "baselineMib": tel.get("baselineSwapMib", round(samples_list[0]["swap_mib"], 2) if samples_list else None),
            "currentMib": tel.get("currentSwapMib", cur["swapMib"] if cur else None),
            "growthMib": tel.get("swapGrowthMib"),
        }},
        "timings": {{"loadS": load_s, "decodeS": decode_s, "elapsedS": round(time.monotonic() - t_start, 3)}},
    }}))
    sys.exit(20)
except Exception as exc:
    print("QUAL_JSON:" + json.dumps({{
        "ok": False,
        "errorMessage": str(exc),
        "triggerCondition": type(exc).__name__,
        "memoryBeforeLoad": mem_before,
        "memoryAfterLoad": mem_after_load,
        "timings": {{"loadS": load_s, "decodeS": decode_s, "elapsedS": round(time.monotonic() - t_start, 3)}},
    }}))
    sys.exit(21)
"""


def run_qualification(
    qual_path: Path | None = None,
    *,
    stage_runner=_probe_stage,
    quantization: str = "6bit",
    home: Path | None = None,
) -> dict:
    """Run sequential Voxtral (with optional samples) -> Whisper ASR -> sustained 3-chunk qualification."""
    from studio98.runtime import hardware_capabilities
    from studio98.voxtral import REPO, REPO_4BIT, REVISION, REVISION_4BIT

    if quantization not in {"6bit", "4bit"}:
        raise ValueError("Unsupported quantization tier; choose '6bit' or '4bit'.")

    target_qual = _qual_path(qual_path, home)
    target_home = _effective_home(target_qual, home)
    runtime_dir = target_home / "runtime"
    local_ready = runtime_dir / "local.ready"

    hw = hardware_capabilities(home=target_home) if target_home != HOME else hardware_capabilities()
    if not hw["appleSilicon"]:
        result = {
            "passed": False,
            "lowMemoryProfile": False,
            "quantizationTier": quantization,
            "ramGb": hw["ramGb"],
            "failedStage": "hardware",
            "reason": hw["reason"],
            "timestamp": time.time(),
            "stages": {},
        }
        _write_qualification_atomic(target_qual, result)
        return result

    deps_ok = bool(hw.get("dependenciesReady"))
    models_ok = bool(hw.get("modelsReady"))
    if not ((deps_ok and models_ok) or hw.get("localRuntimeReady")):
        raise GateStop("Install the local Voxtral runtime and pinned models before running qualification.")

    if quantization == "4bit" and not hw.get("lowMemory4BitReady"):
        # Allow unit tests that mock hardware_capabilities without lowMemory4BitReady only if repo exists locally
        from studio98.runtime import snapshot as runtime_snapshot
        try:
            runtime_snapshot(REPO_4BIT)
        except ValueError as exc:
            raise GateStop("Install the optional Low-Memory 4-bit model before qualifying with 4-bit.") from exc

    low_mem = bool((hw["ramGb"] and hw["ramGb"] < 12.0) or quantization == "4bit")
    use_adaptive = quantization == "4bit"
    cache_bytes = LOW_MEM_4BIT_CACHE_BYTES if quantization == "4bit" else (LOW_MEM_CACHE_BYTES if low_mem else STD_CACHE_BYTES)
    repo = REPO_4BIT if quantization == "4bit" else REPO
    revision = REVISION_4BIT if quantization == "4bit" else REVISION
    profile_id = (
        "voxtral-low-memory-4bit" if quantization == "4bit"
        else ("voxtral-low-memory-6bit" if low_mem else "voxtral-standard-6bit")
    )

    tts_py = runtime_dir / "tts/bin/python" if (runtime_dir / "tts/bin/python").is_file() else python("tts")
    whisper_py = runtime_dir / "whisper/bin/python" if (runtime_dir / "whisper/bin/python").is_file() else python("whisper")
    stages: dict = {}

    def _fail(stage_key: str, stage_label: str, error: GateStop) -> dict:
        telemetry = dict(error.telemetry) if error.telemetry else {"errorMessage": str(error)}
        result = {
            "passed": False,
            "lowMemoryProfile": False,
            "executionProfile": "low-memory" if low_mem else "standard",
            "quantizationTier": quantization,
            "modelRepo": repo,
            "modelRevision": revision,
            "profileId": profile_id,
            "cacheBytes": cache_bytes,
            "ramGb": hw["ramGb"],
            "failedStage": stage_key,
            "failureTelemetry": telemetry,
            "reason": f"Aborted during {stage_label}: {error}",
            "timestamp": time.time(),
            "stages": stages,
        }
        atomic_json(target_qual, result)
        local_ready.unlink(missing_ok=True)
        return result

    with tempfile.TemporaryDirectory(prefix="studio98_qual_") as tmp:
        tmp_dir = Path(tmp)
        sample_it = tmp_dir / "sample-it.wav"
        sample_en = tmp_dir / "sample-en.wav"

        s1_code = _stage1_script(sample_it, sample_en, cache_bytes, low_mem, repo, revision, adaptive=use_adaptive)
        run_stage = (lambda code, py, to: _probe_stage(code, py, to, home=target_home)) if stage_runner is _probe_stage else stage_runner
        try:
            stages["stage1_voxtral"] = run_stage(s1_code, tts_py, 240)
        except GateStop as error:
            return _fail("stage1_voxtral", "Stage 1 (Voxtral synthesis)", error)

        s2_code = _stage2_script(sample_it, adaptive=use_adaptive)
        try:
            stages["stage2_asr"] = run_stage(s2_code, whisper_py, 240)
        except GateStop as error:
            return _fail("stage2_asr", "Stage 2 (ASR verification)", error)

        s3_code = _stage3_script(cache_bytes, low_mem, repo, revision, adaptive=use_adaptive)
        try:
            stages["stage3_sustained"] = run_stage(s3_code, tts_py, 300)
        except GateStop as error:
            return _fail("stage3_sustained", "Stage 3 (sustained synthesis)", error)

        samples_receipt = _publish_samples(tmp_dir, target_home, stages["stage1_voxtral"], quantization)

    quant_label = "4-bit" if quantization == "4bit" else "6-bit"
    result = {
        "passed": True,
        "lowMemoryProfile": low_mem,
        "executionProfile": "low-memory" if low_mem else "standard",
        "quantizationTier": quantization,
        "modelRepo": repo,
        "modelRevision": revision,
        "profileId": profile_id,
        "cacheBytes": cache_bytes,
        "ramGb": hw["ramGb"],
        "samples": samples_receipt,
        "reason": (
            f"Qualified for sequential low-memory {quant_label} synthesis ({hw['ramGb']} GB RAM, {cache_bytes // (1024**2)} MiB MLX cache)."
            if low_mem
            else f"Qualified for standard {quant_label} local synthesis ({hw['ramGb']} GB RAM)."
        ),
        "timestamp": time.time(),
        "stages": stages,
    }
    _write_qualification_atomic(target_qual, result)
    if runtime_dir.is_dir():
        local_ready.touch()
    return result


def generate_optional_samples(home: Path | None = None, *, quantization: str | None = None) -> dict:
    """Regenerate optional IT & EN voice samples using a single StudioVoxtral load and selected profile."""
    from studio98.voxtral import REPO, REPO_4BIT, REVISION, REVISION_4BIT

    target_home = Path(home) if home is not None else studio_home()
    qual = load_qualification(target_home / "qualification.json")
    if quantization is None:
        quantization = str(qual.get("quantizationTier") or "6bit") if qual else "6bit"
    if quantization not in {"6bit", "4bit"}:
        quantization = "6bit"
    low_mem = bool((qual and qual.get("lowMemoryProfile")) or quantization == "4bit")
    cache_bytes = LOW_MEM_CACHE_BYTES if low_mem else STD_CACHE_BYTES
    repo = REPO_4BIT if quantization == "4bit" else REPO
    revision = REVISION_4BIT if quantization == "4bit" else REVISION
    tts_py = target_home / "runtime/tts/bin/python"
    if not tts_py.is_file():
        tts_py = python("tts")

    with tempfile.TemporaryDirectory(prefix="studio98_samples_") as tmp:
        tmp_dir = Path(tmp)
        sample_it = tmp_dir / "sample-it.wav"
        sample_en = tmp_dir / "sample-en.wav"
        code = _stage1_script(sample_it, sample_en, cache_bytes, low_mem, repo, revision)
        try:
            stage1 = _probe_stage(code, tts_py, 240, home=target_home)
        except GateStop as exc:
            receipt = {
                "available": False,
                "languages": {"it": False, "en": False},
                "quantizationTier": quantization,
                "error": str(exc),
                "telemetry": exc.telemetry,
                "timestamp": time.time(),
            }
            atomic_json(target_home / "samples.json", receipt)
            return receipt
        return _publish_samples(tmp_dir, target_home, stage1, quantization)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audiobook Studio 98 local hardware qualification")
    parser.add_argument("--auto-provision", action="store_true", help="Emit JSON phase events for setup integration.")
    parser.add_argument("--quantization", choices=("6bit", "4bit"), default="6bit")
    args = parser.parse_args(argv)

    home = studio_home()
    if args.auto_provision:
        print(json.dumps({"phase": "qualifying", "message": "Running guarded hardware qualification…", "progress": 0.85}), flush=True)
    try:
        res = run_qualification(home / "qualification.json", quantization=args.quantization, home=home)
    except GateStop as exc:
        if args.auto_provision:
            print(json.dumps({"phase": "failed", "message": str(exc), "telemetry": exc.telemetry}), flush=True)
        else:
            print(str(exc), file=sys.stderr)
        return 20

    if args.auto_provision:
        if res.get("passed"):
            print(json.dumps({"phase": "completed", "message": res["reason"], "progress": 1.0, "qualification": res}), flush=True)
        else:
            print(json.dumps({"phase": "failed", "message": res["reason"], "qualification": res}), flush=True)
    else:
        print(json.dumps(res, indent=2))
    return 0 if res.get("passed") else 20


if __name__ == "__main__":
    raise SystemExit(main())
