"""Model-independent source, checkpoint and Apple Books operations."""
from bisect import bisect_right
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from studio98.text import atomic_json, boundary_priority, lexical_projection, load_json, sha

RATE = 24000
LANGUAGE_TAG = {"en": "eng", "it": "ita"}
BLOCKS = set("address article aside blockquote div dl dt dd figure figcaption footer h1 h2 h3 h4 h5 h6 header hr li main p pre section table td th tr".split())


PARAGRAPH_BREAK = re.compile(r"\n[^\S\n]*\n|\f")
BOUNDARY_MARKS = frozenset(".!?…;:,–—")


def partition(text, count, target, maximum, char_cap, policy):
    """Return a lossless partition of extracted Unicode offsets."""
    words = list(re.finditer(r"\S+", text))
    if not words:
        return
    start = 0
    index = 0
    while index < len(words):
        choices = []
        for next_index in range(index + 1, len(words) + 1):
            stop = words[next_index].start() if next_index < len(words) else len(text)
            word_end = words[next_index - 1].end()
            # Bound work before constructing ever larger candidates.
            if word_end - words[index].start() > char_cap:
                break
            spoken = lexical_projection(text[start:stop])
            length = count(spoken)
            if length > maximum:
                break
            gap = text[word_end:stop]
            paragraph = bool(PARAGRAPH_BREAK.search(gap))
            left = words[next_index - 1][0].rstrip('"”’»)]}')
            # The existing scorer also excludes abbreviations and single initials.
            rank = boundary_priority(text[max(start, word_end - 40):word_end], min(word_end - start, 40)) if (
                left and left[-1] in BOUNDARY_MARKS
            ) else 0
            rank = 9 if paragraph and policy != "legacy" else rank
            score = rank * (8 if policy == "adaptive" else 5) - abs(target - length)
            if length < target * .48 and not paragraph and not (policy == "adaptive" and rank >= 5):
                score -= target
            choices.append((score, next_index, stop, spoken, length, rank))
            if next_index == len(words) or (paragraph and policy != "legacy"):
                break
        if not choices:
            raise ValueError(f"Token exceeds the segment budget at source offset {words[index].start()}")
        if choices[-1][1] == len(words) or choices[-1][-1] == 9:
            choice = choices[-1]
        elif policy == "legacy":
            choice = next((row for row in reversed(choices) if row[-1] == 5), choices[-1])
        elif policy == "adaptive":
            ling = [row for row in choices if row[-1] >= 5]
            choice = max(ling) if ling else max(choices)
        else:
            choice = max(choices)
        _, index, stop, spoken, length, rank = choice
        yield start, stop, spoken, length, rank
        start = stop


def make_plan(sections, config, count, chapters=None, preview=None, splitter=None):
    rows = []
    for number, (source, title, raw) in enumerate(sections, 1):
        if chapters and not chapters[0] <= number <= chapters[1]:
            continue
        title = title or f"{'Capitolo' if config['language'] == 'it' else 'Chapter'} {number}"
        policy = config["segment"]
        if splitter is None:
            spans = partition(raw, count, config["target"], config["max_input"], config["chars"], policy)
        else:
            spans = splitter(raw)
        cursor = 0
        for start, end, spoken, length, rank in spans:
            if preview is not None and len(rows) == preview:
                return rows
            if start != cursor or lexical_projection(raw[start:end]) != spoken:
                raise ValueError(f"Source coverage failed in chapter {number} at {start}")
            row = {"id": len(rows) + 1, "chapter": number, "title": title, "source": source,
                   "start": start, "end": end, "raw": raw[start:end], "text": spoken,
                   "text_units": length, "boundary": rank}
            use_v2 = config.get("normalizer_version", "v2") != "v1"
            if use_v2:
                from studio98.normalizer_v2 import compile_for_narration_v2
                compiled = compile_for_narration_v2(raw[start:end], config.get("language", "it"))
                row["normalizer"] = compiled["normalizer"]
            else:
                from studio98.compiler import compile_for_narration
                compiled = compile_for_narration(spoken, config.get("language", "it"))
            if compiled["non_speech"] is not None:
                row["non_speech"] = compiled["non_speech"]
                if compiled["voxtral_input"]:
                    row["spoken_text"] = compiled["voxtral_input"]
            else:
                if compiled["spoken_representation"] != compiled["canonical_text"]:
                    candidate_spoken = compiled["spoken_representation"]
                    if use_v2 and count(candidate_spoken) > config["max_input"]:
                        row["normalization_budget_fallback"] = True
                        row.pop("normalizer", None)
                    else:
                        row["spoken_text"] = candidate_spoken
                        row["normalization"] = compiled["mappings"]
                if compiled["ambiguities"]:
                    row["ambiguities"] = compiled["ambiguities"]
            rows.append(row)
            cursor = end
        if raw.strip() and cursor != len(raw):
            raise ValueError(f"Incomplete source coverage in chapter {number}")
    if not rows:
        raise ValueError("The selection contains no readable text")
    return rows


