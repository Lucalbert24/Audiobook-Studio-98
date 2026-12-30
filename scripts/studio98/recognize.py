"""Score matched passage windows with either pinned local recognizer."""
from contextlib import ExitStack
import gc
import hashlib
from importlib.metadata import version
from pathlib import Path
import struct
import time

from studio98.text import atomic_json, load_json, sha, tokens
from studio98.metrics import edit_counts, rates
from studio98.runtime import GateStop, mlx_lease, sample_host, snapshot
from studio98.supervisor import (
    WorkerRecycleRequested,
    append_memory_telemetry,
    current_process_rss_mb,
    should_proactively_recycle,
)


def contiguous_deletions(ops):
    groups = []
    for op in ops:
        if op["operation"] == "delete":
            index = op["source_index"]
            if groups and groups[-1][-1] == index - 1:
                groups[-1].append(index)
            else:
                groups.append([index])
    return [group for group in groups if len(group) > 1]


def comparisons(row, transcript):
    from rapidfuzz.distance import Levenshtein

    norm_meta = row.get("normalizer")
    spoken_ref = row.get("spoken_text") if norm_meta else None
    ref_text = spoken_ref or row["text"]
    hyp_for_score = transcript
    if norm_meta is not None:
        # Symmetric ASR normalization: Whisper/Qwen3-ASR emit ITN written forms
        # ($12.50, 12 marzo 2025, 14.30, IV) for spoken words. Applying Normalizer V2
        # symmetrically aligns spoken forms without weakening numeric/semantic fidelity.
        from studio98.normalizer_v2 import compile_for_narration_v2
        lang = norm_meta.get("config", {}).get("language", "it")
        hyp_for_score = compile_for_narration_v2(transcript, lang)["spoken_representation"] or transcript
    count, edits = edit_counts(ref_text, hyp_for_score)
    aliases = {"eleven": "11", "7": "seven"}
    left = [aliases.get(word, word) for word in tokens(ref_text)]
    right = [aliases.get(word, word) for word in tokens(hyp_for_score)]
    result = {**count, "edit_ops": edits, "multiword_deletions": contiguous_deletions(edits),
              "numeric_sensitivity_edits": Levenshtein.distance(left, right)}
    if norm_meta is not None:
        from studio98.equivalence import source_semantic_guard
        lang = norm_meta.get("config", {}).get("language", "it")
        result["source_guard"] = source_semantic_guard(
            row["text"], ref_text, transcript, language=lang, symmetric_hypothesis=hyp_for_score
        )
    return result


def score_inputs(directory, manifest, suspicious):
    seen = set()
    for row in manifest["windows"]:
        if row["chapter"] in seen or Path(row["file"]).name != row["file"]:
            raise ValueError("Invalid or duplicate scoring window")
        seen.add(row["chapter"])
        if sha(directory / "windows" / row["file"]) != row["sha256"]:
            raise ValueError(f"Stale input {row['file']}")
    inputs = {"windows_sha256": sha(directory / "windows.json")}
    if suspicious:
        primary = directory / "matched-whisper.json"
        if load_json(primary)["windows_sha256"] != inputs["windows_sha256"]:
            raise ValueError("Primary score covers a different window set")
        inputs["primary_sha256"] = sha(primary)
    return inputs


def pcm_key(path):
    """Fingerprint WAV format and samples, excluding container-only metadata."""
    data = memoryview(path.read_bytes())
    if bytes(data[:4]) != b"RIFF" or bytes(data[8:12]) != b"WAVE":
        return sha(path)
    chunks = {}
    offset = 12
    while offset + 8 <= len(data):
        tag, size = struct.unpack_from("<4sI", data, offset)
        start = offset + 8
        if start + size > len(data):
            raise ValueError(f"Truncated scoring WAV {path.name}")
        if tag in (b"fmt ", b"data"):
            if tag in chunks:
                raise ValueError(f"Duplicate scoring WAV stream {path.name}")
            chunks[tag] = data[start:start + size]
        offset = start + size + size % 2
    if set(chunks) != {b"fmt ", b"data"}:
        raise ValueError(f"Missing scoring WAV stream {path.name}")
    digest = hashlib.sha256(struct.pack("<Q", len(chunks[b"fmt "])))
    digest.update(chunks[b"fmt "])
    digest.update(chunks[b"data"])
    return digest.hexdigest()


def recognizer_identity(peer):
    package = "mlx-audio" if peer else "mlx-whisper"
    return {"package": package, "version": version(package), "mlx": version("mlx"),
            "options": "language-only" if peer else "temperature=0,previous-text=false,word-timestamps=true"}


