"""Traceable manifest migration for interrupted Studio 98 jobs."""
import json
from pathlib import Path
import shutil

from studio98.book import RATE, checkpoint, save_audio, temporary_file, waveform
from studio98.manifest import checked_manifest, digest
from studio98.nonspeech import classify_non_speech
from studio98.normalize import normalize_for_narration
from studio98.recovery import attempt_directory, candidate_id, chunk_directory, commit_candidate
from studio98.text import atomic_json, load_json, sha


def migrate_manifest_revision(directory, target_ids, *, apply=False):
    """Create a traceable manifest revision updating only target_ids metadata."""
    manifest = checked_manifest(directory)
    old_id = manifest["id"]
    lang = manifest["config"].get("language", "it")
    target_set = set(target_ids)

    updated_chunks = []
    changed_ids = []
    preserved_ids = []
    for row in manifest["chunks"]:
        if row["id"] in target_set:
            new_row = dict(row)
            norm = normalize_for_narration(row["text"], lang)
            if norm["changed"]:
                new_row["spoken_text"] = norm["spoken"]
                new_row["normalization"] = norm["spans"]
            if ns := classify_non_speech(new_row.get("spoken_text", row["text"]), lang):
                new_row["non_speech"] = ns
                if ns["spoken"]:
                    new_row["spoken_text"] = ns["spoken"]
            updated_chunks.append(new_row)
            changed_ids.append(row["id"])
        else:
            updated_chunks.append(row)
            preserved_ids.append(row["id"])

    payload = {key: value for key, value in manifest.items() if key != "id"}
    payload["chunks"] = updated_chunks
    new_id = digest(payload)
    new_manifest = {"id": new_id, **payload}

    report = {
        "old_manifest_id": old_id,
        "new_manifest_id": new_id,
        "changed_chunk_ids": changed_ids,
        "preserved_chunk_count": len(preserved_ids),
    }

    if not apply:
        return report

    backup = directory / "manifest.pre-migration.json"
    if not backup.is_file():
        temporary_file(backup, lambda pending: shutil.copyfile(directory / "manifest.json", pending))

    # Update group receipts and preserved chunk receipts to bind to the new manifest revision
    # without touching any valid PCM waveform on disk.
    for gpath in sorted((directory / "groups").glob("*.json")):
        rec = load_json(gpath)
        if rec["manifest"] == old_id:
            rec["manifest"] = new_id
            atomic_json(gpath, rec)

    for cid in preserved_ids:
        receipt_path = directory / "wav" / f"{cid:07}.json"
        if receipt_path.is_file():
            rec = load_json(receipt_path)
            if rec.get("job") == old_id:
                rec["job"] = new_id
                atomic_json(receipt_path, rec)

    # Also update original.json job id for any already-recovered chunks in preserved_ids
    for cid in preserved_ids:
        orig_json = chunk_directory(directory, cid) / "original.json"
        if orig_json.is_file():
            rec = load_json(orig_json)
            if rec.get("job") == old_id:
                rec["job"] = new_id
                atomic_json(orig_json, rec)

    atomic_json(directory / "manifest.json", new_manifest)
    atomic_json(directory / "migration-report.json", report)
    return report
