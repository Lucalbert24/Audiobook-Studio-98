"""Bounded recovery with an immutable original and per-attempt audio and evidence."""
from functools import partial
import re
import shutil
import time

from studio98.book import RATE, checkpoint, partition, save_audio, temporary_file, waveform
from studio98.engine import InvalidOutput
from studio98.manifest import digest
from studio98.nonspeech import classify_non_speech, render_deterministic_pause
from studio98.compiler import compile_for_narration
from studio98.quality import replacement_passes
from studio98.runtime import mlx_lease, python
from studio98.store import StudioError
from studio98.text import abbreviation_boundary, atomic_json, lexical_projection, load_json, sha, tokens

MAX_ATTEMPTS = 3


def chunk_directory(directory, chunk):
    return directory / "recovery" / f"{chunk:07}"


def attempt_directory(directory, row, attempt):
    return chunk_directory(directory, row["id"]) / f"attempt-{attempt:02}"


def candidate_id(manifest, row, attempt):
    return digest([manifest["id"], "studio-recovery-2", row["id"], attempt])


def original_checkpoint(directory, row, manifest):
    folder = chunk_directory(directory, row["id"])
    journal = folder / "acceptance.json"
    if not journal.is_file():
        return checkpoint(directory, row, manifest["id"])
    record = load_json(journal)
    wav, receipt = folder / "original.wav", folder / "original.json"
    original = load_json(receipt)
    if (original["job"] != manifest["id"] or original["id"] != row["id"] or
            original["sha256"] != record["original"] or original["sha256"] != sha(wav)):
        raise StudioError("checkpoint_conflict", "Recovery journal disagrees with the original waveform.")
    return wav, original


def apply_acceptance(directory, manifest, row, decision):
    folder = chunk_directory(directory, row["id"])
    attempt = decision.get("attempt")
    if attempt is None:
        # Legacy one-attempt receipts stored the candidate directly in the chunk directory.
        identity = digest([manifest["id"], "studio-recovery-1", row["id"]])
    else:
        folder = attempt_directory(directory, row, attempt)
        identity = candidate_id(manifest, row, attempt)
        if any(sha(folder / "scores" / file) != checksum for file, checksum in decision["evidence"].items()):
            raise StudioError("checkpoint_conflict", "A committed recovery has changed verification evidence.")
    replacement, candidate = checkpoint(folder, row, identity)
    if not candidate or decision["selected"] != candidate["sha256"]:
        raise StudioError("checkpoint_conflict", "A committed recovery has no verified candidate.")
    wav, saved = checkpoint(directory, row, manifest["id"])
    if saved and saved["sha256"] == candidate["sha256"]:
        return
    original, record = original_checkpoint(directory, row, manifest)
    if wav.is_file() and sha(wav) not in {record["sha256"], candidate["sha256"]}:
        raise StudioError("checkpoint_conflict", "A recovery journal cannot replace changed audio.")
    assembly = directory / "assembly.json"
    if assembly.is_file():
        history = directory / "recovery" / "assemblies" / sha(assembly)
        for file in ("audiobook.m4b", "timestamps.json", "assembly.json"):
            path = directory / file
            if path.is_file():
                temporary_file(history / file, lambda pending: shutil.copyfile(path, pending))
        # Invalidate the old assembly before a verified replacement changes the input.
        assembly.unlink()
        (directory / "audiobook.m4b").unlink(missing_ok=True)
        (directory / "timestamps.json").unlink(missing_ok=True)
    temporary_file(wav, lambda pending: shutil.copyfile(replacement, pending))
    atomic_json(wav.with_suffix(".json"), {**candidate, "job": manifest["id"]})


def finish_incomplete_recovery(directory, manifest):
    for row in manifest["chunks"]:
        folder = chunk_directory(directory, row["id"])
        journal = folder / "acceptance.json"
        if journal.is_file():
            decision = load_json(journal)
            apply_acceptance(directory, manifest, row, decision)
            if decision.get("attempt") is None and not (folder / "decision.json").is_file():
                atomic_json(folder / "decision.json", decision)


def commit_candidate(directory, manifest, row, decision):
    path, original = original_checkpoint(directory, row, manifest)
    folder = chunk_directory(directory, row["id"])
    temporary_file(folder / "original.wav", lambda pending: shutil.copyfile(path, pending))
    atomic_json(folder / "original.json", original)
    atomic_json(folder / "acceptance.json", decision)
    apply_acceptance(directory, manifest, row, decision)


def recovery_status(verified, problems, recovered, remaining=None):
    return {"verifiedChunks": verified, "problematicChunks": len(problems), "recoveredChunks": len(recovered),
            "manualReviewChunks": None if remaining is None else len(remaining)}