def validated_receipt(path, expected, row, runtime=None):
    try:
        saved = load_json(path)
        record = saved["measurement"]
        if runtime is not None and saved.get("recognizer", runtime) != runtime:
            return None
        if saved["inputs"] != expected or any(record[key] != value for key, value in row.items()):
            return None
        transcript = record["hypothesis"]
        if not isinstance(transcript, str) or not isinstance(record["word_intervals"], list):
            return None
        if any(record[key] != value for key, value in comparisons(row, transcript).items()):
            return None
        return record
    except (OSError, ValueError, KeyError, TypeError):
        return None


def resolve_adaptive_memory(directory, manifest):
    """Resolve adaptive_memory without silently defaulting low-memory jobs to standard guard.

    Checks derived windows.json first, then walks parent directories for the source job's
    manifest.json so legacy/pre-fix verification directories stay protected.
    """
    cfg = manifest.get("config")
    if isinstance(cfg, dict) and "adaptive_memory" in cfg:
        return bool(cfg.get("adaptive_memory"))
    exec_profile = manifest.get("executionProfile")
    if isinstance(exec_profile, str):
        return exec_profile == "low-memory-4bit"
    cur = Path(directory).resolve()
    for candidate_dir in (cur, *list(cur.parents)[:4]):
        job_manifest = candidate_dir / "manifest.json"
        if job_manifest.is_file():
            try:
                loaded = load_json(job_manifest)
                job_cfg = loaded.get("config") or {}
                if "adaptive_memory" in job_cfg:
                    return bool(job_cfg.get("adaptive_memory"))
                if loaded.get("executionProfile") == "low-memory-4bit":
                    return True
            except (OSError, ValueError, TypeError):
                pass
    return False


def _mlx_mem_snapshot():
    try:
        import mlx.core as mx
        return {
            "mlxActiveMb": round(mx.get_active_memory() / (1024**2), 2),
            "mlxCacheMb": round(mx.get_cache_memory() / (1024**2), 2),
            "mlxPeakMb": round(mx.get_peak_memory() / (1024**2), 2),
        }
    except Exception:
        return {"mlxActiveMb": None, "mlxCacheMb": None, "mlxPeakMb": None}


def _safe_host_snapshot():
    try:
        return sample_host()
    except GateStop:
        return {}


def _asr_telemetry_dir(directory):
    cur = Path(directory).resolve()
    for candidate_dir in (cur, *list(cur.parents)[:4]):
        if (candidate_dir / "manifest.json").is_file():
            return candidate_dir
    return cur


def _emit_asr_telemetry(directory, payload):
    try:
        append_memory_telemetry(_asr_telemetry_dir(directory), payload)
    except OSError:
        pass


def count_valid_receipts(directory, *, peer=False, expected_total=None):
    """Count atomically committed window receipt JSON files for supervisor progress checks."""
    name = "matched-peer" if peer else "matched-whisper"
    seg_dir = Path(directory) / f"{name}-segments"
    if not seg_dir.is_dir():
        return 0
    count = sum(1 for p in seg_dir.glob("*.json") if p.is_file())
    if expected_total is not None:
        return min(count, int(expected_total))
    return count


