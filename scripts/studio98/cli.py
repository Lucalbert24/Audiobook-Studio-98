"""Private SSH RPC worker and MacBook loopback broker entry point."""
import argparse
from contextlib import contextmanager, redirect_stdout
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback

from studio98.text import sha
from studio98.manifest import checked_manifest, digest
from studio98.book import checkpoint, final_verified, lock_book, lookup
from studio98.runtime import HOME, ROOT, STATE
from studio98.ingest import ANALYSIS_REVISION
from studio98.pipeline import accepted_review, book_metadata, can_publish, execute
from studio98.profiles import BACKEND_VERSION, ENGINE, profile, profiles
from studio98.store import Cancelled, RUNNING, Store, StudioError
from studio98.version import PROTOCOL_VERSION, build_identifier

LIMIT = 256 * 1024**2
LINE = 1024**2
ACCEPTED = {".epub", ".pdf", ".txt"}


def text(value, limit=300):
    if not isinstance(value, str) or len(value) > limit or any(
            ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value):
        raise StudioError("bad_request", "Invalid text request field.")
    return value.strip()


def filename(value):
    clean = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', "_", value).strip(" .")
    stem, ext = os.path.splitext(clean)
    while len(stem.encode()) > 210:
        stem = stem[:-1]
    return (stem.strip(" .") or "Audiobook") + ext


def upload(store, request, body):
    name = text(request.get("name"), 255)
    ext = Path(name).suffix.lower()
    if not name or Path(name).name != name or "\\" in name or ext not in ACCEPTED:
        raise StudioError("unsupported_source", "Request an EPUB, PDF or TXT filename.")
    size = request.get("size")
    if type(size) is not int or not 1 <= size <= LIMIT or body is None:
        raise StudioError("bad_request", "Invalid upload byte count.")
    language = request.get("language")
    from studio98.narrators import resolve_narrator
    try:
        narrator_meta = resolve_narrator(language, request.get("narrator"))
    except ValueError as error:
        raise StudioError("bad_request", str(error)) from error
    from studio98.provisioning import admission_lock, assess_host_readiness, inspect_local_environment
    store_home = store.root.parent if isinstance(getattr(store, "root", None), Path) else None
    requested_quant = request.get("quantization")

    def _admit_target():
        if store_home is None:
            raise StudioError("host_not_ready", "Processing host home is unavailable.")
        insp = inspect_local_environment(home=store_home)
        verdict = insp.get("readiness") or assess_host_readiness(insp)
        if not verdict.get("ready"):
            state = verdict.get("state")
            code = "qualification_required" if state == "qualification_required" else "host_not_ready"
            raise StudioError(code, f"Processing host is not ready for conversion ({state}).")
        active_quant = str(verdict.get("selectedQuantization") or "6bit")
        if requested_quant is not None and str(requested_quant) != active_quant:
            raise StudioError(
                "host_not_ready",
                f"Requested quantization '{requested_quant}' does not match host profile '{active_quant}'.",
            )
        return bool(verdict.get("lowMemoryProfile")), active_quant

    low_mem, quant = _admit_target()
    selected = profile(language, voice=narrator_meta["voice"], low_memory=low_mem, quantization=quant)
    start = request.get("start", True)
    if type(start) is not bool:
        raise StudioError("bad_request", "Invalid start option.")
    title, author = [text(request.get(key) or "") for key in ("title", "author")]
    hasher, left = hashlib.sha256(), size
    with tempfile.NamedTemporaryFile(dir=store.root, prefix=".upload-", delete=False) as handle:
        pending = Path(handle.name)
        try:
            while left:
                chunk = body.read(min(left, 1024**2))
                if not chunk or len(chunk) > left:
                    raise StudioError("bad_request", "Upload ended before its declared length.")
                handle.write(chunk)
                hasher.update(chunk)
                left -= len(chunk)
            handle.flush()
            os.fsync(handle.fileno())
            with pending.open("rb") as stream:
                magic = stream.read(8)
            if (ext == ".epub" and not magic.startswith(b"PK\x03\x04")) or (ext == ".pdf" and not magic.startswith(b"%PDF-")):
                raise StudioError("unsupported_source", "The uploaded file does not match the declared format.")
            def _admit_before_commit():
                low_mem_after, quant_after = _admit_target()
                if (low_mem_after, quant_after) != (low_mem, quant):
                    raise StudioError("host_not_ready", "Host readiness or profile changed during upload.")

            source_hash = hasher.hexdigest()
            ident = digest([source_hash, selected["fingerprint"], ext, ANALYSIS_REVISION, title, author])
            directory = store.directory(ident)
            with admission_lock(store_home):
                _admit_before_commit()
                directory.mkdir(mode=0o700, exist_ok=True)
                target = directory / ("source" + ext)
                try:
                    os.link(pending, target)
                except FileExistsError:
                    if sha(target) != source_hash:
                        raise StudioError("source_conflict", "Stored upload checksum differs.")
                existing = store.insert(ident, {"sourceName": name, "extension": ext, "sourceSha256": source_hash,
                    "language": selected["language"], "profile": selected, "narrator": narrator_meta["id"],
                    "titleOverride": title, "authorOverride": author,
                    "title": title or Path(name).stem, "author": author, "previewOnly": False},
                    status="queued" if start else "uploaded",
                    admit=_admit_before_commit)
            existing_narrator = existing.get("narrator")
            if existing_narrator and existing_narrator != narrator_meta["id"]:
                raise StudioError(
                    "conflict",
                    f"An existing job for this source already uses narrator '{existing_narrator}' "
                    f"(requested '{narrator_meta['id']}').",
                )
            if start and existing["status"] in {"uploaded", "preview_ready"}:
                existing = start_job(store, ident)
            return existing
        finally:
            pending.unlink(missing_ok=True)