def split_sentences(raw):
    """Split raw text into lossless sentence spans, respecting abbreviations and quotes."""
    spans = []
    start = 0
    for match in re.finditer(r"([.!?;]+[\"”’»)\]]*)(?:\s+|$)", raw):
        cut = match.end()
        punct_end = match.start(1) + 1
        if match.group(1).startswith(".") and abbreviation_boundary(raw, punct_end):
            continue
        piece = lexical_projection(raw[start:cut])
        if piece:
            spans.append((start, cut, piece))
            start = cut
    if start < len(raw):
        tail = lexical_projection(raw[start:])
        if tail:
            spans.append((start, len(raw), tail))
        elif spans:
            prev_s, _, prev_t = spans[-1]
            spans[-1] = (prev_s, len(raw), prev_t)
    return spans


def fade_edges(pcm, fade_ms=12, rate=RATE):
    import numpy as np

    n = int(rate * fade_ms / 1000)
    if len(pcm) < 2 * n or n <= 0:
        return pcm
    out = pcm.copy()
    ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)
    out[:n] *= ramp
    out[-n:] *= ramp[::-1]
    return out


def trim_silence(pcm, thresh=0.005, pad_ms=30, rate=RATE):
    import numpy as np

    idx = np.where(np.abs(pcm) > thresh)[0]
    if len(idx) == 0:
        return pcm
    pad = int(rate * pad_ms / 1000)
    return pcm[max(0, idx[0] - pad):min(len(pcm), idx[-1] + pad)]


def join_audio_parts(parts, gap_ms=260, rate=RATE):
    import numpy as np

    if len(parts) == 1:
        return parts[0]
    gap = np.zeros(int(rate * gap_ms / 1000), dtype=np.float32)
    out = []
    for idx, part in enumerate(parts):
        cleaned = fade_edges(trim_silence(part, rate=rate), fade_ms=12, rate=rate)
        if idx > 0:
            out.append(gap)
        out.append(cleaned)
    return np.concatenate(out)


def check_join_quality(parts, joined, rate=RATE):
    """Verify splice boundaries have no clicks, DC offset, or unintended silences."""
    import numpy as np

    stats = waveform(joined)
    dc = float(np.mean(joined))
    max_diff = float(np.max(np.abs(np.diff(joined)))) if len(joined) > 1 else 0.0
    rms_values = [float(np.sqrt(np.mean(p**2))) for p in parts if len(p)]
    rms_ratio = (max(rms_values) / max(1e-6, min(rms_values))) if len(rms_values) >= 2 else 1.0
    ok = (
        abs(dc) < 0.01
        and max_diff < 0.35
        and stats["longest_quiet_s"] <= 1.5
        and stats["clipped_samples"] == 0
        and rms_ratio <= 4.0
    )
    return {"ok": ok, "dc": dc, "max_diff": max_diff, "rms_ratio": rms_ratio,
            "longest_quiet_s": stats["longest_quiet_s"]}


