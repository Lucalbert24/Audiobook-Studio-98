"""Intelligent local and remote host inspection, SSH trust pinning, and resumable provisioning."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import platform
import re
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


def inspect_local_environment(
    home: Path | None = None,
    root: Path = ROOT,
    *,
    deep_verify: bool = False,
    models_manifest_override: str | Path | None = None,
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
    models_ready = all(m["ready"] for m in models_report)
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
    qual_tier = str(qual.get("quantizationTier") or "6bit") if qual else None
    qual_matches_hw = bool(qual and (qual.get("ramGb") == ram_gb or qual_tier == "4bit"))
    if qual_matches_hw and qual_tier == selected_quant:
        qualified = bool(qual.get("passed"))
        low_memory_profile = bool(qual.get("lowMemoryProfile"))
        quantization_tier = qual_tier or selected_quant
        active_model_repo = str(qual.get("modelRepo") or selected_repo)
        active_model_rev = str(qual.get("modelRevision") or selected_rev)
        if not qualified:
            failed_stage = qual.get("failedStage")
            failure_telemetry = qual.get("failureTelemetry")
            qualification_failed_reason = str(qual.get("reason") or "Hardware qualification did not pass.")
    elif selected_quant == "4bit" and lowmem_4bit_ready and deps_and_models_ready:
        qualification_required = True
        if qual and not qual.get("passed"):
            failure_telemetry = qual.get("failureTelemetry")
            failed_stage = qual.get("failedStage")
    elif low_ram and deps_and_models_ready:
        qualification_required = True
    elif deps_and_models_ready and not local_ready_marker:
        # Fresh 16 GB+ install after dependencies/models are verified, before qualification has run.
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

    return {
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
expected_version="${2:-1.0.0-beta.1}"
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
            "setup", "studio", "remote-deploy", "provision.py", "sample.py",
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
            if op and not op.get("active"):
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

        with self._lock:
            existing = self._ops.get(host_id)
            if existing and existing.get("active"):
                return {**existing, "logs": list(existing.get("logs", []))}
            self._ops[host_id] = {
                "hostId": host_id,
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
        self._append_setup_log(
            f"start_local_provision low_memory_4bit={low_memory_4bit} repair={repair} quant={target_quant} rev={target_rev}"
        )

        def worker():
            home = self._effective_home()
            env = {k: v for k, v in os.environ.items() if k not in {"HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"}}
            env["STUDIO98_HOME"] = str(home)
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
                    self._update_op(
                        host_id,
                        active=False,
                        state="installation_required",
                        phase="cancelled",
                        message="Setup paused. Partial downloads were saved — click Resume Setup to continue.",
                        finishedAt=time.time(),
                    )
                    return
                if rc == 20:
                    qual = load_qualification(home / "qualification.json") or {}
                    err_msg = qual.get("reason") or "Hardware qualification failed under Studio memory limits."
                    self._update_op(
                        host_id,
                        active=False,
                        state="failed",
                        subState="qualification_failed",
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
                    last_logs = (self.get_operation(host_id) or {}).get("logs", [])
                    err_msg = last_logs[-1] if last_logs else f"Installer exited with code {rc}."
                    self._update_op(
                        host_id,
                        active=False,
                        state="failed",
                        phase="failed",
                        error=err_msg,
                        message=err_msg,
                        finishedAt=time.time(),
                    )
                    return

                if low_memory_4bit:
                    verify_4bit = inspect_local_environment(home=home, root=self.root)
                    if not verify_4bit["summary"]["lowMemory4BitReady"]:
                        msg = "Low-Memory 4-bit model download did not pass SHA-256 verification. Retry to resume download."
                        self._append_setup_log(f"ERROR: {msg}")
                        self._update_op(
                            host_id,
                            active=False,
                            state="failed",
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
                        self._update_op(
                            host_id,
                            active=False,
                            state="ready",
                            phase="completed",
                            progress=1.0,
                            message=res.get("reason") or "Low-Memory 4-bit qualification passed.",
                            qualification=res,
                            finishedAt=time.time(),
                        )
                    else:
                        reason = res.get("reason") or "Low-Memory 4-bit qualification failed."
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

        with self._lock:
            existing = self._ops.get(host_id)
            if existing and existing.get("active"):
                return {**existing, "logs": list(existing.get("logs", []))}
            self._ops[host_id] = {
                "hostId": host_id,
                "active": True,
                "cancelling": False,
                "state": "connecting",
                "phase": "connecting",
                "message": f"Connecting to {host_entry.get('label') or ssh_host}…",
                "progress": 0.05,
                "error": None,
                "startedAt": time.time(),
                "logs": [f"Connecting over OpenSSH to {ssh_host}…"],
            }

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

        def remote_env_prefix() -> str:
            exports = []
            if remote_home:
                exports.append(f"STUDIO98_HOME={shlex.quote(remote_home)}")
            if remote_env_overrides:
                for k, v in remote_env_overrides.items():
                    if v is not None and re.fullmatch(r"[A-Z0-9_]+", str(k)):
                        exports.append(f"{k}={shlex.quote(str(v))}")
            return ("export " + " ".join(exports) + " && ") if exports else ""

        def worker():
            try:
                # 1. Deploy versioned managed backend tarball atomically
                self._update_op(
                    host_id,
                    state="installing",
                    phase="installing",
                    progress=0.1,
                    message=f"Deploying managed Studio 98 {RELEASE_VERSION} backend package…",
                    log_line=f"Packaging and deploying {RELEASE_VERSION} backend archive…",
                )
                tgz_bytes, tgz_sha = build_backend_archive(self.root)
                deploy_script = (self.root / "installer/remote-deploy").read_text(encoding="utf-8")
                deploy_remote_cmd = (
                    remote_env_prefix()
                    + f"/bin/bash -c {shlex.quote(deploy_script)} studio98 {shlex.quote(tgz_sha)}"
                )
                deploy_proc = subprocess.run(
                    [*ssh_base_cmd(), deploy_remote_cmd],
                    input=tgz_bytes,
                    capture_output=True,
                    timeout=180,
                )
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

                # 2. Run idempotent/resumable remote setup
                repair_flag = " --repair" if repair else ""
                setup_remote_cmd = (
                    remote_env_prefix()
                    + f"cd -- {shlex.quote(deployed_path)} && ./installer/setup local --accept-licenses{repair_flag}"
                )
                proc = subprocess.Popen(
                    [*ssh_base_cmd(), setup_remote_cmd],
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
                    self._update_op(
                        host_id,
                        active=False,
                        state="installation_required",
                        phase="cancelled",
                        message="Remote provisioning paused. Completed downloads remain cached on the remote Mac.",
                        deployedPath=deployed_path,
                        finishedAt=time.time(),
                    )
                    if on_deployed:
                        on_deployed(deployed_path, "installation_required", None)
                    return
                if rc != 0:
                    last_logs = (self.get_operation(host_id) or {}).get("logs", [])
                    err_msg = last_logs[-1] if last_logs else f"Remote setup exited with status {rc}."
                    raise RuntimeError(err_msg)

                # 3. Validate remote RPC health & version compatibility
                self._update_op(
                    host_id,
                    state="validating",
                    phase="validating",
                    progress=0.95,
                    message="Validating remote backend version and Voxtral readiness…",
                    log_line="Validating remote RPC health…",
                )
                health_cmd = (
                    remote_env_prefix()
                    + f"cd -- {shlex.quote(deployed_path)} && printf '%s\\n' '{{\"op\":\"health\"}}' | ./installer/studio rpc"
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
                if health.get("version") != RELEASE_VERSION or health.get("engine") != "voxtral-tts-mlx":
                    raise RuntimeError(
                        f"Remote backend version mismatch after deploy (got {health.get('version')}, expected {RELEASE_VERSION})."
                    )

                if on_deployed:
                    on_deployed(deployed_path, "ready", RELEASE_VERSION)
                self._update_op(
                    host_id,
                    active=False,
                    state="ready",
                    phase="completed",
                    progress=1.0,
                    deployedPath=deployed_path,
                    message=f"{host_entry.get('label') or ssh_host} is provisioned and Ready ({RELEASE_VERSION}).",
                    finishedAt=time.time(),
                    log_line=f"Remote host verified Ready at {deployed_path}.",
                )
            except Exception as exc:
                with self._lock:
                    self._procs.pop(host_id, None)
                if on_deployed:
                    try:
                        on_deployed(None, "failed", str(exc))
                    except Exception:
                        pass
                self._update_op(
                    host_id,
                    active=False,
                    state="failed",
                    phase="failed",
                    error=str(exc),
                    message=str(exc),
                    finishedAt=time.time(),
                    log_line=f"Error: {exc}",
                )

        Thread(target=worker, daemon=True).start()
        return self.get_operation(host_id)