@contextmanager
def lock_book(directory):
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Keep one inode for the lifetime of the book directory. flock releases on process exit.
    with (directory / ".book.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(f"Book is in use: {directory}") from exc
        yield


def temporary_file(path, writer):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=path.suffix, delete=False) as temporary:
        pending = Path(temporary.name)
    try:
        writer(pending)
        with pending.open("rb") as stream:
            os.fsync(stream.fileno())
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def checkpoint(directory, row, identity):
    stem = f"{row['id']:07}"
    path = directory / "wav" / f"{stem}.wav"
    receipt = path.with_suffix(".json")
    if not path.is_file() or not receipt.is_file():
        return path, None
    try:
        record = load_json(receipt)
        if record["job"] == identity and record["id"] == row["id"] and record["sha256"] == sha(path):
            return path, record
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return path, None


def audio_stats(audio, sr):
    import numpy as np

    assert audio.ndim == 1 and len(audio) and np.isfinite(audio).all()
    window = sr // 100
    frames = audio[:len(audio) // window * window].reshape(-1, window)
    active = np.flatnonzero(np.sqrt(np.mean(frames**2, axis=1)) > 10**(-45 / 20))
    return {
        "samples": len(audio),
        "sample_rate": sr,
        "seconds": len(audio) / sr,
        "peak": float(np.max(np.abs(audio))),
        "rms": float(np.sqrt(np.mean(audio**2))),
        "clipped_samples": int(np.count_nonzero(np.abs(audio) >= 1)),
        "leading_quiet_s": float(active[0] / 100) if active.size else None,
        "trailing_quiet_s": float((len(frames) - active[-1] - 1) / 100) if active.size else None,
    }


def waveform(audio, *, allow_silence=False):
    import numpy as np

    if audio.ndim != 1 or audio.size < RATE // 5 or not np.isfinite(audio).all():
        raise ValueError("Invalid or very short mono PCM")
    stats = audio_stats(audio, RATE)
    if stats["leading_quiet_s"] is None and not allow_silence:
        raise ValueError("No active waveform detected")
    blocks = audio[:len(audio) // 240 * 240].reshape(-1, 240)
    quiet = np.sqrt(np.mean(blocks**2, axis=1)) <= 10**(-45 / 20)
    edges = np.flatnonzero(np.diff(np.r_[False, quiet, False]))
    rests = (edges[1::2] - edges[::2]) / 100
    stats["longest_quiet_s"] = float(max(rests, default=0))
    stats["quiet_fraction"] = float(quiet.mean())
    stats["pauses_s"] = [round(float(value), 2) for value in rests if value >= .12]
    return stats


def save_audio(directory, row, identity, audio, frames, attempt):
    import numpy as np
    import soundfile as sf

    audio = np.asarray(audio, dtype=np.float32)
    is_pause = attempt == "deterministic_pause"
    stats = waveform(audio, allow_silence=is_pause)
    wpm = 0.0 if is_pause else 60 * len(row["text"].split()) / stats["seconds"]
    flags = []
    if not is_pause and (wpm > 300 or wpm < 65):
        flags.append("rate")
    if not is_pause and (stats["longest_quiet_s"] > 2.0 or stats["quiet_fraction"] > .72):
        flags.append("quiet")
    if stats["clipped_samples"]:
        flags.append("clipping")
    path, _ = checkpoint(directory, row, identity)
    temporary_file(path, lambda pending: sf.write(pending, audio, RATE, subtype="FLOAT"))
    receipt = {"id": row["id"], "job": identity, "sha256": sha(path), "codec_frames": frames,
               "attempt": attempt, "wpm": wpm, "flags": flags, **stats}
    atomic_json(path.with_suffix(".json"), receipt)
    return receipt


def processed_checkpoint(directory, row, identity, postprocess_id, raw_sha):
    stem = f"{row['id']:07}"
    path = directory / "processed" / postprocess_id / f"{stem}.wav"
    receipt = path.with_suffix(".json")
    if not path.is_file() or not receipt.is_file():
        return path, None
    try:
        record = load_json(receipt)
        if (record["job"] == identity and record["id"] == row["id"]
                and record.get("postprocess") == postprocess_id
                and record.get("raw_sha256") == raw_sha
                and record["sha256"] == sha(path)):
            return path, record
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return path, None


def save_processed_audio(directory, row, identity, postprocess_id, raw_sha, audio, *, is_pause=False):
    import numpy as np
    import soundfile as sf

    audio = np.asarray(audio, dtype=np.float32)
    stats = waveform(audio, allow_silence=is_pause)
    if stats["clipped_samples"]:
        raise ValueError(f"Post-processed chunk {row['id']} has clipped samples")
    path, _ = processed_checkpoint(directory, row, identity, postprocess_id, raw_sha)
    temporary_file(path, lambda pending: sf.write(pending, audio, RATE, subtype="FLOAT"))
    receipt = {"id": row["id"], "job": identity, "postprocess": postprocess_id,
               "raw_sha256": raw_sha, "sha256": sha(path), **stats}
    atomic_json(path.with_suffix(".json"), receipt)
    return receipt


def escape_meta(value):
    return re.sub(r"([\\;#=\n])", r"\\\1", str(value).replace("\r", ""))


def probe(path):
    proc = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_chapters", "-of", "json", str(path)],
                          check=True, capture_output=True)
    return json.loads(proc.stdout)


def verify_m4b(path, timeline, language, require_cover):
    media = probe(path)
    audio = [stream for stream in media["streams"] if stream["codec_type"] == "audio"]
    if len(audio) != 1:
        raise ValueError("Expected exactly one audio stream")
    stream = audio[0]
    if (stream["codec_name"], stream["profile"], stream["channels"], int(stream["sample_rate"]),
        stream.get("tags", {}).get("language")) != ("aac", "LC", 1, RATE, language):
        raise ValueError("Unexpected M4B audio parameters or language")
    if abs(float(stream["duration"]) - timeline[-1]["end"] / RATE) > .05:
        raise ValueError("Encoded audio duration differs from the PCM timeline")
    chapters = media["chapters"]
    if len(chapters) != len(timeline) or any(
        abs(float(ch["start_time"]) - ref["start"] / RATE) > .002
        or abs(float(ch["end_time"]) - ref["end"] / RATE) > .002
        or ch.get("tags", {}).get("title") != ref["title"]
        for ch, ref in zip(chapters, timeline)
    ):
        raise ValueError("M4B chapter metadata differs from the PCM timeline")
    if require_cover and not any(s.get("disposition", {}).get("attached_pic") for s in media["streams"]):
        raise ValueError("Embedded cover was not discoverable")
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-map", "0:a", "-f", "null", "-"],
                   check=True)