def run(dirs, peer=False, suspicious=False, *, production=False):
    repo = "mlx-community/Qwen3-ASR-0.6B-8bit" if peer else "mlx-community/whisper-large-v3-turbo"
    worker_kind = "peer" if peer else "whisper"
    model = snapshot(repo)
    runtime = recognizer_identity(peer) if production else None
    name = "matched-peer.json" if peer else "matched-whisper.json"
    documents = [(d, load_json(d / "windows.json")) for d in dirs]
    selection = "suspicious" if suspicious else "all"
    pending = []
    known_pcm = {}
    for directory, manifest in documents:
        inputs = score_inputs(directory, manifest, suspicious)
        path = directory / name
        previous = load_json(path) if path.is_file() and not production else {}
        expected = {**inputs, "selection": selection, "revision": model.name}
        if any(previous.get(key, "all" if key == "selection" else None) != value
               for key, value in expected.items()):
            pending.append((directory, manifest, expected))
        else:
            for record in previous["segments"]:
                path = directory / "windows" / record["file"]
                if sha(path) == record["sha256"]:
                    known_pcm[(manifest["language"], pcm_key(path))] = record
    if not pending:
        return
    with ExitStack() as stack:
        guard = None
        lease_adaptive = None
        model_loaded = False
        windows_in_worker = 0
        if peer:
            from mlx_audio.stt import load
            engine = None

            def recognize(path, language, text=""):
                nonlocal engine
                if engine is None:
                    engine = load(model)
                result = engine.generate(str(path), language={"en": "English", "it": "Italian"}[language])
                return result.text.strip(), []

            def is_loaded():
                return engine is not None

        else:
            import mlx_whisper
            from studio98.multilingual import has_foreign_content

            def recognize(path, language, text=""):
                lang = None if text and has_foreign_content(text, language) else language
                result = mlx_whisper.transcribe(str(path), path_or_hf_repo=str(model), language=lang,
                                                temperature=0., condition_on_previous_text=False,
                                                word_timestamps=True, verbose=None)
                return result["text"].strip(), [w for s in result["segments"] for w in s.get("words", ())]

            def is_loaded():
                return model_loaded

        for directory, manifest, expected in pending:
            started = time.monotonic()
            records = []
            started_receipts = directory / (Path(name).stem + "-segments")
            started_receipts.mkdir(exist_ok=True)
            selected = None
            if suspicious:
                primary = load_json(directory / "matched-whisper.json")
                selected = {row["chapter"] for row in primary["segments"] if row["deletions"]
                            or row["repeated_trigrams"] or row["longest_quiet_s"] > 2.0
                            or row["substitutions"] + row["insertions"] >= max(2, row["words"] * .12)}
            def report_progress():
                if production and (len(records) % 8 == 0 or len(records) == total):
                    atomic_json(directory / (Path(name).stem + "-progress.json"),
                                {"completed": len(records), "total": total})
                    print(f"Verified {len(records)}/{total} window receipts", flush=True)

            total = len(manifest["windows"]) if selected is None else len(selected)
            use_adaptive = resolve_adaptive_memory(directory, manifest)
            for idx_w, row in enumerate(manifest["windows"]):
                if selected is not None and row["chapter"] not in selected:
                    continue
                path = directory / "windows" / row["file"]
                if sha(path) != row["sha256"]:
                    raise ValueError(f"Stale input {path.name}")
                receipt = started_receipts / f"{row['chapter']:05}.json"
                key = manifest["language"], pcm_key(path)
                if record := validated_receipt(receipt, expected, row, runtime):
                    known_pcm[key] = record
                    records.append(record)
                    report_progress()
                    continue
                tick = time.monotonic()
                reused = known_pcm.get(key)
                if reused is None:
                    if guard is None:
                        deadline = None if production else time.monotonic() + 1800
                        lease_cm = mlx_lease(deadline, adaptive=True) if use_adaptive else mlx_lease(deadline)
                        guard, _ = stack.enter_context(lease_cm)
                        lease_adaptive = use_adaptive
                    elif lease_adaptive != use_adaptive:
                        raise ValueError("Cannot mix incompatible adaptive and standard memory guard profiles on a reused MLX lease.")
                    needs_load = not is_loaded()
                    if needs_load and use_adaptive:
                        pre_host = _safe_host_snapshot()
                        _emit_asr_telemetry(directory, {
                            "event": "asr_before_load",
                            "workerKind": worker_kind,
                            "chapter": row["chapter"],
                            "freePct": pre_host.get("free_pct"),
                            "vmPressureLevel": pre_host.get("vm_pressure_level"),
                            "swapMib": round(pre_host["swap_mib"], 2) if "swap_mib" in pre_host else None,
                            "rssPeakMb": current_process_rss_mb(),
                            **_mlx_mem_snapshot(),
                        })
                    if needs_load and use_adaptive and hasattr(guard, "enter_phase"):
                        guard.enter_phase("loading")
                    try:
                        guard()
                        transcript, words = recognize(path, manifest["language"], row.get("text", ""))
                    except GateStop as gate_err:
                        _emit_asr_telemetry(directory, {
                            "event": "asr_gate_stop",
                            "workerKind": worker_kind,
                            "chapter": row["chapter"],
                            "windowsInWorker": windows_in_worker,
                            "error": str(gate_err),
                            "telemetry": gate_err.telemetry,
                            "rssPeakMb": current_process_rss_mb(),
                            **_mlx_mem_snapshot(),
                        })
                        raise
                    model_loaded = True
                    windows_in_worker += 1
                    if needs_load and use_adaptive and hasattr(guard, "enter_phase"):
                        guard.enter_phase("stabilizing")
                        guard.enter_phase("inference")
                        post_host = _safe_host_snapshot()
                        _emit_asr_telemetry(directory, {
                            "event": "asr_after_load",
                            "workerKind": worker_kind,
                            "chapter": row["chapter"],
                            "freePct": post_host.get("free_pct"),
                            "vmPressureLevel": post_host.get("vm_pressure_level"),
                            "swapMib": round(post_host["swap_mib"], 2) if "swap_mib" in post_host else None,
                            "guardSummary": guard.summary() if hasattr(guard, "summary") else {},
                            "rssPeakMb": current_process_rss_mb(),
                            **_mlx_mem_snapshot(),
                        })
                else:
                    transcript, words = reused["hypothesis"], reused["word_intervals"]
                record = {**row, "asr_s": 0. if reused is not None else time.monotonic() - tick,
                          "reused_from_wav_sha256": reused["sha256"] if reused is not None else None,
                          "hypothesis": transcript,
                          "word_intervals": words, **comparisons(row, transcript)}
                known_pcm[key] = record
                atomic_json(receipt, {"inputs": expected, "measurement": record,
                                      **({"recognizer": runtime} if runtime else {})})
                records.append(record)
                report_progress()
                if reused is None and use_adaptive:
                    cur_host = _safe_host_snapshot()
                    g_sum = guard.summary() if hasattr(guard, "summary") else {}
                    _emit_asr_telemetry(directory, {
                        "event": "asr_window",
                        "workerKind": worker_kind,
                        "chapter": row["chapter"],
                        "completed": len(records),
                        "total": total,
                        "windowsInWorker": windows_in_worker,
                        "asrS": round(record["asr_s"], 3),
                        "freePct": cur_host.get("free_pct"),
                        "vmPressureLevel": cur_host.get("vm_pressure_level"),
                        "swapMib": round(cur_host["swap_mib"], 2) if "swap_mib" in cur_host else None,
                        "loadSwapGrowthMib": g_sum.get("loadSwapGrowthMib"),
                        "inferenceSwapGrowthMib": g_sum.get("inferenceSwapGrowthMib"),
                        "totalSwapGrowthMib": g_sum.get("totalSwapGrowthMib"),
                        "gcObjects": len(gc.get_objects()),
                        "rssPeakMb": current_process_rss_mb(),
                        **_mlx_mem_snapshot(),
                    })
                    if len(records) < total:
                        recycle, reason = should_proactively_recycle(
                            host_sample=cur_host,
                            guard_summary=g_sum,
                            chunks_in_worker=windows_in_worker,
                        )
                        if recycle:
                            _emit_asr_telemetry(directory, {
                                "event": "asr_proactive_recycle",
                                "workerKind": worker_kind,
                                "chapter": row["chapter"],
                                "completed": len(records),
                                "total": total,
                                "reason": reason,
                                "guardSummary": g_sum,
                                "rssPeakMb": current_process_rss_mb(),
                                **_mlx_mem_snapshot(),
                            })
                            raise WorkerRecycleRequested(reason or "proactive_asr_memory_recycle", g_sum)
            atomic_json(directory / name, {**expected, "segments": records,
                        "totals": rates(records), "wall_s": time.monotonic() - started})
            print(directory, f"WER={rates(records)['wer']:.3%}", flush=True)


