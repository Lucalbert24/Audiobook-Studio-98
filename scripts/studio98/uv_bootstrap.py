"""Self-contained pinned ARM64 `uv` bootstrap for Audiobook Studio 98.

Does not rely on Homebrew, Xcode Command Line Tools, user shell PATH, global Python,
or `pip` being installed in target virtual environments.

Resolution order:
  1. Bundled verified app/backend binary (`Contents/Resources/uv/uv` or `vendor/uv/uv`)
  2. Previously provisioned managed binary (`$STUDIO98_HOME/runtime/native/bin/uv`)
  3. Resumable HTTPS download + SHA-256 verification into `$STUDIO98_HOME/runtime/native/bin/uv`
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import platform
import re
import ssl
import subprocess
import tarfile
import tempfile
import time
from typing import Callable
from urllib.request import Request, urlopen

UV_VERSION = "0.13.16"
UV_ARCHIVE_NAME = "uv-aarch64-apple-darwin.tar.gz"
UV_URL = f"https://github.com/astral-sh/uv/releases/download/{UV_VERSION}/{UV_ARCHIVE_NAME}"
UV_SHA256 = "6705a3fdf9d789910aeb02bcd0b5aa865c62e7a524c5ef997599f263d98ec94c"

_BLOCK = 256 * 1024


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_BLOCK):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_uv_binary(path: Path) -> bool:
    if not path.is_file() or not os.access(path, os.X_OK):
        return False
    try:
        proc = subprocess.run(
            [str(path), "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        parts = (proc.stdout or "").strip().split()
        return proc.returncode == 0 and len(parts) >= 2 and parts[0] == "uv" and parts[1] == UV_VERSION
    except (OSError, subprocess.SubprocessError):
        return False


def bundled_uv_candidates() -> list[Path]:
    """Return candidate paths for a bundled/shipped ARM64 uv binary (no user PATH lookup)."""
    root = Path(__file__).resolve().parents[2]
    candidates = [
        root / "vendor" / "uv" / "uv",
        root.parent / "uv" / "uv",
    ]
    env_override = os.environ.get("STUDIO98_UV_BIN", "").strip()
    if env_override:
        candidates.insert(0, Path(env_override))
    return candidates


def managed_uv_path(home: Path | None = None) -> Path:
    from studio98.runtime import studio_home

    base = Path(home) if home is not None else studio_home()
    return base / "runtime" / "native" / "bin" / "uv"


def _ca_file(home: Path) -> str | None:
    for candidate in (
        home / "runtime" / "native" / "ssl" / "cacert.pem",
        Path("/etc/ssl/cert.pem"),
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def _download_resumable_verified(
    url: str,
    dest: Path,
    *,
    expected_sha256: str,
    home: Path,
    on_progress: Callable[[str, float | None], None] | None = None,
    max_attempts: int = 4,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    tls = ssl.create_default_context(cafile=_ca_file(home))
    last_err: Exception | None = None

    for attempt in range(1, max_attempts + 1):
        received = part.stat().st_size if part.is_file() else 0
        try:
            headers = {"Accept-Encoding": "identity"}
            if received > 0:
                headers["Range"] = f"bytes={received}-"
            with urlopen(Request(url, headers=headers), timeout=45, context=tls) as resp:
                status = getattr(resp, "status", 200)
                if status == 206:
                    cr = resp.headers.get("Content-Range", "")
                    m = re.fullmatch(fr"bytes {received}-\d+/(\d+|\*)", cr)
                    if not m:
                        part.unlink(missing_ok=True)
                        received = 0
                        raise OSError("Unexpected HTTP Content-Range while downloading uv.")
                    total = int(m.group(1)) if m.group(1).isdigit() else None
                elif status == 200:
                    received = 0
                    cl = resp.headers.get("Content-Length")
                    total = int(cl) if cl and cl.isdigit() else None
                else:
                    raise OSError(f"Unexpected HTTP status {status} while downloading uv.")

                mode = "ab" if (status == 206 and received > 0) else "wb"
                with part.open(mode) as stream:
                    while chunk := resp.read(_BLOCK):
                        stream.write(chunk)
                        received += len(chunk)
                        if on_progress and total:
                            on_progress(
                                f"Downloading pinned uv {UV_VERSION} ({received / (1024**2):.1f}/{total / (1024**2):.1f} MiB)",
                                min(1.0, received / total),
                            )

            actual = _sha256_file(part)
            if actual != expected_sha256:
                part.unlink(missing_ok=True)
                raise ValueError(
                    f"SHA-256 mismatch for {UV_ARCHIVE_NAME}: expected {expected_sha256}, got {actual}"
                )
            part.replace(dest)
            return
        except Exception as exc:
            last_err = exc
            if attempt < max_attempts:
                if on_progress:
                    on_progress(f"Retrying uv download ({attempt + 1}/{max_attempts})…", None)
                time.sleep(min(4.0, float(attempt)))
    raise RuntimeError(f"Failed to download verified uv {UV_VERSION}: {last_err}") from last_err


def ensure_uv(
    *,
    home: Path | None = None,
    on_progress: Callable[[str, float | None], None] | None = None,
    downloader: Callable[..., None] = _download_resumable_verified,
) -> Path:
    """Return path to a validated pinned ARM64 `uv` binary without relying on user PATH."""
    from studio98.runtime import studio_home

    base_home = Path(home) if home is not None else studio_home()

    # 1. Bundled/shipped binary (preferred)
    for cand in bundled_uv_candidates():
        if _verify_uv_binary(cand):
            return cand

    # 2. Previously provisioned managed binary
    target = managed_uv_path(base_home)
    if _verify_uv_binary(target):
        return target

    if platform.machine() != "arm64":
        raise RuntimeError(f"Pinned uv bootstrap supports Apple Silicon (arm64); detected {platform.machine()}.")

    # 3. Auto-provision pinned ARM64 uv with SHA-256 verification and resume
    cache_dir = base_home / "runtime" / ".cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    archive = cache_dir / UV_ARCHIVE_NAME
    if not (archive.is_file() and _sha256_file(archive) == UV_SHA256):
        if on_progress:
            on_progress(f"Downloading pinned uv {UV_VERSION}…", 0.0)
        downloader(
            UV_URL,
            archive,
            expected_sha256=UV_SHA256,
            home=base_home,
            on_progress=on_progress,
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="studio98_uv_") as tmp:
        with tarfile.open(archive, "r:gz") as tf:
            member = next((m for m in tf.getmembers() if m.isfile() and Path(m.name).name == "uv"), None)
            if member is None:
                raise RuntimeError(f"uv binary not found inside {UV_ARCHIVE_NAME}")
            extracted = Path(tmp) / "uv"
            with tf.extractfile(member) as src, extracted.open("wb") as dst:
                dst.write(src.read())
            extracted.chmod(0o755)
            pending = target.with_suffix(".tmp")
            pending.write_bytes(extracted.read_bytes())
            pending.chmod(0o755)
            pending.replace(target)

    if not _verify_uv_binary(target):
        raise RuntimeError(f"Installed uv binary failed verification: {target}")
    if on_progress:
        on_progress(f"Verified pinned uv {UV_VERSION}.", 1.0)
    return target
