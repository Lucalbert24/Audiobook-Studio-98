"""Intelligent local and remote host inspection, SSH trust pinning, and resumable provisioning."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import tarfile
import tempfile
from threading import Lock, Thread
import time

from studio98.hosts import HOST_STATES, current_home, default_managed_backend_path, get_local_quantization
from studio98.qualify import generate_optional_samples, load_qualification, load_samples_receipt, run_qualification
from studio98.runtime import MODELS, MODELS_LOWMEM, ROOT
from studio98.text import atomic_json, sha
from studio98.version import RELEASE_VERSION
from studio98.voxtral import (
    REPO as VOXTRAL_6BIT_REPO,
    REPO_4BIT as VOXTRAL_4BIT_REPO,
    REVISION as VOXTRAL_6BIT_REV,
    REVISION_4BIT as VOXTRAL_4BIT_REV,
)

NATIVE_TOOLS = ("python", "ffmpeg", "ffprobe", "pdftotext", "pdftoppm", "pdftohtml", "pdfinfo", "tesseract")
PYTHON_PROFILES = ("tts", "whisper", "peer")
ESTIMATED_NATIVE_BYTES = 185 * 1024**2
ESTIMATED_PYTHON_PROFILE_BYTES = 140 * 1024**2
DISK_HEADROOM_BYTES = 2 * 1024**3

_HOST_INPUT_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,253}$")
_USER_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_.-]{0,63}$")


def _safe_sysctl(key: str) -> str:
    try:
        return subprocess.check_output(["/usr/sbin/sysctl", "-n", key], text=True, timeout=5).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _safe_macos_version() -> str:
    try:
        return subprocess.check_output(["/usr/bin/sw_vers", "-productVersion"], text=True, timeout=5).strip()
    except (OSError, subprocess.SubprocessError):
        return platform.mac_ver()[0] or "unknown"


def _models_manifest(root: Path = ROOT, manifest_override: str | Path | None = None) -> list[dict]:
    override = str(manifest_override or os.environ.get("STUDIO98_MODELS_MANIFEST", "")).strip()
    path = Path(override) if override else (root / "installer/models.json" if (root / "installer/models.json").is_file() else MODELS)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _verify_model_snapshot(home: Path, model: dict, *, deep_verify: bool = False) -> dict:
    repo = model["repo"]
    revision = model["revision"]
    name = model["name"]
    files = model.get("files", [])
    snap_dir = home / "models" / repo.replace("/", "--") / revision
    receipt_path = snap_dir / ".studio-verified.json"
    receipt_files = {}
    if receipt_path.is_file():
        try:
            rec = json.loads(receipt_path.read_text(encoding="utf-8"))
            if isinstance(rec, dict) and rec.get("revision") == revision and isinstance(rec.get("files"), dict):
                receipt_files = rec["files"]
        except (OSError, ValueError):
            receipt_files = {}

    hub = Path(os.environ.get("HF_HUB_CACHE", Path(os.environ.get("HF_HOME", Path.home() / ".cache/huggingface")) / "hub"))
    hf_snap = hub / ("models--" + repo.replace("/", "--")) / "snapshots" / revision
    seed_env = os.environ.get("STUDIO98_MODELS_CACHE_SEED", "").strip()
    seed_snap = (Path(seed_env) / repo.replace("/", "--") / revision) if seed_env else None

    total_bytes = sum(int(item["bytes"]) for item in files)
    installed_bytes = 0
    reusable_bytes = 0
    resumable_bytes = 0
    download_bytes = 0
    corrupt_files = 0
    missing_files = 0
    updated_receipt = {}
    all_ready = True

    for item in files:
        rel = item["path"]
        expected_bytes = int(item["bytes"])
        expected_sha = item["sha256"]
        target = snap_dir / rel
        partial = target.with_suffix(target.suffix + ".part")

        file_ok = False
        try:
            if target.is_file() and not target.is_symlink():
                st = target.stat()
                if st.st_size == expected_bytes:
                    cached_meta = receipt_files.get(rel)
                    if (
                        not deep_verify
                        and isinstance(cached_meta, dict)
                        and cached_meta.get("bytes") == expected_bytes
                        and cached_meta.get("mtime_ns") == st.st_mtime_ns
                        and cached_meta.get("sha256") == expected_sha
                    ):
                        file_ok = True
                    elif sha(target) == expected_sha:
                        file_ok = True
                    else:
                        corrupt_files += 1
                else:
                    corrupt_files += 1
                if file_ok:
                    updated_receipt[rel] = {
                        "bytes": expected_bytes,
                        "mtime_ns": st.st_mtime_ns,
                        "sha256": expected_sha,
                    }
        except OSError:
            file_ok = False

        if file_ok:
            installed_bytes += expected_bytes
            continue

        all_ready = False
        # Check HF cache or seed cache for reusable bytes
        hf_candidates = [hf_snap / rel]
        if seed_snap is not None:
            hf_candidates.insert(0, seed_snap / rel)
        reused = False
        for cand in hf_candidates:
            try:
                if cand.is_file() and cand.stat().st_size == expected_bytes:
                    if not deep_verify or sha(cand) == expected_sha:
                        reusable_bytes += expected_bytes
                        reused = True
                        break
            except OSError:
                continue
        if reused:
            continue

        part_size = 0
        try:
            if partial.is_file():
                raw_part = partial.stat().st_size
                if 0 < raw_part <= expected_bytes:
                    part_size = raw_part
        except OSError:
            part_size = 0

        if part_size > 0:
            resumable_bytes += part_size
            download_bytes += max(0, expected_bytes - part_size)
        else:
            missing_files += 1
            download_bytes += expected_bytes

    if all_ready and files and len(updated_receipt) == len(files) and not receipt_path.is_file():
        try:
            atomic_json(receipt_path, {
                "repo": repo,
                "revision": revision,
                "verifiedAt": time.time(),
                "files": updated_receipt,
            })
        except OSError:
            pass

    if all_ready:
        status = "ready"
    elif corrupt_files > 0:
        status = "corrupt"
    elif resumable_bytes > 0 or (0 < installed_bytes < total_bytes):
        status = "partial"
    elif reusable_bytes == total_bytes and total_bytes > 0:
        status = "cached"
    else:
        status = "missing"

    return {
        "name": name,
        "repo": repo,
        "revision": revision,
        "status": status,
        "ready": all_ready,
        "totalBytes": total_bytes,
        "installedBytes": installed_bytes,
        "reusableBytes": reusable_bytes,
        "resumableBytes": resumable_bytes,
        "downloadBytes": download_bytes,
        "corruptFiles": corrupt_files,
        "missingFiles": missing_files,
    }


UNCONFIRMED_SUBSTATES = frozenset({
    "rollback_unconfirmed",
    "stage_unconfirmed",
    "publication_unconfirmed",
    "activation_unconfirmed",
})


@contextmanager
def admission_lock(home: Path | None = None):
    """Short-lived exclusive flock serializing admission checks, Store.insert, and activation marker updates."""
    base = Path(home) if home is not None else current_home()
    act_dir = base / "activation"
    act_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = act_dir / "admission.lock"
    with lock_path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def read_active_activation(home: Path | None = None) -> dict | None:
    """Return active/unresolved target activation marker if present."""
    base = Path(home) if home is not None else current_home()
    marker = base / "activation" / "active.json"
    if not marker.is_file():
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("operationId"):
            return data
        return {"operationId": "corrupt", "phase": "rollback_unconfirmed"}
    except (OSError, ValueError):
        return {"operationId": "corrupt", "phase": "rollback_unconfirmed"}


def assess_host_readiness(inspection: dict) -> dict:
    """Single pure readiness decision over explicit inspection facts."""
    summary = inspection.get("summary") or {}
    qualification = inspection.get("qualification") or {}
    hardware = inspection.get("hardware") or {}
    activation = inspection.get("activation") or {}
    deps_ready = bool(summary.get("dependenciesReady"))
    models_ready = bool(summary.get("modelsReady"))
    lowmem_ready = bool(summary.get("lowMemory4BitReady"))
    selected_quant = str(summary.get("selectedQuantization") or "6bit")
    weights_ready = lowmem_ready if selected_quant == "4bit" else models_ready
    qual_required = bool(qualification.get("required"))
    qual_failed = qualification.get("qualified") is False
    qual_passed = qualification.get("qualified") is True

    disk_free_gb = hardware.get("diskFreeGb")
    low_disk = type(disk_free_gb) in {int, float} and float(disk_free_gb) < 8.0

    if activation.get("blocked"):
        state = "failed" if activation.get("phase") == "rollback_unconfirmed" else "validating"
        conversion_enabled = False
    elif hardware.get("appleSilicon") is False or low_disk:
        state = "failed"
        conversion_enabled = False
    elif not deps_ready:
        state = "installation_required"
        conversion_enabled = False
    elif not weights_ready:
        state = "downloading_models"
        conversion_enabled = False
    elif qual_failed or (qual_required and not qual_passed):
        state = "qualification_required"
        conversion_enabled = False
    elif summary.get("conversionEnabled") is False:
        state = "validating"
        conversion_enabled = False
    else:
        state = "ready"
        conversion_enabled = True

    low_mem_profile = bool(
        qualification.get("lowMemoryProfile")
        if qualification.get("lowMemoryProfile") is not None
        else (selected_quant == "4bit" or bool(hardware.get("ramGb") and hardware["ramGb"] < 12.0))
    )
    selected_repo = VOXTRAL_4BIT_REPO if selected_quant == "4bit" else VOXTRAL_6BIT_REPO
    selected_rev = VOXTRAL_4BIT_REV if selected_quant == "4bit" else VOXTRAL_6BIT_REV

    return {
        "ready": conversion_enabled,
        "state": state,
        "conversionEnabled": conversion_enabled,
        "selectedQuantization": selected_quant,
        "lowMemoryProfile": low_mem_profile,
        "modelRepo": selected_repo,
        "modelRevision": selected_rev,
        "dependenciesReady": deps_ready,
        "selectedWeightsReady": weights_ready,
        "missingComponents": list(summary.get("missingComponents") or []),
    }


def resolve_upload_tier(hw: dict, qual: dict | None, requested_quantization: str | None = None) -> tuple[bool, str]:
    """Canonical worker tier selection for new uploads (guards against stale RAM-mismatched passes)."""
    ram_gb = hw.get("ramGb")
    is_low_ram = bool(ram_gb and ram_gb < 12.0)
    qual_passed = bool(qual and qual.get("passed"))
    qual_ram = qual.get("ramGb") if isinstance(qual, dict) else None
    qual_matches_ram = qual_passed and (
        not (ram_gb and qual_ram)
        or (is_low_ram == (qual_ram < 12.0))
    )
    if is_low_ram:
        if not qual_passed:
            from studio98.store import StudioError
            raise StudioError(
                "hardware_unviable",
                "Complete Hardware Qualification on this low-memory Mac before starting conversion.",
            )
        low_mem = bool(qual.get("lowMemoryProfile"))
        quant = "4bit" if (requested_quantization == "4bit" or qual.get("quantizationTier") == "4bit") else "6bit"
        return low_mem, quant
    if requested_quantization == "4bit":
        return True, "4bit"
    if qual_matches_ram and qual.get("quantizationTier") == "4bit" and qual.get("lowMemoryProfile"):
        return True, "4bit"
    return False, "6bit"


def inspect_local_environment(
    home: Path | None = None,
    root: Path = ROOT,
    *,
    deep_verify: bool = False,
    models_manifest_override: str | Path | None = None,
    trial_tx_id: str | None = None,
) -> dict:
    """Inspect local hardware, native tools, Python profiles, model caches, and qualification."""
    target_home = Path(home) if home is not None else current_home()
    runtime_dir = target_home / "runtime"

    arch = platform.machine()
    apple_silicon = arch == "arm64" or _safe_sysctl("hw.optional.arm64") == "1"
    macos_ver = _safe_macos_version()
    chip = _safe_sysctl("machdep.cpu.brand_string") or ("Apple Silicon" if apple_silicon else arch)
    try:
        ram_bytes = int(_safe_sysctl("hw.memsize") or "0")
    except ValueError:
        ram_bytes = 0
    ram_gb = round(ram_bytes / (1024**3), 1) if ram_bytes else 0.0

    disk_probe = target_home
    while not disk_probe.exists() and disk_probe.parent != disk_probe:
        disk_probe = disk_probe.parent
    try:
        disk_free_bytes = shutil.disk_usage(disk_probe).free
    except OSError:
        disk_free_bytes = 0
    fake_kib = os.environ.get("STUDIO98_TEST_FAKE_FREE_KIB", "").strip()
    if fake_kib.isdigit():
        disk_free_bytes = int(fake_kib) * 1024
    disk_free_gb = round(disk_free_bytes / (1024**3), 1)

    native_bin = runtime_dir / "native/bin"
    present_tools = [t for t in NATIVE_TOOLS if os.access(native_bin / t, os.X_OK)]
    missing_tools = [t for t in NATIVE_TOOLS if t not in present_tools]
    native_ready = len(missing_tools) == 0

    profiles_status = {}
    missing_profiles = []
    for pname in PYTHON_PROFILES:
        lock_file = root / "installer" / f"{pname}.lock"
        marker_file = runtime_dir / pname / ".studio-requirements"
        py_bin = runtime_dir / pname / "bin/python"
        py_exists = os.access(py_bin, os.X_OK)
        lock_matches = False
        if py_exists and marker_file.is_file() and lock_file.is_file():
            try:
                lock_matches = marker_file.read_text(encoding="utf-8").strip() == sha(lock_file)
            except OSError:
                lock_matches = False
        p_ok = py_exists and lock_matches
        profiles_status[pname] = {
            "ready": p_ok,
            "pythonPresent": py_exists,
            "lockMatched": lock_matches,
        }
        if not p_ok:
            missing_profiles.append(pname)
    profiles_ready = len(missing_profiles) == 0

    models_report = [
        _verify_model_snapshot(target_home, m, deep_verify=deep_verify)
        for m in _models_manifest(root, manifest_override=models_manifest_override)
    ]
    models_ready = bool(models_report) and all(m["ready"] for m in models_report)
    local_ready_marker = (runtime_dir / "local.ready").is_file()

    all_components_ready = native_ready and profiles_ready and models_ready and local_ready_marker
    has_any_component = (
        len(present_tools) > 0
        or any(p["pythonPresent"] for p in profiles_status.values())
        or any(m["installedBytes"] > 0 or m["resumableBytes"] > 0 or m["corruptFiles"] > 0 for m in models_report)
        or local_ready_marker
    )

    missing_components = []
    reusable_components = []
    download_bytes = 0

    if native_ready:
        reusable_components.append("Native audio & PDF tools (FFmpeg, Poppler, Tesseract)")
    else:
        missing_components.append("Native audio & PDF tools (FFmpeg, Poppler, Tesseract)")
        download_bytes += ESTIMATED_NATIVE_BYTES

    if profiles_ready:
        reusable_components.append("Pinned Python environments (tts, whisper, peer)")
    else:
        missing_components.append(f"Python inference profiles ({', '.join(missing_profiles)})")
        download_bytes += ESTIMATED_PYTHON_PROFILE_BYTES * len(missing_profiles)

    for m in models_report:
        if m["ready"]:
            reusable_components.append(f"{m['name']} (verified)")
        elif m["status"] == "cached":
            reusable_components.append(f"{m['name']} (reusable from local HuggingFace cache)")
            missing_components.append(f"{m['name']} (import & verify from local cache)")
        elif m["status"] == "partial":
            res_mb = m["resumableBytes"] / (1024**2)
            rem_mb = m["downloadBytes"] / (1024**2)
            missing_components.append(f"{m['name']} (resume download: {rem_mb:.0f} MiB remaining, {res_mb:.0f} MiB saved)")
            download_bytes += m["downloadBytes"]
        elif m["status"] == "corrupt":
            missing_components.append(f"{m['name']} (repair corrupted model file)")
            download_bytes += m["downloadBytes"]
        else:
            gib = m["downloadBytes"] / (1024**3)
            missing_components.append(f"{m['name']} ({gib:.2f} GiB)")
            download_bytes += m["downloadBytes"]

    if not all_components_ready and native_ready and profiles_ready and models_ready and not local_ready_marker:
        missing_components.append("Final runtime verification & voice smoke check")

    disk_required = 0 if all_components_ready else (download_bytes + sum(m["reusableBytes"] for m in models_report if not m["ready"]) + DISK_HEADROOM_BYTES)
    sufficient_disk = disk_free_bytes >= disk_required

    qual = load_qualification(target_home / "qualification.json")
    samples_rec = load_samples_receipt(target_home)
    sample_files_ok = all(
        (target_home / f"sample-{lang}.wav").is_file() and (target_home / f"sample-{lang}.wav").stat().st_size > 44
        for lang in ("it", "en")
    )
    lowmem_4bit_ready = False
    if MODELS_LOWMEM.is_file():
        try:
            lowmem_entries = json.loads(MODELS_LOWMEM.read_text(encoding="utf-8"))
            lowmem_4bit_ready = bool(lowmem_entries) and all(
                _verify_model_snapshot(target_home, m, deep_verify=False)["ready"]
                for m in lowmem_entries
            )
        except (OSError, ValueError, KeyError):
            lowmem_4bit_ready = False

    deps_ready = native_ready and profiles_ready
    deps_and_models_ready = deps_ready and models_ready
    selected_quant = get_local_quantization(target_home / "hosts.json")
    selected_repo = VOXTRAL_4BIT_REPO if selected_quant == "4bit" else VOXTRAL_6BIT_REPO
    selected_rev = VOXTRAL_4BIT_REV if selected_quant == "4bit" else VOXTRAL_6BIT_REV
    low_ram = bool(ram_gb and ram_gb < 12.0)
    qualification_required = False
    qualified = None
    low_memory_profile = False
    quantization_tier = selected_quant
    active_model_repo = selected_repo
    active_model_rev = selected_rev
    failed_stage = None
    failure_telemetry = None
    qualification_failed_reason = None
    qual_file = target_home / "qualification.json"
    qual_file_exists = qual_file.is_file()
    qual_corrupt = qual_file_exists and not isinstance(qual, dict)
    qual_tier = str(qual.get("quantizationTier") or "6bit") if isinstance(qual, dict) else None
    qual_ram = qual.get("ramGb") if isinstance(qual, dict) else None
    ram_matches = (
        type(qual_ram) in {int, float}
        and type(ram_gb) in {int, float}
        and round(float(qual_ram), 1) == round(float(ram_gb), 1)
    )
    qual_repo = qual.get("modelRepo") if isinstance(qual, dict) else None
    qual_rev = qual.get("modelRevision") if isinstance(qual, dict) else None
    repo_matches = isinstance(qual_repo, str) and qual_repo == selected_repo
    rev_matches = isinstance(qual_rev, str) and qual_rev == selected_rev
    expected_low_mem = (selected_quant == "4bit") or low_ram
    qual_low_mem = qual.get("lowMemoryProfile") if isinstance(qual, dict) else None
    low_mem_matches = qual_low_mem is None or bool(qual_low_mem) == expected_low_mem
    expected_cache = (
        32 * 1024**2 if selected_quant == "4bit"
        else (64 * 1024**2 if low_ram else 384 * 1024**2)
    )
    qual_cache = qual.get("cacheBytes", qual.get("cacheLimitBytes")) if isinstance(qual, dict) else None
    cache_matches = (
        qual_cache is None
        or (type(qual_cache) is int and qual_cache == expected_cache)
    )
    qual_matches_hw = bool(
        isinstance(qual, dict)
        and qual_tier == selected_quant
        and ram_matches
        and repo_matches
        and rev_matches
        and low_mem_matches
        and cache_matches
    )
    if qual_corrupt:
        qualified = False
        qualification_required = True
        qualification_failed_reason = "Saved qualification record is unreadable or corrupt; run Hardware Qualification again."
    elif qual_matches_hw:
        qualified = qual.get("passed") is True
        low_memory_profile = expected_low_mem
        quantization_tier = selected_quant
        active_model_repo = selected_repo
        active_model_rev = selected_rev
        if not qualified:
            failed_stage = qual.get("failedStage")
            failure_telemetry = qual.get("failureTelemetry")
            qualification_failed_reason = str(qual.get("reason") or "Hardware qualification did not pass.")
    elif isinstance(qual, dict) and qual.get("passed") is False and qual_tier == selected_quant:
        qualified = False
        low_memory_profile = expected_low_mem
        failed_stage = qual.get("failedStage")
        failure_telemetry = qual.get("failureTelemetry")
        qualification_failed_reason = str(qual.get("reason") or "Hardware qualification did not pass.")
    elif selected_quant == "4bit" and lowmem_4bit_ready and deps_and_models_ready:
        qualification_required = True
        low_memory_profile = True
        if isinstance(qual, dict) and not qual.get("passed"):
            failure_telemetry = qual.get("failureTelemetry")
            failed_stage = qual.get("failedStage")
    elif low_ram and deps_and_models_ready:
        qualification_required = True
        low_memory_profile = True
    elif deps_and_models_ready and (not local_ready_marker or isinstance(qual, dict)):
        # Fresh 16 GB+ install or mismatched/stale qualification record requires re-qualification.
        qualification_required = True

    if qualified is True:
        qual_stage_status = "passed"
    elif qualified is False:
        qual_stage_status = "failed"
    elif qualification_required:
        qual_stage_status = "required"
    elif deps_and_models_ready and local_ready_marker and not low_ram and selected_quant == "6bit":
        # Backward compatibility for upgraded 16 GB+ installs with healthy local.ready and no qualification.json.
        qual_stage_status = "legacy_verified"
    else:
        qual_stage_status = "pending"

    if sample_files_ok and not (samples_rec and samples_rec.get("available") is False and samples_rec.get("error")):
        samples_status = "available"
    elif samples_rec and samples_rec.get("error"):
        samples_status = "failed"
    else:
        samples_status = "missing"

    selected_weights_ready = lowmem_4bit_ready if selected_quant == "4bit" else models_ready
    conversion_enabled = bool(
        deps_and_models_ready
        and selected_weights_ready
        and (qualified is True or (not low_ram and selected_quant == "6bit" and local_ready_marker and qualified is not False))
    )
    all_components_ready = deps_and_models_ready and selected_weights_ready and (local_ready_marker or qualified is True)

    macos_major = 0
    try:
        macos_major = int(macos_ver.split(".", 1)[0])
    except ValueError:
        macos_major = 0
    os_supported = apple_silicon and (macos_major >= 26 or macos_major == 0)

    resumable = (
        any(m["resumableBytes"] > 0 or m["corruptFiles"] > 0 for m in models_report)
        or (has_any_component and not all_components_ready)
        or (deps_and_models_ready and not conversion_enabled)
    )

    result = {
        "version": RELEASE_VERSION,
        "hardware": {
            "appleSilicon": apple_silicon,
            "arch": arch,
            "chip": chip,
            "macOS": macos_ver,
            "osSupported": os_supported,
            "ramBytes": ram_bytes,
            "ramGb": ram_gb,
            "recommendedRamGb": 16,
            "minimumRamGb": 8,
            "memoryTier": (
                "unsupported"
                if (not apple_silicon or (ram_gb and ram_gb < 7.5))
                else ("experimental_low_memory" if (ram_gb and ram_gb < 15.0) else "recommended")
            ),
            "diskFreeBytes": disk_free_bytes,
            "diskFreeGb": disk_free_gb,
        },
        "components": {
            "nativeTools": {
                "ready": native_ready,
                "present": present_tools,
                "missing": missing_tools,
            },
            "pythonProfiles": {
                "ready": profiles_ready,
                "profiles": profiles_status,
                "missing": missing_profiles,
            },
            "models": models_report,
            "lowMemory4BitReady": lowmem_4bit_ready,
            "localReadyMarker": local_ready_marker,
        },
        "stages": {
            "dependencies": {
                "status": "installed" if deps_ready else "missing",
                "ready": deps_ready,
            },
            "models": {
                "status": "installed" if models_ready else ("partial" if any(m["installedBytes"] > 0 or m["resumableBytes"] > 0 for m in models_report) else "missing"),
                "ready": models_ready,
                "lowMemory4BitReady": lowmem_4bit_ready,
            },
            "qualification": {
                "status": qual_stage_status,
                "passed": qualified,
                "required": qualification_required,
                "lowMemoryProfile": low_memory_profile,
                "executionProfile": "low-memory" if (low_ram or selected_quant == "4bit") else "standard",
                "selectedQuantization": selected_quant,
                "quantizationTier": quantization_tier,
                "modelRepo": active_model_repo,
                "modelRevision": active_model_rev,
                "failedStage": failed_stage,
                "failureTelemetry": failure_telemetry,
                "reason": qualification_failed_reason,
            },
            "samples": {
                "status": samples_status,
                "optional": True,
                "available": sample_files_ok,
                "error": samples_rec.get("error") if samples_rec else None,
            },
            "conversionEnabled": conversion_enabled,
        },
        "qualification": {
            "required": qualification_required,
            "qualified": qualified,
            "lowMemoryProfile": low_memory_profile,
            "executionProfile": "low-memory" if (low_ram or selected_quant == "4bit") else "standard",
            "selectedQuantization": selected_quant,
            "quantizationTier": quantization_tier,
            "modelRepo": active_model_repo,
            "modelRevision": active_model_rev,
            "failedStage": failed_stage,
            "failureTelemetry": failure_telemetry,
            "failedReason": qualification_failed_reason,
            "record": qual,
        },
        "summary": {
            "allComponentsReady": all_components_ready,
            "dependenciesReady": deps_ready,
            "modelsReady": models_ready,
            "lowMemory4BitReady": lowmem_4bit_ready,
            "selectedQuantization": selected_quant,
            "selectedModelRepo": selected_repo,
            "selectedModelRevision": selected_rev,
            "conversionEnabled": conversion_enabled,
            "hasAnyComponent": has_any_component,
            "resumable": resumable,
            "missingComponents": missing_components,
            "reusableComponents": reusable_components,
            "downloadBytesRequired": download_bytes,
            "resumableBytesPresent": sum(m["resumableBytes"] for m in models_report),
            "diskBytesRequired": disk_required,
            "sufficientDisk": sufficient_disk,
        },
    }
    active_act = read_active_activation(target_home)
    act_blocked = bool(active_act is not None and (not trial_tx_id or active_act.get("operationId") != trial_tx_id))
    result["activation"] = {
        "active": active_act is not None,
        "blocked": act_blocked,
        "operationId": active_act.get("operationId") if active_act else None,
        "phase": active_act.get("phase") if active_act else None,
    }
    result["readiness"] = assess_host_readiness(result)
    return result


def ensure_pairing_key(home: Path | None = None) -> str:
    target_home = Path(home) if home is not None else current_home()
    ssh_dir = target_home / "ssh"
    ssh_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    key_path = ssh_dir / "studio98_ed25519"
    pub_path = ssh_dir / "studio98_ed25519.pub"
    if not key_path.is_file() or not pub_path.is_file():
        key_path.unlink(missing_ok=True)
        pub_path.unlink(missing_ok=True)
        subprocess.run(
            ["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "Audiobook Studio 98", "-f", str(key_path)],
            check=True,
            timeout=15,
        )
        os.chmod(key_path, 0o600)
    return pub_path.read_text(encoding="utf-8").strip()


def discover_ssh_hosts(home: Path | None = None) -> dict:
    aliases = []
    ssh_cfg = Path.home() / ".ssh/config"
    if ssh_cfg.is_file():
        try:
            for raw in ssh_cfg.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.lower().startswith("host "):
                    for tok in line.split()[1:]:
                        if "*" not in tok and "?" not in tok and "!" not in tok and _HOST_INPUT_RE.match(tok):
                            if tok not in aliases:
                                aliases.append(tok)
        except OSError:
            pass
    pub_key = ""
    try:
        pub_key = ensure_pairing_key(home)
    except (OSError, subprocess.SubprocessError):
        pass
    return {"aliases": aliases, "pairingPublicKey": pub_key}


def resolve_ssh_endpoint(
    ssh_host: str,
    ssh_user: str = "",
    ssh_port: str | int = "",
    *,
    ssh_config_path: str | None = None,
) -> dict:
    raw_host = str(ssh_host or "").strip()
    user = str(ssh_user or "").strip()
    port_str = str(ssh_port or "").strip()
    if "@" in raw_host and not user:
        u_part, h_part = raw_host.split("@", 1)
        user = u_part.strip()
        raw_host = h_part.strip()
    if raw_host.startswith("[") and raw_host.endswith("]"):
        raw_host = raw_host[1:-1]
    if not raw_host or not _HOST_INPUT_RE.fullmatch(raw_host):
        raise ValueError("Enter a valid SSH alias, hostname, or IP address.")
    if user and not _USER_RE.fullmatch(user):
        raise ValueError("Enter a valid macOS account short name.")
    if port_str:
        try:
            p_num = int(port_str)
            if not (1 <= p_num <= 65535):
                raise ValueError
        except ValueError as exc:
            raise ValueError("Enter an SSH port between 1 and 65535.") from exc

    cmd = ["/usr/bin/ssh"]
    if ssh_config_path:
        cmd += ["-F", str(ssh_config_path)]
    cmd += ["-G", "--", raw_host]
    fields: dict[str, list[str]] = {}
    try:
        out = subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL, timeout=8)
        for line in out.splitlines():
            parts = line.split(" ", 1)
            if len(parts) == 2:
                fields.setdefault(parts[0].lower(), []).append(parts[1].strip())
    except (OSError, subprocess.SubprocessError):
        pass

    resolved_host = (fields.get("hostname") or [raw_host])[0]
    resolved_user = user or (fields.get("user") or [""])[0]
    resolved_port = int(port_str or (fields.get("port") or ["22"])[0])
    identity_files = []
    for candidate in fields.get("identityfile", []):
        expanded = Path(candidate).expanduser()
        if expanded.is_file():
            identity_files.append(str(expanded))

    return {
        "alias": raw_host,
        "hostname": resolved_host,
        "user": resolved_user,
        "port": resolved_port,
        "identityFiles": identity_files,
    }


def scan_ssh_host_key(hostname: str, port: int = 22) -> dict:
    try:
        proc = subprocess.run(
            ["/usr/bin/ssh-keyscan", "-T", "5", "-t", "ed25519", "-p", str(port), "--", hostname],
            capture_output=True,
            text=True,
            timeout=9,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(
            f"Could not reach {hostname}:{port}. Verify the Mac is online and Remote Login (SSH) is enabled in System Settings → General → Sharing."
        ) from exc

    keys = set()
    for line in (proc.stdout or "").splitlines():
        if line.startswith("#") or not line.strip():
            continue
        parts = line.split()
        if len(parts) >= 3 and parts[1] == "ssh-ed25519":
            try:
                raw = base64.b64decode(parts[2], validate=True)
                if len(raw) == 51:
                    keys.add(parts[2])
            except ValueError:
                continue
    if not keys:
        raise RuntimeError(
            f"No SSH Ed25519 host key was offered by {hostname}:{port}. Enable Remote Login on the target Mac and retry."
        )
    if len(keys) > 1:
        raise RuntimeError(f"Multiple conflicting Ed25519 host keys returned for {hostname}:{port}.")
    key_b64 = next(iter(keys))
    digest_b64 = base64.b64encode(hashlib.sha256(base64.b64decode(key_b64)).digest()).decode("ascii").rstrip("=")
    return {
        "keyType": "ssh-ed25519",
        "hostKey": key_b64,
        "fingerprint": f"SHA256:{digest_b64}",
    }


def _trust_id(hostname: str, port: int, user: str, host_key: str) -> str:
    raw = f"{hostname}\n{port}\n{user}\n{host_key}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def _quote_ssh_option_path(path: Path) -> str:
    escaped = str(path).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{escaped}"'


def prepare_remote_endpoint(
    ssh_host: str,
    ssh_user: str = "",
    ssh_port: str | int = "",
    *,
    ssh_config_path: str | None = None,
    home: Path | None = None,
) -> dict:
    target_home = Path(home) if home is not None else current_home()
    resolved = resolve_ssh_endpoint(ssh_host, ssh_user, ssh_port, ssh_config_path=ssh_config_path)
    scanned = scan_ssh_host_key(resolved["hostname"], resolved["port"])
    tid = _trust_id(resolved["hostname"], resolved["port"], resolved["user"], scanned["hostKey"])
    ssh_dir = target_home / "ssh"
    pinned_conf = ssh_dir / f"{tid}.conf"
    pinned_hosts = ssh_dir / f"{tid}.hosts"
    already_trusted = (
        pinned_conf.is_file()
        and pinned_hosts.is_file()
        and scanned["hostKey"] in pinned_hosts.read_text(encoding="utf-8", errors="replace")
    )
    pairing_pub = ""
    try:
        pairing_pub = ensure_pairing_key(target_home)
    except (OSError, subprocess.SubprocessError):
        pass
    return {
        "endpoint": resolved,
        "hostKey": scanned["hostKey"],
        "fingerprint": scanned["fingerprint"],
        "trustId": tid,
        "alreadyTrusted": already_trusted,
        "sshConfigPath": str(pinned_conf) if already_trusted else None,
        "pairingPublicKey": pairing_pub,
    }


def pin_remote_trust(
    resolved: dict,
    host_key: str,
    *,
    home: Path | None = None,
) -> tuple[Path, str]:
    target_home = Path(home) if home is not None else current_home()
    ssh_dir = target_home / "ssh"
    ssh_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    ensure_pairing_key(target_home)
    pairing_identity = ssh_dir / "studio98_ed25519"
    tid = _trust_id(resolved["hostname"], int(resolved["port"]), resolved.get("user", ""), host_key)
    known_hosts = ssh_dir / f"{tid}.hosts"
    conf_path = ssh_dir / f"{tid}.conf"

    identities = []
    for candidate in [str(pairing_identity), *resolved.get("identityFiles", []),
                      str(Path.home() / ".ssh/id_ed25519"),
                      str(Path.home() / ".ssh/id_ecdsa"),
                      str(Path.home() / ".ssh/id_rsa")]:
        p = Path(candidate).expanduser()
        if p.is_file() and str(p) not in identities:
            identities.append(str(p))

    user_line = f"  User {resolved['user']}\n" if resolved.get("user") else ""
    id_lines = "\n".join(f"  IdentityFile {_quote_ssh_option_path(Path(p))}" for p in identities)
    conf_text = (
        "Host *\n"
        f"  HostName {resolved['hostname']}\n"
        f"  Port {int(resolved['port'])}\n"
        f"{user_line}"
        "  HostKeyAlias studio98-pinned\n"
        "  HostKeyAlgorithms ssh-ed25519\n"
        f"  UserKnownHostsFile {_quote_ssh_option_path(known_hosts)}\n"
        "  GlobalKnownHostsFile /dev/null\n"
        "  StrictHostKeyChecking yes\n"
        "  UpdateHostKeys no\n"
        "  CheckHostIP no\n"
        "  PasswordAuthentication no\n"
        "  KbdInteractiveAuthentication no\n"
        "  BatchMode yes\n"
        f"{id_lines}\n"
    )
    known_hosts.write_text(f"studio98-pinned ssh-ed25519 {host_key}\n", encoding="utf-8")
    conf_path.write_text(conf_text, encoding="utf-8")
    os.chmod(known_hosts, 0o600)
    os.chmod(conf_path, 0o600)
    digest_b64 = base64.b64encode(hashlib.sha256(base64.b64decode(host_key)).digest()).decode("ascii").rstrip("=")
    return conf_path, f"SHA256:{digest_b64}"


_REMOTE_INSPECT_SCRIPT = r"""
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
target_home="${1:-}"
expected_version="${2:-1.0.0-beta.3}"
if [[ -z "$target_home" ]]; then
  target_home="$HOME/Library/Application Support/Studio98 Public"