def recovery_parts(row, config, attempt):
    if attempt == 1:
        return [(0, len(row["raw"]), row["text"])]
    raw = row["raw"]
    sentences = split_sentences(raw)
    if len(sentences) >= 2 and all(len(t) <= config["chars"] for _, _, t in sentences):
        if " ".join(t for _, _, t in sentences) == row["text"]:
            return sentences
    # Prefer the same linguistic boundaries as the main synthesis plan.
    # An unbreakable token keeps the original span and gets only a different seed.
    cap = min(config["chars"], max(80, (len(raw) + attempt - 1) // attempt))
    try:
        parts = [(start, end, text) for start, end, text, _, _ in
                 partition(raw, len, max(40, cap * 3 // 4), cap, cap, config["segment"])]
    except ValueError:
        return [(0, len(raw), row["text"])]
    if not parts or parts[0][0] != 0 or parts[-1][1] != len(raw) or any(
            left[1] != right[0] for left, right in zip(parts, parts[1:])):
        raise StudioError("checkpoint_conflict", "Split recovery does not cover the original source span.")
    if " ".join(text for _, _, text in parts) != row["text"]:
        raise StudioError("checkpoint_conflict", "Split recovery changed the spoken reference.")
    return parts


def generate_recovery(store, ident, directory, manifest):
    import numpy as np
    import soundfile as sf
    from studio98.pipeline import cancel_guard, narration_factory, pcm_hash

    request = load_json(directory / "recovery" / "pending.json")
    attempt, ids = request["attempt"], request["ids"]
    rows = {r["id"]: r for r in manifest["chunks"]}
    if (request["manifest"] != manifest["id"] or type(attempt) is not int or
            not 1 <= attempt <= MAX_ATTEMPTS or len(ids) != len(set(ids)) or not set(ids) <= rows.keys()):
        raise StudioError("checkpoint_conflict", "Recovery request differs from the frozen source.")
    config = manifest["config"]
    use_adaptive = bool(config.get("adaptive_memory"))
    lease_cm = mlx_lease(adaptive=True) if use_adaptive else mlx_lease()
    with lease_cm as (guard, _):
        from studio98.pipeline import wrap_cancel_guard
        engine = narration_factory(config, wrap_cancel_guard(store, ident, guard))
        try:
            for chunk in ids:
                store.check_cancel(ident)
                row = rows[chunk]
                folder = attempt_directory(directory, row, attempt)
                identity = candidate_id(manifest, row, attempt)
                folder.mkdir(parents=True, exist_ok=True)
                started = time.monotonic()
                parts, audio, frames = [], [], []
                try:
                    for part, (start, end, text) in enumerate(recovery_parts(row, config, attempt)):
                        # The unchanged Voxtral renderer adds this offset to the
                        # baseline per-chunk seed. Offset 2 was the legacy attempt.
                        offset = (attempt - 1) * 8192 + part * 257 + 2
                        seed = (config["seed"] + chunk * 65537 + offset) % 2**32
                        span = {**row, "text": text}
                        if config.get("normalizer_version", "v2") != "v1":
                            from studio98.normalizer_v2 import compile_for_narration_v2
                            spoken = compile_for_narration_v2(text, config.get("language", "it"))["voxtral_input"] or text
                        else:
                            spoken = compile_for_narration(text, config.get("language", "it"))["voxtral_input"] or text
                        piece = folder / f"part-{part:03}"
                        part_id = digest([identity, start, end, seed])
                        path, receipt = checkpoint(piece, span, part_id)
                        if receipt is None:
                            output, = engine.render([{**span, "text": spoken}], 1, offset)
                            if output.id != chunk:
                                raise InvalidOutput("Unassigned recovery output")
                            receipt = save_audio(piece, span, part_id, output.audio, output.frames, "recovery-part")
                        pcm, rate = sf.read(path, dtype="float32")
                        if rate != RATE or pcm.ndim != 1 or len(pcm) != receipt["samples"]:
                            raise StudioError("checkpoint_conflict", "Invalid recovery piece checkpoint.")
                        audio.append(pcm)
                        frames.append(receipt["codec_frames"])
                        parts.append({"start": row["start"] + start, "end": row["start"] + end, "seed": seed,
                                      "sha256": receipt["sha256"]})
                    candidate = join_audio_parts(audio)
                    join_report = check_join_quality(audio, candidate)
                    atomic_json(folder / "candidate.json", {"seconds": time.monotonic() - started, "parts": parts,
                                                             "joinQuality": join_report,
                                                             "pcmSha256": pcm_hash(candidate)})
                    saved = save_audio(folder, row, identity, candidate, sum(frames), "studio-recovery")
                    duration = saved["seconds"]
                    print(f"Recovery chunk {chunk}, attempt {attempt}: {duration:.2f} s", flush=True)
                except (InvalidOutput, ValueError) as error:
                    atomic_json(folder / "render-error.json", {"kind": "invalid_or_truncated_output",
                                                               "message": str(error), "parts": parts,
                                                               "seconds": time.monotonic() - started})
                    print(f"Recovery chunk {chunk}, attempt {attempt}: invalid output", flush=True)
        finally:
            engine.clear()


def recover(store, ident, directory, manifest, issues, verified):
    from studio98.pipeline import process_stage, windows

    problems = {issue["chunkId"] for issue in issues}
    by_chunk = {chunk: [issue for issue in issues if issue["chunkId"] == chunk] for chunk in problems}
    rows = [row for row in manifest["chunks"] if row["id"] in problems]
    recovered, history = set(), []
    for row in manifest["chunks"]:
        folder = chunk_directory(directory, row["id"])
        if (receipt := folder / "acceptance.json").is_file():
            recovered.add(row["id"])
        if (receipt := folder / "decision.json").is_file():
            history.append(load_json(receipt))

    def status(progress, final=False):
        remaining = problems - recovered if final else None
        store.progress(ident, "recovering", progress=progress, verificationProgress=1,
                       **recovery_status(verified, problems, recovered, remaining))

    for attempt in range(1, MAX_ATTEMPTS + 1):
        active, pending = [], []
        for row in rows:
            chunk = row["id"]
            original = chunk_directory(directory, chunk)
            if chunk in recovered or not tokens(row["text"]):
                continue
            if attempt == 1 and (original / "decision.json").is_file():
                continue  # This legacy attempt already used the first alternative seed.
            folder = attempt_directory(directory, row, attempt)
            decision = folder / "decision.json"
            if decision.is_file():
                previous = load_json(decision)
                history.append(previous)
                if previous["accepted"]:
                    raise StudioError("checkpoint_conflict", "Accepted candidate lost its recovery journal.")
                continue
            active.append((row, folder))
            if not (folder / "render-error.json").is_file() and not checkpoint(
                    folder, row, candidate_id(manifest, row, attempt))[1]:
                pending.append(chunk)
        if not active:
            continue
        status(84 + attempt)
        if pending:
            request = directory / "recovery" / "pending.json"
            request.parent.mkdir(exist_ok=True)
            atomic_json(request, {"manifest": manifest["id"], "ids": pending, "attempt": attempt})
            process_stage(store, ident, ["recover-audio", "--state", store.root, ident], directory / "recovery.log",
                          "recovery_failed", "Recovery stopped. Original and candidate checkpoints are retained.",
                          python=python("tts"), idle_seconds=900)
        scored = []
        for row, folder in active:
            if not (folder / "render-error.json").is_file():
                variant = {**manifest, "id": candidate_id(manifest, row, attempt), "chunks": [row]}
                windows(folder, variant, folder / "scores")
                scored.append(folder / "scores")
        for peer, profile in ((False, "whisper"), (True, "peer")):
            if scored:
                command = ["score", *scored] + (["--peer"] if peer else [])
                if manifest["config"].get("adaptive_memory"):
                    from studio98.recognize import count_valid_receipts
                    from studio98.supervisor import supervise_adaptive_worker
                    total_win = sum(len(load_json(d / "windows.json")["windows"]) for d in scored)
                    supervise_adaptive_worker(
                        worker_kind="peer" if peer else "whisper",
                        state_dir=directory,
                        total_units=total_win,
                        read_completed=lambda p=peer, s=scored: sum(count_valid_receipts(d, peer=p) for d in s),
                        run_worker=lambda cmd=command, pr=profile: process_stage(
                            store, ident, cmd, directory / "recovery.log", "recovery_failed",
                            "Candidate verification stopped. Checkpoint evidence is retained.",
                            python=python(pr), idle_seconds=900,
                        ),
                        check_cancel=lambda: store.check_cancel(ident),
                    )
                else:
                    process_stage(store, ident, command, directory / "recovery.log", "recovery_failed",
                                  "Candidate verification stopped. Checkpoint evidence is retained.",
                                  python=python(profile), idle_seconds=900)
        for row, folder in active:
            chunk = row["id"]
            _, old = original_checkpoint(directory, row, manifest)
            decision = {"id": chunk, "attempt": attempt, "original": old["sha256"],
                        "selected": old["sha256"], "accepted": False}
            error = folder / "render-error.json"
            if error.is_file():
                decision.update(load_json(error), reason="invalid_or_truncated_output")
            else:
                evidence_files = ["matched-whisper.json", "matched-peer.json", "windows.json"]
                scores = folder / "scores"
                first, second = [load_json(scores / name)["segments"][0] for name in evidence_files[:2]]
                _, candidate = checkpoint(folder, row, candidate_id(manifest, row, attempt))
                evidence = {name: sha(scores / name) for name in evidence_files}
                associated = all(score["chapter"] == chunk and score["sha256"] == candidate["sha256"]
                                 for score in (first, second))
                if not associated:
                    raise StudioError("checkpoint_conflict", "Candidate recognition evidence covers different audio.")
                accepted = candidate["sha256"] != old["sha256"] and replacement_passes(
                    tokens(row["text"]), first, second, old, candidate, by_chunk[chunk],
                    source_text=row["text"], default_language=manifest["config"].get("language", "it"))
                decision.update(load_json(folder / "candidate.json"), candidate=candidate["sha256"], evidence=evidence,
                                accepted=accepted, reason="verified_replacement" if accepted else "candidate_did_not_clear_gate")
                if accepted:
                    decision["selected"] = candidate["sha256"]
                    commit_candidate(directory, manifest, row, decision)
                    recovered.add(chunk)
            atomic_json(folder / "decision.json", decision)
            history.append(decision)
            status(84 + attempt)
    # Include journals already complete on entry, including previously verified attempts.
    recorded = {(item["id"], item.get("attempt")): item for item in history}
    for path in (directory / "recovery").glob("*/attempt-*/decision.json"):
        item = load_json(path)
        recorded[item["id"], item["attempt"]] = item
    for chunk in recovered:
        item = load_json(chunk_directory(directory, chunk) / "acceptance.json")
        recorded[chunk, item.get("attempt")] = item
    status(89, final=True)
    return list(recorded.values()), recovered