def complete_pending_reset(store, ident):
    """Archive old verification by hash, retire active derived receipts, and clear pendingReset."""
    directory = store.directory(ident)
    evidence = directory / "verification.json"
    if evidence.is_file():
        from studio98.pipeline import archive_verification_snapshot
        try:
            archive_verification_snapshot(directory, evidence)
        except (OSError, StudioError):
            pass
    for stale in ("assembly.json", "preview.json", "verification.json"):
        (directory / stale).unlink(missing_ok=True)
    return store.clear_pending_reset(ident)


def selected_job(store, ident, analysis_sha, selection, narrator=None):
    if not isinstance(analysis_sha, str) or not re.fullmatch(r"[a-f0-9]{64}", analysis_sha):
        raise StudioError("bad_request", "Chapter selection requires the current analysis checksum.")
    parent = store.get(ident)
    original = store.directory(ident)
    analysis_path = original / "chapter-analysis.json"
    if not analysis_path.is_file():
        raise StudioError("analysis_conflict", "Analyze the source before choosing chapters.")
    payload = analysis_path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != analysis_sha:
        raise StudioError("analysis_conflict", "The book analysis has changed.")
    analysis = json.loads(payload)
    if analysis.get("manual_review_required") or analysis.get("completeness_verified") is not True:
        raise StudioError("analysis_conflict", "Source structure requires review before conversion.")
    chapters = analysis["chapters"]
    if not isinstance(selection, dict) or set(selection) - {"exclude", "titles", "profile", "structure"}:
        raise StudioError("bad_request", "Invalid chapter selection.")
    profile = selection.get("profile")
    if profile is not None and profile not in {"recommended", "main_work_only", "complete"}:
        raise StudioError("bad_request", "Invalid chapter selection profile.")
    structure = selection.get("structure")
    if structure is not None:
        if not isinstance(structure, list) or not structure:
            raise StudioError("bad_request", "Custom chapter structure must include at least one chapter.")
        extracted = json.loads((original / "extracted.json").read_text(encoding="utf-8"))
        sections = extracted["sections"]
        seen_ranges = {}
        last_position = (0, 0)
        clean_structure = []
        for item in structure:
            if not isinstance(item, dict) or not isinstance(item.get("sources"), list) or not item["sources"]:
                raise StudioError("bad_request", "Each editorial chapter must reference at least one source span.")
            item_title = text(item.get("title", ""), 180)
            if not item_title:
                raise StudioError("bad_request", "Each editorial chapter must have a non-empty title.")
            clean_sources = []
            for src in item["sources"]:
                sec_idx = src.get("section") if isinstance(src, dict) else None
                if type(sec_idx) is not int or not 1 <= sec_idx <= len(sections):
                    raise StudioError("bad_request", "Custom chapter references an unknown section.")
                raw_sec = sections[sec_idx - 1][2]
                start = src.get("start", 0)
                end = src.get("end")
                if end is None:
                    end = len(raw_sec)
                if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(raw_sec):
                    raise StudioError("bad_request", "Invalid split offsets in custom chapter structure.")
                if not raw_sec[start:end].strip():
                    raise StudioError("bad_request", "Split span contains no readable text.")
                if (sec_idx, start) < last_position:
                    raise StudioError("bad_request", "Custom chapter structure overlaps or reorders source text.")
                prev_end = seen_ranges.get(sec_idx, 0)
                if start < prev_end:
                    raise StudioError("bad_request", "Custom chapter structure overlaps or reorders source text.")
                seen_ranges[sec_idx] = end
                last_position = (sec_idx, end)
                clean_sources.append({"section": sec_idx, "start": start, "end": end})
            clean_structure.append({"title": item_title, "sources": clean_sources})
        edited = {"exclude": sorted(set(selection.get("exclude", []))), "titles": {}, "structure": clean_structure, **({"profile": profile} if profile else {})}
    else:
        excluded, titles = selection.get("exclude", []), selection.get("titles", {})
        if (not isinstance(excluded, list) or not isinstance(titles, dict)
                or any(type(index) is not int or not 1 <= index <= len(chapters) for index in excluded)
                or len(set(excluded)) >= len(chapters)):
            raise StudioError("bad_request", "Include at least one valid chapter.")
        allowed = {str(index) for index in range(1, len(chapters) + 1)}
        if set(titles) - allowed:
            raise StudioError("bad_request", "A chapter title refers to an unknown section.")
        exclude = sorted(set(excluded))
        titles = {key: title for key, value in titles.items() if int(key) not in exclude and (title := text(value, 180))}
        edited = {"exclude": exclude, "titles": titles}
    intended_narrator = narrator if narrator is not None else parent.get("narrator")
    if not edited.get("exclude") and not edited.get("titles") and not edited.get("structure"):
        return start_job(store, ident, analysis_sha=analysis_sha)
    selected = digest([ident, analysis_sha, edited])
    destination = store.directory(selected)
    destination.mkdir(mode=0o700, exist_ok=True)
    for name in ("source" + parent["extension"], "chapter-analysis.json", "extracted.json", "extracted.cover"):
        source = original / name
        if name == "extracted.cover" and not source.is_file():
            continue
        try:
            os.link(source, destination / name)
        except FileExistsError:
            pass
    fields = ("sourceName", "extension", "sourceSha256", "language", "profile",
              "titleOverride", "authorOverride", "title", "author")
    payload = {**{key: parent[key] for key in fields},
               "analysisSha256": analysis_sha, "sourceUploadId": ident, "chapterSelection": edited, "previewOnly": False}
    if intended_narrator:
        payload["narrator"] = intended_narrator
    child = store.insert(selected, payload, status="queued")
    if intended_narrator and child.get("narrator") != intended_narrator:
        from studio98.narrators import resolve_narrator
        try:
            resolved = resolve_narrator(child["language"], intended_narrator)
        except ValueError as error:
            raise StudioError("bad_request", str(error)) from error
        if resolved["voice"] != child["profile"]["settings"]["voice"]:
            raise StudioError("conflict", "Changing the underlying Voxtral voice requires a new job.")
        with lock_book(destination):
            child = store.change_narrator(selected, resolved["id"], start=True)
            if child.get("pendingReset"):
                child = complete_pending_reset(store, selected)
    return child


