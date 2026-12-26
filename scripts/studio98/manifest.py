"""Frozen synthesis plan and waveform verification."""
import hashlib
import json

from studio98.book import RATE, checkpoint, final_verified, temporary_file, waveform
from studio98.text import atomic_json, load_json, sha


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def initialize(directory, source, book, config, rows, model, *, source_analysis_sha256=None):
    title, author, _, cover = book
    cover_hash = hashlib.sha256(cover).hexdigest() if cover else None
    data = {"schema": 1, "source_sha256": sha(source), "title": title, "author": author,
            "cover_sha256": cover_hash, "config": config, "model": model,
            "chunks": rows}
    if source_analysis_sha256 is not None:
        data["source_analysis_sha256"] = source_analysis_sha256
    manifest = {"id": digest(data), **data}
    path = directory / "manifest.json"
    if path.exists() and load_json(path) != manifest:
        raise ValueError("This directory belongs to a different source, model or configuration")
    if cover and (not (directory / "cover").is_file() or sha(directory / "cover") != cover_hash):
        temporary_file(directory / "cover", lambda pending: pending.write_bytes(cover))
    if not path.exists():
        atomic_json(path, manifest)
    return manifest


def checked_manifest(directory):
    manifest = load_json(directory / "manifest.json")
    if manifest["id"] != digest({key: value for key, value in manifest.items() if key != "id"}):
        raise ValueError("Book manifest checksum mismatch")
    return manifest


def verify_checkpoints(directory, manifest, require_content=False, postprocess_id=None):
    import soundfile as sf
    from studio98.book import waveform

    failures, flagged = [], []
    for row in manifest["chunks"]:
        path, receipt = checkpoint(directory, row, manifest["id"])
        if receipt is None:
            failures.append(row["id"])
            continue
        try:
            audio, rate = sf.read(path, dtype="float32")
            if rate != RATE or waveform(audio, allow_silence=receipt.get("attempt") == "deterministic_pause")["samples"] != receipt["samples"]:
                raise ValueError("PCM shape mismatch")
        except (OSError, RuntimeError, ValueError):
            failures.append(row["id"])
            continue
        if receipt["flags"]:
            flagged.append(row["id"])
    if postprocess_id is None:
        v_path = directory / "verification.json"
        postprocess_id = load_json(v_path).get("postprocess", "none") if v_path.is_file() else "none"
    final = final_verified(directory, manifest, postprocess_id)
    content = None
    if (directory / "quality.json").is_file():
        from studio98.metrics import needs_review, verified_quality
        if value := verified_quality(directory, manifest):
            content = {**value["totals"],
                       "suspect_ids": [row["id"] for row in value["segments"] if needs_review(row)]}
    result = {"chunks": len(manifest["chunks"]), "failed_chunks": failures, "flagged_chunks": flagged,
              "verified_m4b": final is not None, "content": content}
    corrupt_final = (directory / "audiobook.m4b").exists() and final is None
    if failures or corrupt_final or (require_content and (content is None or content["suspect_ids"])):
        raise ValueError(json.dumps(result))
    return result