fi
arch="$(/usr/bin/uname -m)"
arm="$(/usr/sbin/sysctl -n hw.optional.arm64 2>/dev/null || echo 0)"
macos="$(/usr/bin/sw_vers -productVersion 2>/dev/null || echo unknown)"
ram="$(/usr/sbin/sysctl -n hw.memsize 2>/dev/null || echo 0)"
probe="$target_home"
while [[ ! -d "$probe" && "$probe" != "/" ]]; do probe="$(dirname "$probe")"; done
free_kib="$(df -Pk "$probe" | awk 'END { print $4+0 }')"

native_ready=false
if [[ -x "$target_home/runtime/native/bin/python" && -x "$target_home/runtime/native/bin/ffmpeg" && -x "$target_home/runtime/native/bin/tesseract" ]]; then
  native_ready=true
fi
profiles_ready=false
if [[ -x "$target_home/runtime/tts/bin/python" && -x "$target_home/runtime/whisper/bin/python" && -x "$target_home/runtime/peer/bin/python" ]]; then
  profiles_ready=true
fi
local_ready=false
[[ -f "$target_home/runtime/local.ready" ]] && local_ready=true

current_backend=""
other_backends=""
if [[ -d "$target_home/backends/$expected_version" && -x "$target_home/backends/$expected_version/installer/studio" ]]; then
  current_backend="$target_home/backends/$expected_version"