@dataclass(frozen=True)
class AssemblyProof:
    """Immutable proof of exact ordered approved waveform hashes for M4B assembly."""

    job_id: str
    manifest_id: str
    narrator_id: str
    postprocess_id: str
    phase: str
    evidence_sha256: str
    audio_binding_sha256: str
    ordered_chunks: tuple[tuple[int, str, str], ...]


def final_verified(directory, manifest, postprocess_id="none", expected_content_sha=None, expected_binding_sha=None):
    final = directory / "audiobook.m4b"
    receipt = directory / "assembly.json"
    if final.is_file() and receipt.is_file() and (directory / "timestamps.json").is_file():
        record = load_json(receipt)
        if (record.get("job") == manifest["id"] and record.get("postprocess", "none") == (postprocess_id or "none")
                and (expected_content_sha is None or record.get("contentSha256") == expected_content_sha)
                and (expected_binding_sha is None or record.get("audioBindingSha256") == expected_binding_sha)
                and record["sha256"] == sha(final)
                and record["timestamps_sha256"] == sha(directory / "timestamps.json")):
            return record
    return None


def assemble(directory, manifest, postprocess_id="none", content_sha=None, *, proof=None):
    import hashlib
    import io
    import numpy as np
    import soundfile as sf
    from studio98.cover import repair_cover
    from studio98.postprocess import POSTPROCESS_CONFIGS
    from studio98.store import StudioError

    postprocess_id = postprocess_id or "none"
    rows = manifest["chunks"]
    effective_content_sha = content_sha
    effective_binding_sha = None
    if proof is not None:
        if not isinstance(proof, AssemblyProof):
            raise StudioError("artifact_conflict", "Assembly requires a valid AssemblyProof instance.")
        if (proof.manifest_id != manifest["id"]
                or proof.postprocess_id != postprocess_id
                or len(proof.ordered_chunks) != len(rows)):
            raise StudioError("artifact_conflict", "AssemblyProof does not match manifest or postprocess preset.")
        effective_content_sha = proof.evidence_sha256
        effective_binding_sha = proof.audio_binding_sha256
        if record := final_verified(
            directory,
            manifest,
            postprocess_id,
            expected_content_sha=effective_content_sha,
            expected_binding_sha=effective_binding_sha,
        ):
            return record
    elif content_sha is not None:
        if record := final_verified(directory, manifest, postprocess_id, expected_content_sha=content_sha):
            return record
    started = time.monotonic()
    raw_verified = [checkpoint(directory, row, manifest["id"]) for row in rows]
    if any(record is None for _, record in raw_verified):
        raise ValueError("Assembly requires all configuration-matched WAV checkpoints")
    if postprocess_id == "none":
        verified = raw_verified
    else:
        verified = [processed_checkpoint(directory, row, manifest["id"], postprocess_id, raw_rec["sha256"])
                    for row, (_, raw_rec) in zip(rows, raw_verified)]
        if any(record is None for _, record in verified):
            raise ValueError(f"Assembly requires all post-processed ({postprocess_id}) WAV checkpoints")
    pp_cfg = POSTPROCESS_CONFIGS.get(postprocess_id)
    pause_scale = pp_cfg["pause_scale"] if pp_cfg else 1.0
    language = LANGUAGE_TAG[manifest["config"]["language"]]
    timestamps, chapters = [], []
    frame = 0
    output = directory / "audiobook.m4b"
    with tempfile.TemporaryDirectory(dir=directory, prefix=".assembly-") as work:
        work = Path(work)
        combined = work / "book.wav"
        with sf.SoundFile(combined, "w", samplerate=RATE, channels=1, subtype="FLOAT", format="RF64") as pcm:
            for index, (row, (wav, record)) in enumerate(zip(rows, verified)):
                raw_bytes = wav.read_bytes()
                actual_sha = hashlib.sha256(raw_bytes).hexdigest()
                if actual_sha != record["sha256"]:
                    raise StudioError("artifact_conflict", f"Chunk {row['id']} waveform changed during assembly.")
                if proof is not None:
                    exp_chunk_id, exp_raw_sha, exp_out_sha = proof.ordered_chunks[index]
                    raw_rec_sha = raw_verified[index][1]["sha256"]
                    if row["id"] != exp_chunk_id or raw_rec_sha != exp_raw_sha or actual_sha != exp_out_sha:
                        raise StudioError(
                            "artifact_conflict",
                            f"Chunk {row['id']} waveform differs from approved assembly proof.",
                        )
                audio, rate = sf.read(io.BytesIO(raw_bytes), dtype="float32")
                del raw_bytes
                if rate != RATE or audio.ndim != 1 or len(audio) != record["samples"]:
                    raise ValueError(f"PCM shape disagrees with checkpoint {row['id']}")
                if not chapters or row["chapter"] != chapters[-1]["chapter"]:
                    chapters.append({"chapter": row["chapter"], "title": row["title"], "start": frame})
                start = frame
                pcm.write(audio)
                frame += len(audio)
                gap = 0
                if index + 1 < len(rows) and rows[index + 1]["chapter"] == row["chapter"]:
                    gap_ms = manifest["config"]["paragraph_ms"] if row["boundary"] == 9 else 0
                    gap = max(0, round((gap_ms * pause_scale / 1000 - (record.get("trailing_quiet_s") or 0.0)
                                        - (verified[index + 1][1].get("leading_quiet_s") or 0.0)) * RATE))
                    pcm.write(np.zeros(gap, dtype=np.float32))
                chapters[-1]["end"] = frame + gap
                timestamps.append({**row, "start_sample": start, "end_sample": frame,
                                   "start_seconds": start / RATE, "end_seconds": frame / RATE,
                                   "following_pause_samples": gap})
                frame += gap
        metadata = work / "chapters.txt"
        tags = {"title": manifest["title"], "album": manifest["title"], "artist": manifest["author"], "genre": "Audiobook"}
        with metadata.open("w", encoding="utf-8") as file:
            file.write(";FFMETADATA1\n" + "".join(f"{key}={escape_meta(value)}\n" for key, value in tags.items()))
            for chapter in chapters:
                file.write(f"[CHAPTER]\nTIMEBASE=1/{RATE}\nSTART={chapter['start']}\nEND={chapter['end']}\n"
                           f"title={escape_meta(chapter['title'])}\n")
        encoded = work / "encoded.m4b"
        # Headroom is global and gain-only. The original PCM is retained.
        peak = max(record["peak"] for _, record in verified)
        gain = min(1., .98 / peak)
        subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-nostdin", "-i", str(combined),
                        "-f", "ffmetadata", "-i", str(metadata), "-map", "0:a", "-map_metadata", "1",
                        "-map_chapters", "1", "-af", f"volume={gain:.9f}", "-c:a", "aac", "-profile:a", "aac_low",
                        "-b:a", "96k", "-metadata:s:a:0", f"language={language}", str(encoded)], check=True)
        cover = directory / "cover"
        if manifest["cover_sha256"] and (not cover.is_file() or sha(cover) != manifest["cover_sha256"]):
            raise ValueError("Cover disagrees with the book manifest")
        tagged = work / "tagged.m4b"
        repair_cover(encoded, tagged, cover if manifest["cover_sha256"] else None,
                     author=manifest["author"] or None)
        before_verify = time.monotonic()
        verify_m4b(tagged, chapters, language, bool(manifest["cover_sha256"]))
        verified_at = time.monotonic()
        tagged.replace(output)
    atomic_json(directory / "timestamps.json", timestamps)
    result = {"sha256": sha(output), "job": manifest["id"], "postprocess": postprocess_id,
              "bytes": output.stat().st_size,
              "timestamps_sha256": sha(directory / "timestamps.json"), "audio_s": frame / RATE,
              "chapters": chapters, "assemble_s": before_verify - started, "verify_s": verified_at - before_verify,
              "gain": gain,
              **({"contentSha256": effective_content_sha} if effective_content_sha else {}),
              **({"audioBindingSha256": effective_binding_sha} if effective_binding_sha else {})}
    atomic_json(directory / "assembly.json", result)
    return result


def lookup(rows, seconds):
    index = bisect_right([row["start_seconds"] for row in rows], seconds) - 1
    if index < 0:
        raise ValueError("Timestamp precedes the audiobook")
    row = rows[index]
    end = row["end_seconds"] + row["following_pause_samples"] / RATE
    if not seconds < end:
        raise ValueError("Timestamp follows the audiobook")
    return {**row, "in_following_pause": seconds >= row["end_seconds"]}