def start_job(store, ident, preview=False, analysis_sha=None):
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = store.query(db, ident)
        analysis = store.directory(ident) / "chapter-analysis.json"
        if analysis_sha is not None:
            if not isinstance(analysis_sha, str) or not re.fullmatch(r"[a-f0-9]{64}", analysis_sha):
                raise StudioError("bad_request", "Select a valid chapter analysis checksum.")
            if not analysis.is_file() or sha(analysis) != analysis_sha:
                raise StudioError("analysis_conflict", "Book analysis changed. Analyze the book again.")
            if json.loads(analysis.read_text(encoding="utf-8")).get("manual_review_required"):
                raise StudioError("analysis_conflict", "Source structure requires review before conversion.")
        if row["status"] == "uploaded" or (row["status"] == "preview_ready" and not preview):
            data = json.loads(row["data"])
            data.update(previewOnly=preview)
            if analysis_sha is not None:
                data["analysisSha256"] = analysis_sha
            db.execute("UPDATE jobs SET status='queued', updated=?, data=? WHERE id=?",
                       (time.time(), json.dumps(data), ident))
            store.event(db, ident, {"type": "log", "line": "Queued representative narration." if preview else "Queued conversion."})
        elif preview and row["status"] == "completed_verified" and not json.loads(row["data"]).get("preview"):
            raise StudioError("conflict", "A preview was not requested before synthesis.")
        return store.unpack(store.query(db, ident))


def open_book_artifact(store, ident, kind, *, expected_evidence_sha=None):
    job = store.get(ident)
    directory = store.directory(ident)
    if kind == "cover":
        extracted = directory / "extracted.json"
        expected = json.loads(extracted.read_text(encoding="utf-8")).get("coverSha256") if extracted.is_file() else None
        path = directory / "extracted.cover"
        if not expected or not path.is_file() or sha(path) != expected:
            raise StudioError("not_found", "Verified cover artwork is unavailable.")
        with path.open("rb") as file:
            signature = file.read(12)
        extension = next((ext for magic, ext in (
            (b"\xff\xd8\xff", "jpg"), (b"\x89PNG", "png"), (b"GIF8", "gif"), (b"RIFF", "webp"),
        ) if signature.startswith(magic)), None)
        if extension is None:
            raise StudioError("not_found", "Verified cover artwork is unavailable.")
        receipt = {"filename": f"cover.{extension}", "size": path.stat().st_size, "sha256": expected}
    elif kind == "preview":
        receipt = job.get("preview")
        path = directory / "preview.wav"
        if not receipt or not path.is_file() or sha(path) != receipt["sha256"]:
            raise StudioError("not_found", "Verified preview audio is unavailable.")
    elif review := re.fullmatch(r"review-([1-9][0-9]{0,8})", kind):
        chunk = int(review[1])
        evidence = directory / "verification.json"
        verification = job.get("verification", {})
        if (job["status"] != "needs_review" or chunk not in verification.get("unresolved", [])
                or not evidence.is_file() or sha(evidence) != verification.get("reviewEvidenceSha256")):
            raise StudioError("not_found", "The requested audio is not part of the current review.")
        if expected_evidence_sha is not None and expected_evidence_sha != verification.get("reviewEvidenceSha256"):
            raise StudioError("artifact_conflict", "The requested review evidence is stale.")
        from studio98.pipeline import validate_review_evidence
        with lock_book(directory):
            validate_review_evidence(directory, job, expected_sha=expected_evidence_sha)
            manifest = checked_manifest(directory)
            row = manifest["chunks"][chunk - 1]
            path, saved = checkpoint(directory, row, manifest["id"])
            if not saved:
                raise StudioError("artifact_conflict", "The flagged audio is missing or changed.")
            postprocess_id = verification.get("postprocess", "none") or "none"
            pp_unresolved = verification.get("postprocessUnresolved") or []
            is_processed_review = (
                postprocess_id != "none"
                and (
                    chunk in pp_unresolved
                    or verification.get("postprocessScreen") == "needs_review"
                    or verification.get("reviewPhase") == "processed"
                )
            )
            if is_processed_review:
                from studio98.pipeline import processed_checkpoint
                pp_path, pp_saved = processed_checkpoint(directory, row, manifest["id"], postprocess_id, saved["sha256"])
                if not pp_saved or not pp_path.is_file():
                    raise StudioError("artifact_conflict", "The flagged processed audio is missing or changed.")
                path, saved = pp_path, pp_saved
            receipt = {"filename": f"Flagged passage {chunk}.wav", "size": path.stat().st_size, "sha256": saved["sha256"]}
    else:
        if kind != "book" or job["status"] not in {"remote_ready", "completed_verified"}:
            raise StudioError("conflict", "Only validated books can be downloaded.")
        from studio98.narrators import resolve_narrator

        receipt = job.get("artifact")
        path = directory / "audiobook.m4b"
        manifest = checked_manifest(directory)
        narrator_meta = resolve_narrator(manifest["config"]["language"], job.get("narrator"))
        postprocess_id = narrator_meta["postprocess"]
        check = final_verified(directory, manifest, postprocess_id)
        evidence = directory / "verification.json"
        if not evidence.is_file():
            raise StudioError("artifact_conflict", "The saved M4B does not match its verification receipts.")
        verified = json.loads(evidence.read_text(encoding="utf-8"))
        if (not check or not receipt or check["sha256"] != receipt["sha256"]
                or check.get("contentSha256") != sha(evidence)
                or verified.get("postprocess", "none") != postprocess_id
                or not can_publish(verified, accepted_review(job, evidence))):
            raise StudioError("artifact_conflict", "The saved M4B does not match its verification receipts.")
    return {**receipt, "filename": filename(receipt["filename"])}, path