fi
for dir in "$target_home/backends"/* "$target_home/backend"/*; do
  [[ -d "$dir" ]] || continue
  bname="$(basename "$dir")"
  [[ "$bname" == .* ]] && continue
  if [[ "$dir" != "$current_backend" ]]; then
    other_backends="${other_backends:+$other_backends,}$bname"
  fi
done

models_count=0
partial_count=0
if [[ -d "$target_home/models" ]]; then
  models_count="$(find "$target_home/models" -mindepth 2 -maxdepth 2 -type d 2>/dev/null | wc -l | tr -d ' ')"
  partial_count="$(find "$target_home/models" -name '*.part' -type f 2>/dev/null | wc -l | tr -d ' ')"
fi
hf_cached=0
hf_dir="$HOME/.cache/huggingface/hub"
if [[ -d "$hf_dir" ]]; then
  for r in models--mlx-community--Voxtral-4B-TTS-2603-mlx-6bit models--mlx-community--whisper-large-v3-turbo models--mlx-community--Qwen3-ASR-0.6B-8bit; do
    [[ -d "$hf_dir/$r" ]] && hf_cached=$((hf_cached + 1))
  done
fi
jobs_present=false
[[ -f "$target_home/jobs/jobs.sqlite3" ]] && jobs_present=true

printf '{"remoteHome":"%s","arch":"%s","appleSilicon":%s,"macOS":"%s","ramBytes":%s,"freeBytes":%s,"nativeReady":%s,"profilesReady":%s,"localReady":%s,"currentBackendPath":"%s","otherBackends":"%s","installedModelDirs":%s,"partialDownloads":%s,"hfCachedModels":%s,"jobsDatabasePresent":%s}\n' \
  "$target_home" "$arch" "$([[ "$arm" == 1 ]] && echo true || echo false)" "$macos" "$ram" "$((free_kib * 1024))" \
  "$native_ready" "$profiles_ready" "$local_ready" "$current_backend" "$other_backends" "$models_count" "$partial_count" "$hf_cached" "$jobs_present"
"""


def inspect_remote_host_ssh(
    ssh_host: str,
    *,
    ssh_config_path: str | None = None,
    remote_home: str | None = None,
    timeout: int = 12,
) -> dict:
    cmd = ["/usr/bin/ssh"]
    if ssh_config_path:
        cmd += ["-F", str(ssh_config_path)]
    cmd += [
        "-T",
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=yes",
        "-o", "ClearAllForwardings=yes",
        "-o", "ConnectTimeout=8",
        "--",
        ssh_host,
        f"/bin/bash -s -- {shlex.quote(remote_home or '')} {shlex.quote(RELEASE_VERSION)}",
    ]
    proc = subprocess.run(
        cmd,
        input=_REMOTE_INSPECT_SCRIPT,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        stderr = (proc.stderr or "").strip()
        if "Permission denied" in stderr:
            raise PermissionError(
                "SSH public-key authentication was rejected by the remote Mac. Add Studio's pairing key to ~/.ssh/authorized_keys on the remote Mac and retry."
            )
        raise RuntimeError(f"SSH inspection failed ({proc.returncode}): {stderr[:240] or 'unable to connect'}")
    lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip().startswith("{")]
    if not lines:
        raise RuntimeError("Remote Mac did not return hardware and runtime inspection telemetry.")
    raw = json.loads(lines[-1])
    ram_gb = round(int(raw.get("ramBytes") or 0) / (1024**3), 1)
    free_gb = round(int(raw.get("freeBytes") or 0) / (1024**3), 1)

    missing = []
    reusable = []
    if raw.get("currentBackendPath"):
        reusable.append(f"Managed backend package ({RELEASE_VERSION})")
    elif raw.get("otherBackends"):
        missing.append(f"Upgrade managed backend to {RELEASE_VERSION} (found {raw['otherBackends']})")
    else:
        missing.append(f"Deploy managed backend package ({RELEASE_VERSION})")

    if raw.get("nativeReady"):
        reusable.append("Remote native audio & PDF tools")
    else:
        missing.append("Remote native audio & PDF tools (FFmpeg, Poppler, Tesseract)")

    if raw.get("profilesReady"):
        reusable.append("Remote Python inference profiles (tts, whisper, peer)")
    else:
        missing.append("Remote Python inference profiles (tts, whisper, peer)")

    if raw.get("localReady") and int(raw.get("installedModelDirs") or 0) >= 3 and int(raw.get("partialDownloads") or 0) == 0:
        reusable.append("Verified remote Voxtral TTS & ASR models")
    else:
        cached_count = int(raw.get("hfCachedModels") or 0)
        partials = int(raw.get("partialDownloads") or 0)
        if partials > 0:
            missing.append(f"Resume {partials} partial model download(s) on remote Mac")
        elif cached_count > 0:
            reusable.append(f"{cached_count} HuggingFace model cache(s) detected on remote Mac")
            missing.append("Verify/download remaining pinned remote models")
        else:
            missing.append("Download & verify pinned Voxtral TTS & ASR models on remote Mac")

    if raw.get("jobsDatabasePresent"):
        reusable.append("Existing remote job history & checkpoints (preserved)")

    all_ready = bool(raw.get("currentBackendPath") and raw.get("nativeReady") and raw.get("profilesReady") and raw.get("localReady"))
    update_needed = bool(not raw.get("currentBackendPath") and raw.get("otherBackends"))

    return {
        "remoteHome": raw.get("remoteHome"),
        "currentBackendPath": raw.get("currentBackendPath") or default_managed_backend_path(raw.get("remoteHome"), RELEASE_VERSION),
        "hasCurrentBackend": bool(raw.get("currentBackendPath")),
        "otherBackends": [b for b in str(raw.get("otherBackends") or "").split(",") if b],
        "hardware": {
            "appleSilicon": bool(raw.get("appleSilicon")),
            "arch": raw.get("arch"),
            "macOS": raw.get("macOS"),
            "ramBytes": int(raw.get("ramBytes") or 0),
            "ramGb": ram_gb,
            "recommendedRamGb": 16,
            "minimumRamGb": 8,
            "memoryTier": (
                "unsupported"
                if (not raw.get("appleSilicon") or (ram_gb and ram_gb < 7.5))
                else ("experimental_low_memory" if (ram_gb and ram_gb < 15.0) else "recommended")
            ),
            "diskFreeBytes": int(raw.get("freeBytes") or 0),
            "diskFreeGb": free_gb,
        },
        "summary": {
            "allComponentsReady": all_ready,
            "updateRequired": update_needed,
            "resumable": int(raw.get("partialDownloads") or 0) > 0,
            "missingComponents": missing,
            "reusableComponents": reusable,
            "jobsDatabasePresent": bool(raw.get("jobsDatabasePresent")),
        },
    }


def build_backend_archive(root: Path = ROOT) -> tuple[bytes, str]:
    """Return deterministic (tgz_bytes, sha256_hex) for Studio98-Backend.tgz."""
    prebuilt = root / "Studio98-Backend.tgz"
    if prebuilt.is_file():
        payload = prebuilt.read_bytes()
        return payload, hashlib.sha256(payload).hexdigest()

    buf_file = tempfile.NamedTemporaryFile(prefix="studio98_backend_", suffix=".tgz", delete=False)
    buf_path = Path(buf_file.name)
    buf_file.close()
    try:
        include_installer = (
            "activation", "setup", "studio", "remote-deploy", "provision.py", "sample.py",
            "models.json", "models-lowmem.json", "native.lock", "tts.lock", "whisper.lock", "peer.lock",
            "voice.in", "native-manifest.json", "python-manifest.json",
        )
        with tarfile.open(buf_path, "w:gz") as tf:
            if (root / "VERSION").is_file():
                tf.add(root / "VERSION", arcname="VERSION")
            for doc in ("LICENSE", "MODEL-LICENSES.md", "THIRD-PARTY-NOTICES.md"):
                if (root / doc).is_file():
                    tf.add(root / doc, arcname=doc)
            for item in include_installer:
                p = root / "installer" / item
                if p.is_file():
                    tf.add(p, arcname=f"installer/{item}")
            for py in sorted((root / "scripts/studio98").glob("*.py")):
                tf.add(py, arcname=f"scripts/studio98/{py.name}")
            assets_dir = root / "scripts/studio98/assets"
            if assets_dir.is_dir():
                for asset in sorted(assets_dir.rglob("*")):
                    if asset.is_file():
                        rel = asset.relative_to(root)
                        tf.add(asset, arcname=str(rel))
        payload = buf_path.read_bytes()
        return payload, hashlib.sha256(payload).hexdigest()
    finally:
        buf_path.unlink(missing_ok=True)


def _map_event_phase_to_host_state(phase: str) -> str:
    mapping = {
        "connecting": "connecting",
        "installing": "installing",
        "downloading": "installing",
        "downloading_models": "downloading_models",
        "verifying": "validating",
        "validating": "validating",
        "qualifying": "qualifying",
        "completed": "ready",
        "failed": "failed",
    }
    return mapping.get(phase, "installing")


class ProvisioningManager:
    """Thread-safe manager for asynchronous, resumable local and remote host provisioning."""

    def __init__(self, root: Path = ROOT, home: Path | None = None):
        self.root = Path(root)
        self.home = Path(home) if home is not None else None
        self._lock = Lock()
        self._ops: dict[str, dict] = {}
        self._procs: dict[str, subprocess.Popen] = {}
        self._load_pending_ops()

    def _pending_ops_path(self) -> Path:
        return self._effective_home() / "pending-operations.json"

    def _load_pending_ops(self) -> None:
        path = self._pending_ops_path()
        if not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for hid, rec in data.items():
                    if isinstance(rec, dict) and rec.get("operationId"):
                        self._ops[str(hid)] = dict(rec)
        except (OSError, ValueError):
            pass

    def _persist_pending_ops_locked(self) -> None:
        from studio98.text import atomic_json
        pending = {
            hid: {k: v for k, v in op.items() if k != "logs"}
            for hid, op in self._ops.items()
            if op.get("operationId") and (op.get("active") or op.get("subState") in UNCONFIRMED_SUBSTATES)
        }
        path = self._pending_ops_path()
        if pending:
            atomic_json(path, pending)
        elif path.is_file():
            path.unlink(missing_ok=True)

    def _commit_local_transaction(self, home: Path, operation_id: str, *, expected_tier: str | None = None) -> tuple[bool, str | None]:
        """Transition a qualified local trial transaction through trial_ready to durable commit."""
        op_journal = home / "activation" / "ops" / f"{operation_id}.json"
        helper = home / "activation" / "helper" / "activation"
        if not helper.is_file():
            helper = self.root / "installer" / "activation"
        if not (op_journal.is_file() and helper.is_file()):
            return False, "missing local activation journal or helper; commit unconfirmed"
        env = {**os.environ, "STUDIO98_HOME": str(home)}
        try:
            ready_proc = subprocess.run(
                [str(helper), "mark-trial-ready", operation_id],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            if ready_proc.returncode != 0:
                return False, (ready_proc.stderr or "").strip() or f"mark-trial-ready exited {ready_proc.returncode}"
            commit_proc = subprocess.run(
                [str(helper), "commit", operation_id],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            return False, "local commit timed out"
        except Exception as exc:
            return False, f"local commit error: {exc}"
        if commit_proc.returncode != 0:
            return False, (commit_proc.stderr or "").strip() or f"local commit exited {commit_proc.returncode}"
        for line in reversed((commit_proc.stdout or "").splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                proof = json.loads(line)
            except ValueError:
                continue
            if self._verify_terminal_proof(
                proof,
                operation_id,
                set(),
                allowed_tx={"committed"},
                expected_tier=expected_tier,
            ):
                return True, None
        return False, "local commit returned no valid terminal proof"

    def mark_publication_confirmed(self, host_id: str, operation_id: str, deployed_path: str) -> dict | None:
        """Clear a reconciled publication_unconfirmed record after durable registry save and live health proof."""
        with self._lock:
            op = self._ops.get(host_id)
            if not op or op.get("operationId") != operation_id:
                return self.get_operation(host_id)
            op.update(
                active=False,
                state="ready",
                subState=None,
                phase="completed",
                deployedPath=deployed_path,
                progress=1.0,
                finishedAt=time.time(),
            )
            self._persist_pending_ops_locked()
            return {**{k: v for k, v in op.items() if k != "logs"}, "logs": list(op.get("logs", []))}

    def _rollback_local_transaction(
        self,
        home: Path,
        operation_id: str,
        *,
        expected_tier: str | None = None,
    ) -> tuple[bool, str | None]:
        """Verify or execute local rollback via target activation journal; never treat absent backups as restored."""
        op_journal = home / "activation" / "ops" / f"{operation_id}.json"
        helper = home / "activation" / "helper" / "activation"
        if not helper.is_file():
            helper = self.root / "installer" / "activation"
        if op_journal.is_file() and helper.is_file():
            try:
                proc = subprocess.run(
                    [str(helper), "rollback", operation_id],
                    capture_output=True,
                    text=True,
                    env={**os.environ, "STUDIO98_HOME": str(home)},
                    timeout=30,
                )
            except subprocess.TimeoutExpired:
                return False, "local rollback timed out"
            except Exception as exc:
                return False, f"local rollback error: {exc}"
            if proc.returncode != 0:
                return False, (proc.stderr or "").strip() or f"local rollback exited {proc.returncode}"
            for line in reversed((proc.stdout or "").splitlines()):
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    proof = json.loads(line)
                except ValueError:
                    continue
                if self._verify_terminal_proof(
                    proof,
                    operation_id,
                    set(),
                    allowed_tx={"restored", "no_prior"},
                    expected_tier=expected_tier,
                ):
                    return True, None
            return False, "local rollback returned no valid restoration proof"
        # Standalone non-journaled fallback (only when an explicit predecessor backup directory actually exists).
        rt = home / "runtime"
        restored_any = False
        if rt.is_dir():
            for comp in ("native", "tts", "whisper", "peer"):
                prev = rt / f".previous-{comp}"
                cur = rt / comp
                if not prev.is_dir():
                    continue
                try:
                    if cur.exists():
                        failed = rt / f".failed-{comp}-{operation_id[:8]}"
                        if failed.exists():
                            shutil.rmtree(failed, ignore_errors=True)
                        cur.rename(failed)
                    prev.rename(cur)
                    restored_any = True
                except OSError as exc:
                    return False, f"failed to restore {comp}: {exc}"
        if restored_any:
            return True, None
        return False, "missing local activation journal and verified predecessor backup"

    @staticmethod
    def _cleanup_local_runtime_backups(home: Path) -> None:
        rt = home / "runtime"
        if not rt.is_dir():
            return
        for comp in ("native", "tts", "whisper", "peer"):
            prev = rt / f".previous-{comp}"
            if prev.is_dir():
                shutil.rmtree(prev, ignore_errors=True)

    def _effective_home(self) -> Path:
        return self.home if self.home is not None else current_home()

    def get_operation(self, host_id: str) -> dict | None:
        with self._lock:
            op = self._ops.get(host_id)
            if op is None:
                return None
            return {
                **{k: v for k, v in op.items() if k != "logs"},
                "logs": list(op.get("logs", [])),
            }

    def clear_finished_operation(self, host_id: str) -> None:
        with self._lock:
            op = self._ops.get(host_id)
            if op and not op.get("active") and op.get("subState") not in UNCONFIRMED_SUBSTATES:
                self._ops.pop(host_id, None)

    def _update_op(self, host_id: str, *, log_line: str | None = None, **fields) -> None:
        with self._lock:
            cur = self._ops.setdefault(host_id, {"hostId": host_id, "logs": []})
            cur.update(fields)
            if log_line:
                logs = cur.setdefault("logs", [])
                logs.append(log_line)
                if len(logs) > 80:
                    del logs[:-80]
            self._persist_pending_ops_locked()

    def cancel(self, host_id: str) -> dict:
        with self._lock:
            proc = self._procs.get(host_id)
            op = self._ops.get(host_id)
            if op and op.get("active"):
                op["cancelling"] = True
                op["message"] = "Stopping setup safely (completed downloads are preserved for resumption)…"
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except (OSError, ProcessLookupError):
                try:
                    proc.terminate()
                except OSError:
                    pass
        return self.get_operation(host_id) or {"hostId": host_id, "active": False}

    def _append_setup_log(self, line: str) -> None:
        try:
            home = self._effective_home()
            home.mkdir(mode=0o700, parents=True, exist_ok=True)
            stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            with (home / "setup.log").open("a", encoding="utf-8") as fh:
                fh.write(f"[{stamp}] {line}\n")
        except OSError:
            pass

    def _consume_installer_line(self, host_id: str, raw_line: str) -> None:
        line = raw_line.strip()
        if not line:
            return
        if host_id == "local":
            self._append_setup_log(line)
        if line.startswith("{") and line.endswith("}"):
            try:
                ev = json.loads(line)
                phase = str(ev.get("phase") or "installing")
                mapped_state = _map_event_phase_to_host_state(phase)
                msg = str(ev.get("message") or line)
                prog = ev.get("progress")
                self._update_op(
                    host_id,
                    state=mapped_state if mapped_state in HOST_STATES else "installing",
                    phase=phase,
                    message=msg,
                    progress=float(prog) if isinstance(prog, (int, float)) else None,
                    completedBytes=ev.get("completedBytes"),
                    totalBytes=ev.get("totalBytes"),
                    component=ev.get("component"),
                    log_line=msg,
                )
                return
            except ValueError:
                pass
        self._update_op(host_id, log_line=line)

    def start_local_provision(
        self,
        *,
        repair: bool = False,
        low_memory_4bit: bool = False,
        env_overrides: dict | None = None,
        on_finished=None,
    ) -> dict:
        host_id = "local"
        home_pre = self._effective_home()
        manifest_ovr_pre = (env_overrides or {}).get("STUDIO98_MODELS_MANIFEST")
        persisted_quant = get_local_quantization(home_pre / "hosts.json")
        if not repair and not low_memory_4bit and not manifest_ovr_pre:
            pre = inspect_local_environment(home=home_pre, root=self.root)
            if pre["summary"]["dependenciesReady"] and pre["summary"]["modelsReady"] and not pre["summary"]["conversionEnabled"]:
                if persisted_quant == "4bit" and not pre["summary"]["lowMemory4BitReady"]:
                    low_memory_4bit = True
                else:
                    # Resume directly from qualification using the persisted quantization tier.
                    return self.start_local_qualification(quantization=persisted_quant, on_finished=on_finished)

        target_quant = "4bit" if low_memory_4bit else persisted_quant
        target_repo = VOXTRAL_4BIT_REPO if target_quant == "4bit" else VOXTRAL_6BIT_REPO
        target_rev = VOXTRAL_4BIT_REV if target_quant == "4bit" else VOXTRAL_6BIT_REV

        operation_id = secrets.token_hex(16)
        with self._lock:
            existing = self._ops.get(host_id)
            if existing and existing.get("active"):
                return {**existing, "logs": list(existing.get("logs", []))}
            if existing and existing.get("subState") in UNCONFIRMED_SUBSTATES:
                return {**existing, "logs": list(existing.get("logs", []))}
            self._ops[host_id] = {
                "hostId": host_id,
                "operationId": operation_id,
                "active": True,
                "cancelling": False,
                "state": "downloading_models" if low_memory_4bit else "installing",
                "phase": "downloading_models" if low_memory_4bit else "installing",
                "quantization": target_quant,
                "modelRepo": target_repo,
                "modelRevision": target_rev,
                "message": (
                    f"Downloading optional Low-Memory 4-bit Voxtral model ({target_rev[:8]}, ~2.37 GiB)…"
                    if low_memory_4bit
                    else "Preparing local narration runtime…"
                ),
                "progress": 0.0,
                "completedBytes": None,
                "totalBytes": None,
                "error": None,
                "startedAt": time.time(),
                "logs": [
                    f"Downloading opt-in Low-Memory 4-bit weights ({target_repo}@{target_rev[:8]})…"
                    if low_memory_4bit
                    else "Starting local runtime installation…"
                ],
            }
            try:
                self._persist_pending_ops_locked()
            except OSError:
                self._ops.pop(host_id, None)
                raise
        self._append_setup_log(
            f"start_local_provision low_memory_4bit={low_memory_4bit} repair={repair} quant={target_quant} rev={target_rev}"
        )

        def worker():
            home = self._effective_home()
            env = {k: v for k, v in os.environ.items() if k not in {"HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"}}
            env["STUDIO98_HOME"] = str(home)
            env["STUDIO98_TX_ID"] = operation_id
            env["STUDIO98_TX_TIER"] = target_quant
            if env_overrides:
                for k, v in env_overrides.items():
                    if v is not None:
                        env[str(k)] = str(v)
            cmd = [str(self.root / "installer/setup"), "local", "--accept-licenses"]
            if repair:
                cmd.append("--repair")
            elif low_memory_4bit:
                cmd.append("--low-memory-4bit")
            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(self.root),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    start_new_session=True,
                )
                with self._lock:
                    self._procs[host_id] = proc
                assert proc.stdout is not None
                for raw in proc.stdout:
                    self._consume_installer_line(host_id, raw)
                rc = proc.wait()
                with self._lock:
                    self._procs.pop(host_id, None)
                    was_cancelled = bool(self._ops.get(host_id, {}).get("cancelling"))
                if was_cancelled:
                    rb_ok, rb_err = self._rollback_local_transaction(home, operation_id, expected_tier=persisted_quant)
                    self._update_op(
                        host_id,
                        operationId=operation_id,
                        active=False,
                        state="installation_required" if rb_ok else "failed",
                        subState=None if rb_ok else "rollback_unconfirmed",
                        phase="cancelled" if rb_ok else "failed",
                        error=None if rb_ok else rb_err,
                        message=(
                            "Setup paused. Partial downloads were saved — click Resume Setup to continue."
                            if rb_ok else f"Setup cancelled; rollback unconfirmed ({rb_err})."
                        ),
                        finishedAt=time.time(),
                    )
                    return
                if rc == 20:
                    qual = load_qualification(home / "qualification.json") or {}
                    rb_ok, rb_err = self._rollback_local_transaction(home, operation_id, expected_tier=persisted_quant)
                    err_msg = qual.get("reason") or "Hardware qualification failed under Studio memory limits."
                    if not rb_ok:
                        err_msg = f"{err_msg} (rollback unconfirmed: {rb_err})"
                    self._update_op(
                        host_id,
                        operationId=operation_id,
                        active=False,
                        state="failed",
                        subState="qualification_failed" if rb_ok else "rollback_unconfirmed",
                        phase="failed",
                        error=err_msg,
                        message=err_msg,
                        qualification=qual,
                        failureTelemetry=qual.get("failureTelemetry"),
                        failedStage=qual.get("failedStage"),
                        finishedAt=time.time(),
                    )
                    return
                if rc != 0:
                    rb_ok, rb_err = self._rollback_local_transaction(home, operation_id, expected_tier=persisted_quant)
                    last_logs = (self.get_operation(host_id) or {}).get("logs", [])
                    err_msg = last_logs[-1] if last_logs else f"Installer exited with code {rc}."
                    if not rb_ok:
                        err_msg = f"{err_msg} (rollback unconfirmed: {rb_err})"
                    self._update_op(
                        host_id,
                        operationId=operation_id,
                        active=False,
                        state="failed",
                        subState=None if rb_ok else "rollback_unconfirmed",
                        phase="failed",
                        error=err_msg,
                        message=err_msg,
                        finishedAt=time.time(),
                    )
                    return

                if low_memory_4bit:
                    verify_4bit = inspect_local_environment(home=home, root=self.root, trial_tx_id=operation_id)
                    if not verify_4bit["summary"]["lowMemory4BitReady"]:
                        rb_ok, rb_err = self._rollback_local_transaction(home, operation_id, expected_tier=persisted_quant)
                        msg = "Low-Memory 4-bit model download did not pass SHA-256 verification. Retry to resume download."
                        if not rb_ok:
                            msg = f"{msg} (rollback unconfirmed: {rb_err})"
                        self._append_setup_log(f"ERROR: {msg}")
                        self._update_op(
                            host_id,
                            operationId=operation_id,
                            active=False,
                            state="failed",
                            subState=None if rb_ok else "rollback_unconfirmed",
                            phase="failed",
                            error=msg,
                            message=msg,
                            finishedAt=time.time(),
                        )
                        return
                    self._append_setup_log(f"4-bit snapshot verified ({VOXTRAL_4BIT_REPO}@{VOXTRAL_4BIT_REV}). Starting guarded 4-bit qualification.")
                    self._update_op(
                        host_id,
                        state="qualifying",
                        phase="qualifying",
                        progress=0.85,
                        quantization="4bit",
                        modelRepo=VOXTRAL_4BIT_REPO,
                        modelRevision=VOXTRAL_4BIT_REV,
                        message=f"Running guarded 4-bit hardware qualification ({VOXTRAL_4BIT_REV[:8]})…",
                        log_line="4-bit weights verified. Starting guarded 4-bit qualification…",
                    )
                    res = run_qualification(home / "qualification.json", quantization="4bit", home=home)
                    self._append_setup_log(
                        f"4-bit qualification finished passed={res.get('passed')} tier={res.get('quantizationTier')} reason={res.get('reason')}"
                    )
                    if res.get("passed"):
                        commit_ok, commit_err = self._commit_local_transaction(home, operation_id, expected_tier="4bit")
                        if not commit_ok:
                            rb_ok, rb_err = self._rollback_local_transaction(home, operation_id, expected_tier=persisted_quant)
                            err_msg = f"Local 4-bit commit failed: {commit_err}"
                            if not rb_ok:
                                err_msg = f"{err_msg} (rollback unconfirmed: {rb_err})"
                            self._update_op(
                                host_id,
                                operationId=operation_id,
                                active=False,
                                state="failed",
                                subState=None if rb_ok else "rollback_unconfirmed",
                                phase="failed",
                                error=err_msg,
                                message=err_msg,
                                finishedAt=time.time(),
                            )
                            return
                        self._update_op(
                            host_id,
                            operationId=operation_id,
                            active=False,
                            state="ready",
                            subState=None,
                            phase="completed",
                            progress=1.0,
                            message=res.get("reason") or "Low-Memory 4-bit qualification passed.",
                            qualification=res,
                            finishedAt=time.time(),
                        )
                    else:
                        rb_ok, rb_err = self._rollback_local_transaction(home, operation_id, expected_tier=persisted_quant)
                        reason = res.get("reason") or "Low-Memory 4-bit qualification failed."
                        if not rb_ok:
                            reason = f"{reason} (rollback unconfirmed: {rb_err})"
                        self._update_op(
                            host_id,
                            operationId=operation_id,
                            active=False,
                            state="failed",
                            subState="qualification_failed" if rb_ok else "rollback_unconfirmed",
                            phase="failed",
                            error=reason,
                            message=reason,
                            qualification=res,
                            failureTelemetry=res.get("failureTelemetry"),
                            failedStage=res.get("failedStage"),
                            finishedAt=time.time(),
                        )
                    return

                self._update_op(host_id, state="validating", phase="validating", message="Verifying installed components…")
                manifest_ovr = (env_overrides or {}).get("STUDIO98_MODELS_MANIFEST")
                report = inspect_local_environment(home=home, root=self.root, models_manifest_override=manifest_ovr)
                if not (report["summary"]["dependenciesReady"] and report["summary"]["modelsReady"]):
                    missing = ", ".join(report["summary"]["missingComponents"]) or "unverified component"
                    msg = f"Verification incomplete after install: {missing}"
                    self._update_op(host_id, active=False, state="failed", phase="failed", error=msg, message=msg, finishedAt=time.time())
                    return
                if report["qualification"]["qualified"] is False:
                    reason = report["qualification"]["failedReason"] or "Hardware qualification failed."
                    self._update_op(
                        host_id,
                        active=False,
                        state="failed",
                        subState="qualification_failed",
                        phase="failed",
                        error=reason,
                        message=reason,
                        failureTelemetry=report["qualification"].get("failureTelemetry"),
                        failedStage=report["qualification"].get("failedStage"),
                        finishedAt=time.time(),
                    )
                    return
                next_state = "qualification_required" if report["qualification"]["required"] else "ready"
                done_msg = (
                    "Dependencies and models installed. Run Hardware Qualification to enable local synthesis."
                    if next_state == "qualification_required"
                    else "Local Voxtral runtime and models verified."
                )
                self._update_op(
                    host_id,
                    active=False,
                    state=next_state,
                    phase="completed",
                    progress=1.0,
                    message=done_msg,
                    finishedAt=time.time(),
                )
            except Exception as exc:
                with self._lock:
                    self._procs.pop(host_id, None)
                self._update_op(
                    host_id,
                    active=False,
                    state="failed",
                    phase="failed",
                    error=str(exc),
                    message=str(exc),
                    finishedAt=time.time(),
                )
            finally:
                if on_finished:
                    try:
                        on_finished(self.get_operation(host_id))
                    except Exception:
                        pass

        Thread(target=worker, daemon=True).start()
        return self.get_operation(host_id)

    def start_local_qualification(self, *, stage_runner=None, quantization: str | None = None, on_finished=None) -> dict:
        host_id = "local"
        home_pre = self._effective_home()
        resolved_quant = quantization if quantization in {"6bit", "4bit"} else get_local_quantization(home_pre / "hosts.json")
        quant_label = "4-bit" if resolved_quant == "4bit" else "6-bit"
        target_repo = VOXTRAL_4BIT_REPO if resolved_quant == "4bit" else VOXTRAL_6BIT_REPO
        target_rev = VOXTRAL_4BIT_REV if resolved_quant == "4bit" else VOXTRAL_6BIT_REV
        with self._lock:
            existing = self._ops.get(host_id)
            if existing and existing.get("active"):
                return {**existing, "logs": list(existing.get("logs", []))}
            self._ops[host_id] = {
                "hostId": host_id,
                "active": True,
                "cancelling": False,
                "state": "qualifying",
                "phase": "qualifying",
                "quantization": resolved_quant,
                "modelRepo": target_repo,
                "modelRevision": target_rev,
                "message": f"Running empirical 3-stage sequential Voxtral {quant_label} ({target_rev[:8]}) + ASR qualification…",
                "progress": 0.15,
                "error": None,
                "startedAt": time.time(),
                "logs": [f"Starting sequential memory-guarded hardware qualification ({quant_label}, {target_rev[:8]})…"],
            }
        self._append_setup_log(f"start_local_qualification quant={resolved_quant} rev={target_rev}")

        def worker():
            home = self._effective_home()
            qual_path = home / "qualification.json"
            try:
                kwargs = {"qual_path": qual_path, "quantization": resolved_quant, "home": home}
                if stage_runner is not None:
                    kwargs["stage_runner"] = stage_runner
                res = run_qualification(**kwargs)
                self._append_setup_log(
                    f"qualification finished passed={res.get('passed')} tier={res.get('quantizationTier')} reason={res.get('reason')}"
                )
                if res.get("passed"):
                    self._update_op(
                        host_id,
                        active=False,
                        state="ready",
                        phase="completed",
                        progress=1.0,
                        message=res.get("reason") or "Hardware qualification passed.",
                        qualification=res,
                        finishedAt=time.time(),
                        log_line=res.get("reason") or "Hardware qualification passed.",
                    )
                else:
                    reason = res.get("reason") or "Hardware qualification did not pass."
                    self._update_op(
                        host_id,
                        active=False,
                        state="failed",
                        subState="qualification_failed",
                        phase="failed",
                        error=reason,
                        message=reason,
                        qualification=res,
                        failureTelemetry=res.get("failureTelemetry"),
                        failedStage=res.get("failedStage"),
                        finishedAt=time.time(),
                        log_line=reason,
                    )
            except Exception as exc:
                self._update_op(
                    host_id,
                    active=False,
                    state="failed",
                    subState="qualification_failed",
                    phase="failed",
                    error=str(exc),
                    message=str(exc),
                    finishedAt=time.time(),
                    log_line=str(exc),
                )
            finally:
                if on_finished:
                    try:
                        on_finished(self.get_operation(host_id))
                    except Exception:
                        pass

        Thread(target=worker, daemon=True).start()
        return self.get_operation(host_id)

    def start_optional_samples(self, *, on_finished=None) -> dict:
        host_id = "local"
        with self._lock:
            existing = self._ops.get(host_id)
            if existing and existing.get("active"):
                return {**existing, "logs": list(existing.get("logs", []))}
            self._ops[host_id] = {
                "hostId": host_id,
                "active": True,
                "cancelling": False,
                "state": "validating",
                "phase": "generating_samples",
                "message": "Generating optional Italian and English voice samples…",
                "progress": 0.4,
                "error": None,
                "startedAt": time.time(),
                "logs": ["Generating optional IT/EN voice samples (single model load)…"],
            }

        def worker():
            home = self._effective_home()
            try:
                rec = generate_optional_samples(home=home)
                if rec.get("available"):
                    self._update_op(
                        host_id,
                        active=False,
                        state="ready",
                        phase="completed",
                        progress=1.0,
                        message="Optional voice samples generated.",
                        samples=rec,
                        finishedAt=time.time(),
                    )
                else:
                    msg = rec.get("error") or "Optional voice sample generation failed (conversion remains enabled)."
                    self._update_op(
                        host_id,
                        active=False,
                        state="ready",
                        subState="optional_samples_failed",
                        phase="completed",
                        progress=1.0,
                        message=msg,
                        samples=rec,
                        finishedAt=time.time(),
                    )
            except Exception as exc:
                self._update_op(
                    host_id,
                    active=False,
                    state="ready",
                    subState="optional_samples_failed",
                    phase="completed",
                    progress=1.0,
                    message=f"Optional voice sample generation failed: {exc}",
                    finishedAt=time.time(),
                )
            finally:
                if on_finished:
                    try:
                        on_finished(self.get_operation(host_id))
                    except Exception:
                        pass

        Thread(target=worker, daemon=True).start()
        return self.get_operation(host_id)

    @staticmethod
    def _verify_terminal_proof(
        proof: object,
        operation_id: str,
        expected_paths: set[str],
        *,
        allowed_tx: set[str] | None = None,
        expected_runtime_sha: str | None = None,
        expected_markers_sha: str | None = None,
        expected_archive_sha: str | None = None,
        expected_tier: str | None = None,
    ) -> bool:
        if not isinstance(proof, dict):
            return False
        tx = proof.get("tx")
        if tx not in (allowed_tx or {"restored", "no_prior", "committed"}):
            return False
        if proof.get("operationId") != operation_id:
            return False
        rt_sha = proof.get("runtimeSha256")
        mk_sha = proof.get("markersSha256")
        if not (isinstance(rt_sha, str) and re.fullmatch(r"[0-9a-f]{64}", rt_sha)):
            return False
        if not (isinstance(mk_sha, str) and re.fullmatch(r"[0-9a-f]{64}", mk_sha)):
            return False
        if expected_runtime_sha and rt_sha != expected_runtime_sha:
            return False
        if expected_markers_sha and mk_sha != expected_markers_sha:
            return False
        if expected_archive_sha and proof.get("archiveSha256") != expected_archive_sha:
            return False
        if expected_tier and proof.get("tier") != expected_tier:
            return False
        if tx in {"restored", "committed"} and expected_paths and proof.get("path") not in expected_paths:
            return False
        return True

    def reconcile_pending_operation(self, host_entry: dict) -> dict | None:
        """Query target status-by-ID for an unconfirmed operation on restart/reconnect."""
        host_id = host_entry["id"]
        op = self.get_operation(host_id)
        if not op or op.get("active") or op.get("subState") not in UNCONFIRMED_SUBSTATES:
            return op
        operation_id = op.get("operationId")
        if not operation_id:
            return op
        ssh_host = host_entry.get("sshHost")
        if not ssh_host:
            return op
        ssh_cfg = host_entry.get("sshConfigPath")
        remote_home = host_entry.get("remoteHome") or ""
        cmd = ["/usr/bin/ssh"]
        if ssh_cfg:
            cmd += ["-F", str(ssh_cfg)]
        cmd += [
            "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "ClearAllForwardings=yes", "-o", "ConnectTimeout=10",
            "--", ssh_host,
        ]
        env_prefix = f"export STUDIO98_HOME={shlex.quote(remote_home)} && " if remote_home else ""
        status_script = (
            "set -euo pipefail; "
            f"STUDIO98_TX_ACTION=status STUDIO98_TX_ID={shlex.quote(operation_id)}; "
            'data="${STUDIO98_HOME:-$HOME/Library/Application Support/Studio98 Public}"; '
            'helper="$data/activation/helper/activation"; '
            f'if [ -x "$helper" ]; then exec "$helper" status {shlex.quote(operation_id)}; fi; '
            'exit 1'
        )
        try:
            proc = subprocess.run([*cmd, env_prefix + status_script], capture_output=True, text=True, timeout=20)
        except Exception:
            return op
        if proc.returncode != 0:
            return op
        expected_paths = {p for p in (op.get("priorBackendPath"), op.get("deployedPath"), host_entry.get("backendPath")) if p}
        for line in reversed((proc.stdout or "").splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                proof = json.loads(line)
            except ValueError:
                continue
            if self._verify_terminal_proof(
                proof,
                operation_id,
                expected_paths,
                expected_runtime_sha=op.get("priorRuntimeSha256") if proof.get("tx") in {"restored", "no_prior"} else None,
                expected_markers_sha=op.get("priorMarkersSha256") if proof.get("tx") in {"restored", "no_prior"} else None,
                expected_archive_sha=op.get("expectedArchiveSha256") if proof.get("tx") == "committed" else None,
                expected_tier=op.get("requestedTier") if proof.get("tx") == "committed" else None,
            ):
                tx = proof["tx"]
                if tx in {"restored", "no_prior"}:
                    self._update_op(
                        host_id,
                        operationId=operation_id,
                        active=False,
                        state="failed",
                        subState=None,
                        phase="failed",
                        reconciledOutcome=tx,
                        finishedAt=time.time(),
                    )
                elif tx == "committed":
                    self._update_op(
                        host_id,
                        operationId=operation_id,
                        active=False,
                        state="ready",
                        subState="publication_unconfirmed",
                        phase="committed",
                        deployedPath=proof.get("path"),
                        reconciledOutcome="committed",
                    )
                return self.get_operation(host_id)
        return op

    def start_remote_provision(
        self,
        host_entry: dict,
        *,
        repair: bool = False,
        remote_env_overrides: dict | None = None,
        on_deployed=None,
    ) -> dict:
        host_id = host_entry["id"]
        ssh_host = host_entry["sshHost"]
        ssh_cfg = host_entry.get("sshConfigPath")
        remote_home = host_entry.get("remoteHome") or ""
        operation_id = secrets.token_hex(16)
        prior_backend_path = host_entry.get("backendPath")

        with self._lock:
            existing = self._ops.get(host_id)
            if existing and existing.get("active"):
                return {**existing, "logs": list(existing.get("logs", []))}
            if existing and existing.get("subState") in UNCONFIRMED_SUBSTATES:
                return {**existing, "logs": list(existing.get("logs", []))}
            self._ops[host_id] = {
                "hostId": host_id,
                "operationId": operation_id,
                "priorBackendPath": prior_backend_path,
                "active": True,
                "cancelling": False,
                "state": "connecting",
                "phase": "prepared",
                "message": f"Connecting to {host_entry.get('label') or ssh_host}…",
                "progress": 0.05,
                "error": None,
                "startedAt": time.time(),
                "logs": [f"Connecting over OpenSSH to {ssh_host}…"],
            }
            try:
                # Durable controller intent is a mandatory precondition before any remote mutation.
                self._persist_pending_ops_locked()
            except OSError:
                self._ops.pop(host_id, None)
                raise

        def ssh_base_cmd() -> list[str]:
            cmd = ["/usr/bin/ssh"]
            if ssh_cfg:
                cmd += ["-F", str(ssh_cfg)]
            cmd += [
                "-T",
                "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=yes",
                "-o", "ClearAllForwardings=yes",
                "-o", "ConnectTimeout=10",
                "-o", "ServerAliveInterval=15",
                "-o", "ServerAliveCountMax=2",
                "--",
                ssh_host,
            ]
            return cmd

        def remote_env_prefix(extra: dict[str, str] | None = None) -> str:
            exports = []
            if remote_home:
                exports.append(f"STUDIO98_HOME={shlex.quote(remote_home)}")
            if remote_env_overrides:
                for k, v in remote_env_overrides.items():
                    if v is not None and re.fullmatch(r"[A-Z0-9_]+", str(k)):
                        exports.append(f"{k}={shlex.quote(str(v))}")
            if extra:
                for k, v in extra.items():
                    if v is not None and re.fullmatch(r"[A-Z0-9_]+", str(k)):
                        exports.append(f"{k}={shlex.quote(str(v))}")
            return ("export " + " ".join(exports) + " && ") if exports else ""

        def worker():
            deployed_path = None
            committed = False
            commit_sent = False
            stage_started = False
            prior_runtime_sha = None
            prior_markers_sha = None

            def _safe_update_op(**fields):
                try:
                    self._update_op(host_id, **fields)
                except OSError:
                    with self._lock:
                        cur = self._ops.setdefault(host_id, {"hostId": host_id, "logs": []})
                        cur.update({k: v for k, v in fields.items() if k != "log_line"})

            def query_remote_status() -> tuple[str | None, dict | None, str | None]:
                expected_paths = {p for p in (prior_backend_path, deployed_path) if p}
                status_script = (
                    "set -euo pipefail; "
                    f"STUDIO98_TX_ACTION=status STUDIO98_TX_ID={shlex.quote(operation_id)}; "
                    'data="${STUDIO98_HOME:-$HOME/Library/Application Support/Studio98 Public}"; '
                    'helper="$data/activation/helper/activation"; '
                    f'if [ -x "$helper" ]; then exec "$helper" status {shlex.quote(operation_id)}; fi; '
                    'exit 1'
                )
                try:
                    proc = subprocess.run(
                        [*ssh_base_cmd(), remote_env_prefix() + status_script],
                        capture_output=True,
                        text=True,
                        timeout=20,
                    )
                except subprocess.TimeoutExpired:
                    return None, None, "status timed out"
                except Exception as st_exc:
                    return None, None, f"status error: {st_exc}"
                if proc.returncode != 0:
                    return None, None, f"status exited with {proc.returncode}"
                for line in reversed((proc.stdout or "").splitlines()):
                    line = line.strip()
                    if not line.startswith("{"):
                        continue
                    try:
                        proof = json.loads(line)
                    except ValueError:
                        continue
                    if self._verify_terminal_proof(
                        proof,
                        operation_id,
                        expected_paths,
                        expected_runtime_sha=prior_runtime_sha if proof.get("tx") in {"restored", "no_prior"} else None,
                        expected_markers_sha=prior_markers_sha if proof.get("tx") in {"restored", "no_prior"} else None,
                    ):
                        return proof["tx"], proof, None
                return None, None, "status returned no valid terminal proof"

            def rollback_remote_deploy() -> tuple[bool, str | None]:
                if not deployed_path or committed:
                    return True, None
                expected_paths = {p for p in (prior_backend_path, deployed_path) if p}
                rollback_script = (
                    "set -euo pipefail; "
                    f"STUDIO98_TX_ACTION=rollback STUDIO98_TX_ID={shlex.quote(operation_id)}; "
                    'data="${STUDIO98_HOME:-$HOME/Library/Application Support/Studio98 Public}"; '
                    'helper="$data/activation/helper/activation"; '
                    f'if [ -x "$helper" ]; then exec "$helper" rollback {shlex.quote(operation_id)}; fi; '
                    f'echo "Missing target activation helper or journal for {operation_id}; refusing blind rollback." >&2; '
                    'exit 1'
                )
                try:
                    proc = subprocess.run(
                        [*ssh_base_cmd(), remote_env_prefix() + rollback_script],
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                except subprocess.TimeoutExpired:
                    return False, "rollback timed out"
                except Exception as rb_exc:
                    return False, f"rollback command error: {rb_exc}"
                if proc.returncode != 0:
                    return False, f"rollback exited with status {proc.returncode}"
                for line in reversed((proc.stdout or "").splitlines()):
                    line = line.strip()
                    if not line.startswith("{"):
                        continue
                    try:
                        proof = json.loads(line)
                    except ValueError:
                        continue
                    if self._verify_terminal_proof(
                        proof,
                        operation_id,
                        expected_paths,
                        allowed_tx={"restored", "no_prior"},
                        expected_runtime_sha=prior_runtime_sha,
                        expected_markers_sha=prior_markers_sha,
                    ):
                        return True, None
                return False, "rollback returned no valid restoration proof"

            def validate_remote_health(target_path: str, *, trial: bool = False) -> None:
                extra_env = {"STUDIO98_TRIAL_TX_ID": operation_id} if trial else None
                health_cmd = (
                    remote_env_prefix(extra_env)
                    + f"cd -- {shlex.quote(target_path)} && printf '%s\\n' '{{\"op\":\"health\"}}' | ./installer/studio rpc"
                )
                health_proc = subprocess.run(
                    [*ssh_base_cmd(), health_cmd],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if health_proc.returncode != 0:
                    err = (health_proc.stderr or "").strip()
                    raise RuntimeError(f"Remote backend health check failed: {err[:240] or health_proc.returncode}")
                json_lines = [ln for ln in (health_proc.stdout or "").splitlines() if ln.strip().startswith("{")]
                if not json_lines:
                    raise RuntimeError("Remote backend returned an empty RPC health response.")
                health = json.loads(json_lines[-1])
                from studio98.version import ENGINE_ID, evaluate_backend_compatibility
                caps = health.get("capabilities") if isinstance(health.get("capabilities"), dict) else {}
                if "protocolVersion" not in caps and "protocolVersion" in health:
                    caps = {**caps, "protocolVersion": health.get("protocolVersion")}
                compat = evaluate_backend_compatibility(
                    health.get("version"),
                    backend_path=target_path,
                    capabilities=caps,
                )
                if not compat["compatible"] or health.get("version") != RELEASE_VERSION or health.get("engine") != ENGINE_ID:
                    raise RuntimeError(
                        compat.get("reason")
                        or f"Remote backend version mismatch after deploy (got {health.get('version')}, expected {RELEASE_VERSION})."
                    )
                readiness = health.get("readiness") if isinstance(health.get("readiness"), dict) else None
                if health.get("ready") is not True or readiness is None or readiness.get("ready") is not True:
                    raise RuntimeError("Remote backend did not report positive readiness verdict after setup and qualification.")

            try:
                # 1. Stage versioned managed backend tarball
                _safe_update_op(
                    operationId=operation_id,
                    state="installing",
                    phase="installing",
                    progress=0.1,
                    message=f"Deploying managed Studio 98 {RELEASE_VERSION} backend package…",
                    log_line=f"Packaging and deploying {RELEASE_VERSION} backend archive…",
                )
                tgz_bytes, tgz_sha = build_backend_archive(self.root)
                _safe_update_op(expectedArchiveSha256=tgz_sha)
                deploy_script = (self.root / "installer/remote-deploy").read_text(encoding="utf-8")
                deploy_remote_cmd = (
                    remote_env_prefix({"STUDIO98_TX_ID": operation_id})
                    + f"/bin/bash -c {shlex.quote(deploy_script)} studio98 {shlex.quote(tgz_sha)}"
                )
                stage_started = True
                try:
                    deploy_proc = subprocess.run(
                        [*ssh_base_cmd(), deploy_remote_cmd],
                        input=tgz_bytes,
                        capture_output=True,
                        timeout=180,
                    )
                except subprocess.TimeoutExpired as exc:
                    err_text = f"Remote backend staging timed out before reply: {exc}"
                    if on_deployed:
                        try:
                            on_deployed(None, "failed", err_text)
                        except Exception:
                            pass
                    _safe_update_op(
                        operationId=operation_id,
                        active=False,
                        state="failed",
                        subState="stage_unconfirmed",
                        phase="failed",
                        error=err_text,
                        message=err_text,
                        finishedAt=time.time(),
                        log_line=f"Error: {err_text}",
                    )
                    return
                if deploy_proc.returncode != 0:
                    err = deploy_proc.stderr.decode("utf-8", errors="replace").strip()
                    raise RuntimeError(f"Remote backend deployment failed: {err[:240] or deploy_proc.returncode}")
                out_lines = deploy_proc.stdout.decode("utf-8", errors="replace").splitlines()
                path_line = next((ln for ln in reversed(out_lines) if ln.startswith("STUDIO98_PATH=")), None)
                if not path_line:
                    raise RuntimeError("Remote Mac did not confirm the deployed backend directory.")
                deployed_path = path_line[len("STUDIO98_PATH="):].strip()
                if not deployed_path.startswith("/") or any(ord(c) < 32 for c in deployed_path):
                    raise RuntimeError("Remote Mac returned an invalid backend path.")

                # 2. Run idempotent/resumable remote setup with target-owned trial handshake
                repair_flag = " --repair" if repair else ""
                tx_env = {
                    "STUDIO98_TX_ID": operation_id,
                    "STUDIO98_TX_MANAGED": "1",
                    "STUDIO98_TX_ARCHIVE_SHA": tgz_sha,
                    **({"STUDIO98_TX_PRIOR_PATH": prior_backend_path} if prior_backend_path else {}),
                }
                setup_remote_cmd = (
                    remote_env_prefix(tx_env)
                    + f"cd -- {shlex.quote(deployed_path)} && ./installer/setup local --accept-licenses{repair_flag}"
                )
                proc = subprocess.Popen(
                    [*ssh_base_cmd(), setup_remote_cmd],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    start_new_session=True,
                )
                with self._lock:
                    self._procs[host_id] = proc
                assert proc.stdout is not None
                trial_ready_seen = False
                committed_proof_seen = False
                restored_proof_seen = False
                health_error = None
                expected_paths = {p for p in (prior_backend_path, deployed_path) if p}
                for raw in proc.stdout:
                    stripped = raw.strip()
                    if stripped.startswith("{"):
                        try:
                            evt = json.loads(stripped)
                        except ValueError:
                            evt = None
                        if isinstance(evt, dict) and evt.get("tx"):
                            tx_kind = evt.get("tx")
                            if tx_kind == "trial_started" and evt.get("operationId") == operation_id:
                                prior_runtime_sha = evt.get("priorRuntimeSha256")
                                prior_markers_sha = evt.get("priorMarkersSha256")
                                _safe_update_op(
                                    priorRuntimeSha256=prior_runtime_sha,
                                    priorMarkersSha256=prior_markers_sha,
                                )
                                continue
                            if tx_kind == "trial_ready" and evt.get("operationId") == operation_id:
                                trial_ready_seen = True
                                _safe_update_op(
                                    operationId=operation_id,
                                    state="validating",
                                    phase="validating",
                                    progress=0.95,
                                    message="Validating remote backend version and Voxtral readiness…",
                                    log_line="Validating remote private trial RPC health…",
                                )
                                with self._lock:
                                    was_cancelled_now = bool(self._ops.get(host_id, {}).get("cancelling"))
                                if not was_cancelled_now:
                                    try:
                                        validate_remote_health(deployed_path, trial=True)
                                    except Exception as h_exc:
                                        health_error = h_exc
                                if getattr(proc, "stdin", None) is not None:
                                    if health_error is None and not was_cancelled_now:
                                        commit_sent = True
                                        proc.stdin.write(f"commit {operation_id}\n")
                                    else:
                                        proc.stdin.write(f"rollback {operation_id}\n")
                                    proc.stdin.flush()
                                    proc.stdin.close()
                                continue
                            if tx_kind == "committed" and self._verify_terminal_proof(
                                evt,
                                operation_id,
                                expected_paths,
                                allowed_tx={"committed"},
                                expected_archive_sha=tgz_sha,
                            ):
                                committed_proof_seen = True
                                continue
                            if tx_kind in {"restored", "no_prior"} and self._verify_terminal_proof(
                                evt,
                                operation_id,
                                expected_paths,
                                allowed_tx={"restored", "no_prior"},
                                expected_runtime_sha=prior_runtime_sha,
                                expected_markers_sha=prior_markers_sha,
                            ):
                                restored_proof_seen = True
                                continue
                    self._consume_installer_line(host_id, raw)
                rc = proc.wait()
                with self._lock:
                    self._procs.pop(host_id, None)
                    was_cancelled = bool(self._ops.get(host_id, {}).get("cancelling"))
                if commit_sent:
                    if committed_proof_seen and rc == 0:
                        committed = True
                    else:
                        # Uncertain commit: query target status before taking any recovery action.
                        st_tx, _, st_err = query_remote_status()
                        if st_tx == "committed":
                            committed = True
                        else:
                            err_text = f"Commit decision sent but target acknowledgement was lost ({st_err or rc})."
                            _safe_update_op(
                                operationId=operation_id,
                                active=False,
                                state="failed",
                                subState="activation_unconfirmed",
                                phase="failed",
                                deployedPath=deployed_path,
                                error=err_text,
                                message=err_text,
                                finishedAt=time.time(),
                                log_line=f"Error: {err_text}",
                            )
                            return
                else:
                    if was_cancelled:
                        rb_ok, rb_err = (True, None) if restored_proof_seen else rollback_remote_deploy()
                        _safe_update_op(
                            operationId=operation_id,
                            active=False,
                            state="installation_required" if rb_ok else "failed",
                            subState=None if rb_ok else "rollback_unconfirmed",
                            phase="cancelled" if rb_ok else "failed",
                            error=None if rb_ok else f"Provisioning cancelled ({rb_err}).",
                            message=(
                                "Remote provisioning paused. Completed downloads remain cached on the remote Mac."
                                if rb_ok
                                else f"Remote provisioning cancelled, but rollback could not be confirmed ({rb_err})."
                            ),
                            finishedAt=time.time(),
                        )
                        if on_deployed:
                            on_deployed(None, "installation_required" if rb_ok else "failed", rb_err)
                        return
                    if health_error is not None:
                        raise health_error
                    if rc != 0:
                        last_logs = (self.get_operation(host_id) or {}).get("logs", [])
                        err_msg = last_logs[-1] if last_logs else f"Remote setup exited with status {rc}."
                        raise RuntimeError(err_msg)
                    if not trial_ready_seen:
                        # Standalone/non-managed fallback: validate health explicitly before commit.
                        _safe_update_op(
                            operationId=operation_id,
                            state="validating",
                            phase="validating",
                            progress=0.95,
                            message="Validating remote backend version and Voxtral readiness…",
                            log_line="Validating remote RPC health…",
                        )
                        validate_remote_health(deployed_path, trial=False)
                        committed = True

                if on_deployed:
                    try:
                        on_deployed(deployed_path, "ready", RELEASE_VERSION)
                    except Exception as pub_exc:
                        err_text = f"Target committed at {deployed_path}, but controller registry publication failed: {pub_exc}"
                        _safe_update_op(
                            operationId=operation_id,
                            active=False,
                            state="failed",
                            subState="publication_unconfirmed",
                            phase="failed",
                            deployedPath=deployed_path,
                            error=err_text,
                            message=err_text,
                            finishedAt=time.time(),
                            log_line=f"Error: {err_text}",
                        )
                        return
                _safe_update_op(
                    operationId=operation_id,
                    active=False,
                    state="ready",
                    subState=None,
                    phase="completed",
                    progress=1.0,
                    deployedPath=deployed_path,
                    message=f"{host_entry.get('label') or ssh_host} is provisioned and Ready ({RELEASE_VERSION}).",
                    finishedAt=time.time(),
                    log_line=f"Remote host verified Ready at {deployed_path}.",
                )
            except Exception as exc:
                rb_ok, rb_err = rollback_remote_deploy()
                with self._lock:
                    self._procs.pop(host_id, None)
                err_text = str(exc) if rb_ok else f"{exc} (rollback unconfirmed: {rb_err})"
                sub_state = None if rb_ok else "rollback_unconfirmed"
                if stage_started and not deployed_path:
                    sub_state = "stage_unconfirmed"
                if on_deployed:
                    try:
                        on_deployed(None, "failed", err_text)
                    except Exception:
                        pass
                _safe_update_op(
                    operationId=operation_id,
                    active=False,
                    state="failed",
                    subState=sub_state,
                    phase="failed",
                    error=err_text,
                    message=err_text,
                    finishedAt=time.time(),
                    log_line=f"Error: {err_text}",
                )

        Thread(target=worker, daemon=True).start()
        return self.get_operation(host_id)