def hierarchical_stage1_suspect(row, hypothesis, duration_s, language="it"):
    """Candidate Stage 1 screen (Parakeet + equivalence-aware comparison).

    Returns (escalate: bool, reason: str, eq_counts: dict).
    """
    from studio98.equivalence import equivalence_edit_counts
    from studio98.multilingual import has_foreign_content

    text = row.get("spoken_text") or row.get("text", "")
    counts, _ = equivalence_edit_counts(text, hypothesis, language)
    words = counts["words"]
    if counts["deletions"] > 0 or counts["repeated_trigrams"] > 0:
        return True, "deletion_or_repetition", counts
    if words == 0 and counts["insertions"] > 0:
        return True, "nonspeech_hallucination", counts
    wps = words / max(0.25, duration_s)
    if words >= 5 and (wps < 1.1 or wps > 5.2):
        return True, "abnormal_speaking_rate", counts
    if words <= 3:
        if duration_s > 4.5 or (words > 0 and duration_s < 0.35):
            return True, "short_chunk_duration_anomaly", counts
        return False, "short_chunk_numeric_tolerated", counts
    if has_foreign_content(text, language):
        if (counts["substitutions"] + counts["insertions"]) >= max(3, words * 0.35):
            return True, "foreign_high_mismatch", counts
        return False, "foreign_zero_deletion_tolerated", counts
    if (counts["substitutions"] + counts["insertions"]) >= max(2, words * 0.15):
        return True, "standard_mismatch", counts
    return False, "clean", counts