def ensure_worker(store):
    directory = store.root / "worker"
    directory.mkdir(mode=0o700, exist_ok=True)
    with (directory / ".book.lock").open("a") as active:
        try:
            fcntl.flock(active, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        marker = directory / "spawn"
        if marker.is_file() and time.time() - marker.stat().st_mtime < 2:
            return
        with (store.root / "worker.log").open("ab", buffering=0) as log:
            subprocess.Popen([sys.executable, "-B", "-m", "studio98.cli", "work", "--state", str(store.root)],
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True, close_fds=True)
            marker.touch()


def acknowledge(store, ident, request):
    from studio98.pipeline import stamp
    return store.acknowledge(ident, request.get("sha256"), stamp())


def cleanup(store, ident):
    job = store.get(ident)
    if job["status"] != "completed_verified":
        raise StudioError("conflict", "Cleanup requires successful verified delivery.")
    directory = store.directory(ident)
    with lock_book(directory):
        artifact, _ = open_book_artifact(store, ident, "book")
        if job.get("deliveredSha256") != artifact["sha256"]:
            raise StudioError("checksum_conflict", "Delivery verification is missing.")
        keep = {"source", "audiobook"}
        for path in directory.rglob("*.wav"):
            if path.stem not in keep and path.name != "preview.wav":
                path.unlink()
    return store.update(ident, intermediatesCleaned=True)


def analysis_response(analysis, metadata, request):
    field = request.get("field")
    if field is None and len(json.dumps(analysis, ensure_ascii=False).encode("utf-8")) < LINE - 4096:
        return {"metadata": metadata, "analysis": analysis}
    lists = {name: rows for name, rows in analysis.items() if isinstance(rows, list)}
    summary = {name: value for name, value in analysis.items() if name not in lists}
    counts = {name: len(rows) for name, rows in lists.items()}
    if field is None:
        return {"metadata": metadata, "analysis": summary, "fieldCounts": counts}
    offset = request.get("offset", 0)
    if not isinstance(field, str) or field not in lists or type(offset) is not int or offset < 0:
        raise StudioError("bad_request", "Select a valid chapter-analysis field and offset.")
    page = []
    remaining = LINE - 8192
    for row in lists[field][offset:offset + 250]:
        if field == "chapters":
            row = {name: value for name, value in row.items() if name != "source_spans"}
        remaining -= len(json.dumps(row, ensure_ascii=False).encode("utf-8")) + 2
        if remaining < 0:
            break
        page.append(row)
    next_offset = offset + len(page)
    return {"metadata": metadata, "analysis": {**summary, field: page}, "fieldCounts": counts,
            "nextOffset": next_offset if page and next_offset < counts[field] else None}


def dispatch(store, request, body=None, activate=ensure_worker):
    op = request.get("op")
    ident = request.get("jobId")
    if op == "health":
        trial_tx_id = os.environ.get("STUDIO98_TRIAL_TX_ID", "").strip() or None
        store_home = store.root.parent if isinstance(getattr(store, "root", None), Path) else None
        readiness = None
        is_private_trial = False
        if store_home is not None:
            from studio98.provisioning import assess_host_readiness, inspect_local_environment, read_active_activation
            active_act = read_active_activation(store_home)
            if trial_tx_id and active_act and active_act.get("operationId") == trial_tx_id:
                is_private_trial = True
            insp = inspect_local_environment(home=store_home, trial_tx_id=trial_tx_id if is_private_trial else None)
            readiness = insp.get("readiness") or assess_host_readiness(insp)
        has_work = store.has_status(RUNNING | {"queued"}) or store.has_incomplete_ready()
        has_running = store.has_status(RUNNING)
        if has_work and not is_private_trial and (store_home is None or read_active_activation(store_home) is None):
            activate(store)
        is_ready = bool(readiness["ready"]) if readiness is not None else True
        from studio98.version import release_descriptor
        desc = release_descriptor()
        return {"version": desc["version"], "protocolVersion": desc["protocolVersion"], "buildId": desc["buildId"],
                "gpuStatus": "Studio worker processing" if has_running else "Studio worker idle",
                "connected": True, "ready": is_ready,
                **({"readiness": readiness} if readiness is not None else {}),
                "engine": desc["engine"], "capabilities": {"narrators": True, "narratorPreview": True,
                                                           "jobNarratorPreview": True, "contentReview": True,
                                                           "protocolVersion": desc["protocolVersion"]}}
    if op == "inspect-host":
        from studio98.provisioning import inspect_local_environment
        return {"version": BACKEND_VERSION, "protocolVersion": PROTOCOL_VERSION,
                "inspection": inspect_local_environment()}
    if op == "profiles":
        return {"profiles": profiles(), "languages": ["it", "en"]}
    if op == "narrators":
        from studio98.narrators import list_narrators
        return {"narrators": list_narrators(request.get("language"))}
    if op == "install-voice-dsp":
        from studio98.narrators import install_voice_dsp
        if request.get("acceptLicenses") is not True:
            raise StudioError(
                "bad_request",
                "Explicit user consent and license acceptance are required to install optional Voice DSP enhancements.",
            )
        try:
            if isinstance(getattr(store, "root", None), Path):
                with lock_book(store.root / "worker"):
                    if store.has_status(RUNNING):
                        raise StudioError(
                            "conflict",
                            "Wait for active synthesis or verification to finish before installing optional Voice DSP enhancements.",
                        )
                    return install_voice_dsp(accept_licenses=True)
            if store.has_status(RUNNING):
                raise StudioError(
                    "conflict",
                    "Wait for active synthesis or verification to finish before installing optional Voice DSP enhancements.",
                )
            return install_voice_dsp(accept_licenses=True)
        except ValueError as error:
            if isinstance(error.__cause__, BlockingIOError):
                raise StudioError(
                    "conflict",
                    "Wait for active synthesis or verification to finish before installing optional Voice DSP enhancements.",
                ) from error
            raise StudioError("voice_dsp_install_failed", str(error)) from error
        except (FileNotFoundError, RuntimeError) as error:
            raise StudioError("voice_dsp_install_failed", str(error)) from error
    if op == "upload":
        result = upload(store, request, io.BytesIO(body) if isinstance(body, bytes) else body)
    elif op in {"list", "storage"}:
        return {"jobs": store.list()}
    elif op == "pending-deliveries":
        limit = request.get("limit", 200)
        offset = request.get("offset", 0)
        if type(limit) is not int or not 1 <= limit <= 200:
            raise StudioError("bad_request", "Invalid pending deliveries limit.")
        if type(offset) is not int or offset < 0:
            raise StudioError("bad_request", "Invalid pending deliveries offset.")
        batch = store.list_by_status(
            {"remote_ready", "completed_verified"},
            limit=limit + 1,
            offset=offset,
            prioritize_ready=True,
        )
        has_more = len(batch) > limit
        candidates = batch[:limit]
        page = []
        remaining = LINE - 16384
        for row in candidates:
            art = row.get("artifact")
            compact_art = (
                {
                    key: art[key]
                    for key in ("filename", "size", "sha256", "durationSeconds", "chapters")
                    if key in art
                }
                if isinstance(art, dict)
                else None
            )
            compact = {
                "jobId": row["jobId"],
                "status": row["status"],
                "updatedAt": row.get("updatedAt"),
                "createdAt": row.get("createdAt"),
                "intermediatesCleaned": bool(row.get("intermediatesCleaned")),
                **({"deliveredSha256": row["deliveredSha256"]} if row.get("deliveredSha256") else {}),
                **({"completedAt": row["completedAt"]} if row.get("completedAt") else {}),
                **({"artifact": compact_art} if compact_art is not None else {}),
            }
            encoded = len(json.dumps(compact, ensure_ascii=False).encode("utf-8")) + 2
            if encoded > remaining:
                if not page:
                    minimal = {"jobId": row["jobId"], "status": row["status"], "updatedAt": row.get("updatedAt")}
                    page.append(minimal)
                else:
                    has_more = True
                    break
            else:
                remaining -= encoded
                page.append(compact)
        next_offset = offset + len(page) if has_more and page else None
        return {"jobs": page, "nextOffset": next_offset}
    elif op == "get":
        result = store.get(ident)
    elif op == "events":
        after = request.get("after", 0)
        if type(after) is not int or after < 0:
            raise StudioError("bad_request", "Invalid event cursor.")
        return {"events": store.events(ident, after)}
    elif op == "cancel":
        return store.cancel(ident)
    elif op == "resume":
        result = store.resume(ident)
    elif op == "set-narrator":
        from studio98.narrators import resolve_narrator
        job = store.get(ident)
        if job["status"] in RUNNING:
            raise StudioError("conflict", "Wait for the active job step to finish before changing narrator.")
        if job["status"] in {"remote_ready", "completed_verified"}:
            raise StudioError("conflict", "Cannot replace narrator evidence on an already verified audiobook.")
        try:
            narrator_meta = resolve_narrator(job["language"], request.get("narrator"))
        except ValueError as error:
            raise StudioError("bad_request", str(error)) from error
        if narrator_meta["voice"] != job["profile"]["settings"]["voice"]:
            raise StudioError("conflict", "Changing the underlying Voxtral voice requires a new job.")
        directory = store.directory(ident)
        with lock_book(directory):
            result = store.change_narrator(ident, narrator_meta["id"], start=bool(request.get("start")))
            if result.get("pendingReset"):
                result = complete_pending_reset(store, ident)
    elif op == "accept-review":
        checksum = request.get("evidenceSha256")
        if request.get("accept") is not True or not isinstance(checksum, str) or not re.fullmatch(r"[a-f0-9]{64}", checksum):
            raise StudioError("bad_request", "Explicit review acceptance and the evidence checksum are required.")
        directory = store.directory(ident)
        with lock_book(directory):
            job = store.get(ident)
            previous = job.get("reviewAcceptance")
            ev_proof = None
            if not (previous and previous.get("evidenceSha256") == checksum and job["status"] != "needs_review"):
                from studio98.pipeline import validate_review_evidence
                ev_proof = validate_review_evidence(directory, job, expected_sha=checksum)
            result = store.accept_review(ident, checksum, verified_evidence=ev_proof)
    elif op in {"preview", "start"}:
        requested_narrator = request.get("narrator")
        resolved_narrator_id = None
        if requested_narrator is not None:
            from studio98.narrators import resolve_narrator
            existing_job = store.get(ident)
            try:
                resolved = resolve_narrator(existing_job["language"], requested_narrator)
            except ValueError as error:
                raise StudioError("bad_request", str(error)) from error
            resolved_narrator_id = resolved["id"]
            existing_narrator = existing_job.get("narrator")
            if existing_narrator and existing_narrator != resolved_narrator_id:
                raise StudioError(
                    "conflict",
                    f"Job already bound to narrator '{existing_narrator}' (requested '{resolved_narrator_id}').",
                )
        selection = request.get("chapterSelection")
        result = (selected_job(store, ident, request.get("analysisSha256"), selection, narrator=resolved_narrator_id)
                  if op == "start" and selection is not None
                  else start_job(store, ident, op == "preview", request.get("analysisSha256")))
    elif op == "analysis":
        directory = store.directory(ident)
        job = store.get(ident)
        path = directory / "chapter-analysis.json"
        if not path.is_file() and job["status"] == "uploaded":
            from studio98.pipeline import extract_cached
            try:
                with lock_book(directory):
                    source = directory / ("source" + job["extension"])
                    if sha(source) != job["sourceSha256"]:
                        raise StudioError("source_conflict", "Source checksum differs.")
                    parsed = extract_cached(directory, source, job["sourceSha256"])
                    job = store.update(ident, **book_metadata(parsed, job))
            except ValueError as error:
                if isinstance(error.__cause__, BlockingIOError):
                    raise StudioError("analysis_pending", "Book analysis is in progress.") from error
                raise
        if not path.is_file():
            if job["status"] in RUNNING | {"uploaded", "queued"}:
                raise StudioError("analysis_pending", "Book analysis is in progress.")
            raise StudioError("not_ready", "Chapter analysis is unavailable for this job.")
        extracted = json.loads((directory / "extracted.json").read_text(encoding="utf-8"))
        payload = path.read_bytes()
        metadata = {**book_metadata(extracted, job),
                    "language": job["language"], "sourceSha256": job["sourceSha256"],
                    "sourceLanguage": extracted["language"], "format": extracted["format"],
                    "embeddedCover": bool(extracted.get("coverSha256")),
                    "analysisSha256": hashlib.sha256(payload).hexdigest()}
        return analysis_response(json.loads(payload), metadata, request)
    elif op == "section-text":
        store.get(ident)
        extracted_path = store.directory(ident) / "extracted.json"
        if not extracted_path.is_file():
            raise StudioError("not_ready", "Extracted book text is not ready yet.")
        extracted = json.loads(extracted_path.read_text(encoding="utf-8"))
        sections = extracted["sections"]
        sec_idx = request.get("section")
        if isinstance(sec_idx, str) and sec_idx.isdigit():
            sec_idx = int(sec_idx)
        if type(sec_idx) is not int or not 1 <= sec_idx <= len(sections):
            raise StudioError("bad_request", "Select a valid section index.")
        sec_id, sec_title, raw = sections[sec_idx - 1]
        split_boundaries = []
        for m in re.finditer(r"\n\s*\n", raw):
            pos = m.end()
            if 0 < pos < len(raw) and raw[:pos].strip() and raw[pos:].strip():
                snippet = re.sub(r"\s+", " ", raw[pos:pos + 90]).strip()
                split_boundaries.append({"offset": pos, "kind": "paragraph", "preview": snippet})
        if not split_boundaries:
            from studio98.recovery import split_sentences
            for _, end, _ in split_sentences(raw)[:-1]:
                if 0 < end < len(raw) and raw[:end].strip() and raw[end:].strip():
                    snippet = re.sub(r"\s+", " ", raw[end:end + 90]).strip()
                    split_boundaries.append({"offset": end, "kind": "sentence", "preview": snippet})
        return {
            "section": sec_idx,
            "sectionId": sec_id,
            "title": sec_title,
            "text": raw,
            "characters": len(raw),
            "words": len(raw.split()),
            "splitBoundaries": split_boundaries[:80],
        }
    elif op == "lookup":
        store.get(ident)
        path = store.directory(ident) / "timestamps.json"
        if not path.is_file():
            raise StudioError("not_ready", "The audiobook timeline is not available.")
        point = request.get("time")
        if type(point) not in {int, float} or not 0 <= point < 10**8:
            raise StudioError("bad_request", "Invalid timestamp.")
        match = lookup(json.loads(path.read_text(encoding="utf-8")), float(point))
        analysis = json.loads((path.parent / "chapter-analysis.json").read_text(encoding="utf-8"))
        origins = []
        for span in analysis["chapters"][match.get("source_chapter", match["chapter"]) - 1]["source_spans"]:
            start = max(span["section_start"], match["start"])
            end = min(span["section_end"], match["end"])
            if start < end:
                origins.append({"source": span["source"], "page": span["page"],
                                "start": span["start"] + (start - span["section_start"]),
                                "end": span["start"] + (end - span["section_start"])})
        return {"match": {**match, "sourceSpans": origins}}
    elif op == "delivered":
        return acknowledge(store, ident, request)
    elif op == "cleanup":
        return cleanup(store, ident)
    else:
        raise StudioError("bad_request", "Unsupported Studio operation.")
    if result["status"] in RUNNING | {"queued"}:
        activate(store)
    return result


def work(store, watch=False):
    try:
        # Only the singleton owner can recover a previously interrupted claim.
        with lock_book(store.root / "worker"):
            store.recover()
            for reset_id in store.list_pending_resets():
                try:
                    with lock_book(store.directory(reset_id)):
                        complete_pending_reset(store, reset_id)
                except ValueError as error:
                    if not str(error).startswith("Book is in use:"):
                        raise
            while True:
                store_home = store.root.parent if isinstance(getattr(store, "root", None), Path) else None
                if store_home is not None:
                    from studio98.provisioning import read_active_activation
                    if read_active_activation(store_home) is not None:
                        if not watch:
                            return
                        time.sleep(2)
                        continue
                job = store.claim()
                if not job:
                    if not watch:
                        return
                    time.sleep(2)
                    continue
                ident = job["jobId"]
                try:
                    with lock_book(store.directory(ident)):
                        execute(store, job)
                except Cancelled:
                    store.update(ident, "cancelled", error={"code": "cancelled", "message": "Conversion cancelled."})
                except Exception as error:
                    code = error.code if isinstance(error, StudioError) else (
                        "resource_gate" if type(error).__name__ == "GateStop" else "pipeline_failed")
                    # Do not publish raw book text, internal paths or shell diagnostics through progress.
                    message = str(error) if isinstance(error, StudioError) else "Conversion stopped. Valid checkpoints are retained."
                    with (store.directory(ident) / "technical.log").open("a", encoding="utf-8") as log:
                        traceback.print_exc(file=log)
                    current = store.get(ident)
                    stage = current["status"]
                    progress = current.get("progress", {})
                    total = progress.get("verificationTotalChunks", current.get("totalChunks"))
                    completed = progress.get("verifiedChunks")
                    synthesis_complete = stage in {"verifying", "recovering", "assembling"}
                    details = {"code": code, "message": message, "stage": stage,
                               "category": type(error).__name__, "log": "technical.log",
                               "synthesisComplete": synthesis_complete, "audioRecoverable": synthesis_complete,
                               "verificationResumable": synthesis_complete,
                               **getattr(error, "diagnostics", {})}
                    if completed is not None and total is not None:
                        details.update(completedChunks=completed, remainingChunks=max(0, total - completed))
                    store.update(ident, "failed", event={"type": "log", "line": message}, error=details)
    except ValueError as error:
        if not str(error).startswith("Book is in use:"):
            raise


def send(stream, value):
    data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n"
    if len(data) > LINE:
        raise StudioError("response_too_large", "The reply exceeds one megabyte.")
    stream.write(data)
    stream.flush()


def _wire_bounded_job(job):
    """Trim giant optional fields only when the serialized job would exceed the 1 MiB RPC line cap."""
    if not isinstance(job, dict) or "jobId" not in job:
        return job
    if len(json.dumps(job, ensure_ascii=False).encode("utf-8")) <= LINE - 8192:
        return job
    keep = (
        "jobId", "status", "createdAt", "updatedAt", "completedAt", "remoteCompletedAt",
        "deliveredSha256", "intermediatesCleaned", "cancelRequested", "title", "author",
        "language", "narrator", "extension", "sourceName", "sourceSha256", "analysisSha256",
        "sourceUploadId", "previewOnly", "artifact", "chapters", "progress", "error",
        "reviewAcceptance", "preview",
    )
    compact = {k: job[k] for k in keep if k in job}
    if isinstance(job.get("profile"), dict):
        compact["profile"] = {
            k: job["profile"][k]
            for k in ("id", "name", "engine", "language", "quantization", "fingerprint", "version")
            if k in job["profile"]
        }
    if isinstance(job.get("verification"), dict):
        v = job["verification"]
        compact["verification"] = {
            k: v[k]
            for k in (
                "sourceComplete", "chapterStructureChecked", "waveformsChecked",
                "asrContentScreen", "postprocess", "postprocessScreen", "reviewPhase",
                "reviewEvidenceSha256", "audioBindingSha256", "unresolved",
                "postprocessUnresolved", "m4bValidated",
            )
            if k in v
        }
    if len(json.dumps(compact, ensure_ascii=False).encode("utf-8")) <= LINE - 8192:
        return compact
    return {
        k: compact[k]
        for k in ("jobId", "status", "updatedAt", "completedAt", "deliveredSha256", "intermediatesCleaned", "artifact", "title", "author", "language", "profile")
        if k in compact
    }


def wire_reply(result):
    return {"job": _wire_bounded_job(result)} if "jobId" in result and "status" in result else result


def rpc(store):
    binary = sys.stdout.buffer
    try:
        raw = sys.stdin.buffer.readline(LINE + 1)
        if len(raw) > LINE or not raw.endswith(b"\n"):
            raise StudioError("bad_request", "Invalid RPC header.")
        request = json.loads(raw.decode("utf-8"))
        if not isinstance(request, dict):
            raise StudioError("bad_request", "Expected an RPC object.")
        with redirect_stdout(sys.stderr):
            if request.get("op") == "download":
                kind = request.get("artifact", "book")
                if not isinstance(kind, str) or not re.fullmatch(r"book|preview|cover|review-[1-9][0-9]{0,8}", kind):
                    raise StudioError("bad_request", "Invalid artifact kind.")
                ev_sha = request.get("evidenceSha256")
                if ev_sha is not None and (not isinstance(ev_sha, str) or not re.fullmatch(r"[a-f0-9]{64}", ev_sha)):
                    raise StudioError("bad_request", "Invalid evidenceSha256.")
                response, path = open_book_artifact(store, request.get("jobId"), kind, expected_evidence_sha=ev_sha)
                with path.open("rb") as file:
                    send(binary, response)
                    shutil.copyfileobj(file, binary, 1024**2)
                    binary.flush()
                return
            response = dispatch(store, request, sys.stdin.buffer)
        send(binary, wire_reply(response))
    except BrokenPipeError:
        pass
    except (StudioError, OSError, ValueError, TypeError) as error:
        code = error.code if isinstance(error, StudioError) else "bad_request"
        message = str(error) if isinstance(error, StudioError) else "Studio could not process this request."
        send(binary, {"error": {"code": code, "message": message}})


def main():
    os.umask(0o077)
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("rpc", "work"):
        command = sub.add_parser(name)
        command.add_argument("--state", default=STATE, type=Path)
        if name == "work":
            command.add_argument("--watch", action="store_true")
    for name in ("synth", "recover-audio"):
        hidden = sub.add_parser(name)
        hidden.add_argument("--state", required=True, type=Path)
        hidden.add_argument("jobId")
        if name == "synth":
            hidden.add_argument("--preview", action="store_true")
    command = sub.add_parser("score")
    command.add_argument("directories", type=Path, nargs="+")
    command.add_argument("--peer", action="store_true")
    default_home = Path(os.environ.get("STUDIO98_HOME", HOME))
    web = sub.add_parser("serve")
    web.add_argument("--host", help="Optional trusted SSH alias for Remote Mode")
    web.add_argument("--port", type=int, default=0)
    web.add_argument("--remote-repo")
    web.add_argument("--ssh-config", type=Path)
    web.add_argument("--remote-state")
    web.add_argument("--state", default=default_home / "jobs", type=Path)
    web.add_argument("--desktop", default=Path.home() / "Desktop", type=Path)
    web.add_argument("--ui-root", default=ROOT / "ui", type=Path)
    web.add_argument("--retention-days", type=int, choices=range(1, 366), metavar="1–365")
    web.add_argument("--local-cache", type=Path, default=default_home / "delivery")
    p4 = sub.add_parser("provision-4bit", help="Diagnostic CLI fallback: persist 4-bit selection, download/verify 4-bit weights, and run guarded 4-bit qualification.")
    p4.add_argument("--home", type=Path, default=default_home)
    p4.add_argument("--skip-qualify", action="store_true")
    d8 = sub.add_parser("diagnose-8gb", help="Progressive 6-stage physical 8 GB MacBook Air 4-bit qualification diagnostic.")
    d8.add_argument("--home", type=Path, default=default_home)
    d8.add_argument("--sustained-minutes", type=float, default=10.0)
    d8.add_argument("--quick", action="store_true")
    d8.add_argument("--stage6-only", action="store_true", help="Run only Stage 6 (sentence-split recovery & M4B validation)")
    args = parser.parse_args()
    if args.action == "serve" and args.host and not args.remote_repo:
        parser.error("--remote-repo is required when using --host")
    if args.action in {"synth", "recover-audio"}:
        from studio98.pipeline import synthesise
        from studio98.recovery import generate_recovery
        def terminate(*_):
            raise SystemExit(143)
        signal.signal(signal.SIGTERM, terminate)
        store = Store(args.state)
        directory = store.directory(args.jobId)
        manifest = checked_manifest(directory)
        from studio98.pipeline import narration_identity
        actual = narration_identity(manifest["config"])
        if any(manifest["model"].get(key) != value for key, value in actual.items()):
            raise StudioError("profile_conflict", "Model or runtime changed after planning.")
        if args.action == "synth":
            from studio98.supervisor import WORKER_RECYCLE_EXIT_CODE, WorkerRecycleRequested
            try:
                synthesise(store, args.jobId, directory, manifest, args.preview)
            except WorkerRecycleRequested as req:
                print(f"STUDIO98_WORKER_RECYCLE: {req.reason}", flush=True)
                raise SystemExit(WORKER_RECYCLE_EXIT_CODE)
        else:
            generate_recovery(store, args.jobId, directory, manifest)
    elif args.action == "score":
        from studio98.recognize import run
        from studio98.supervisor import WORKER_RECYCLE_EXIT_CODE, WorkerRecycleRequested
        def terminate(*_):
            raise SystemExit(143)
        signal.signal(signal.SIGTERM, terminate)
        try:
            run(args.directories, peer=args.peer, production=True)
        except WorkerRecycleRequested as req:
            print(f"STUDIO98_WORKER_RECYCLE: {req.reason}", flush=True)
            raise SystemExit(WORKER_RECYCLE_EXIT_CODE)
    elif args.action == "provision-4bit":
        from studio98.hosts import set_local_quantization
        from studio98.qualify import run_qualification
        import subprocess as sp

        target_home = Path(args.home)
        set_local_quantization("4bit", target_home / "hosts.json")
        env = {k: v for k, v in os.environ.items() if k not in {"HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"}}
        env["STUDIO98_HOME"] = str(target_home)
        log_path = target_home / "setup.log"
        target_home.mkdir(mode=0o700, parents=True, exist_ok=True)
        cmd = [str(ROOT / "installer/setup"), "local", "--accept-licenses", "--low-memory-4bit"]
        with log_path.open("a", encoding="utf-8") as log_fh:
            log_fh.write(f"[CLI provision-4bit] Running: {' '.join(cmd)}\n")
            proc = sp.Popen(cmd, cwd=str(ROOT), env=env, stdout=sp.PIPE, stderr=sp.STDOUT, text=True)
            assert proc.stdout is not None
            for line in proc.stdout:
                sys.stdout.write(line)
                sys.stdout.flush()
                log_fh.write(line)
            rc = proc.wait()
            if rc != 0:
                raise SystemExit(rc)
        if args.skip_qualify:
            print(json.dumps({"quantizationTier": "4bit", "downloaded": True, "qualified": None}, indent=2))
            return
        res = run_qualification(target_home / "qualification.json", quantization="4bit", home=target_home)
        with log_path.open("a", encoding="utf-8") as log_fh:
            log_fh.write(f"[CLI provision-4bit] qualification passed={res.get('passed')} tier={res.get('quantizationTier')}\n")
        print(json.dumps(res, indent=2))
        raise SystemExit(0 if res.get("passed") else 20)
    elif args.action == "diagnose-8gb":
        from studio98.qualify_8gb import run_progressive_diagnostic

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
        raise SystemExit(0 if ok else 20)
    elif args.action == "serve":
        from studio98.broker import serve
        serve(args)
    elif args.action == "rpc":
        rpc(Store(args.state))
    else:
        work(Store(args.state), watch=args.watch)


if __name__ == "__main__":
    main()
