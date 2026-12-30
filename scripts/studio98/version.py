"""Single authoritative release version and cross-component compatibility checks."""
from __future__ import annotations

import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
_VERSION_FILE = ROOT / "VERSION"

RELEASE_VERSION = (
    _VERSION_FILE.read_text(encoding="utf-8").strip()
    if _VERSION_FILE.is_file()
    else "1.0.0-beta.3"
)
SHORT_VERSION = "1.0.0"
BUNDLE_VERSION_PREFIX = "98.19"
PROTOCOL_VERSION = 19
ENGINE_ID = "voxtral-tts-mlx"

LEGACY_REPO_MARKERS = ("Audiobook-Studio-98-Public",)
_DEV_CHECKOUT_RE = re.compile(r"(?:^|/)(?:Projects|Developer|Repos|git|src)/Audiobook-Studio-98(?:/|$)")


def release_descriptor() -> dict:
    """Single canonical release/protocol descriptor without altering frozen job fingerprints."""
    return {
        "version": RELEASE_VERSION,
        "shortVersion": SHORT_VERSION,
        "buildPrefix": BUNDLE_VERSION_PREFIX,
        "buildId": build_identifier(),
        "protocolVersion": PROTOCOL_VERSION,
        "engine": ENGINE_ID,
    }


def build_identifier() -> str:
    env_build = os.environ.get("STUDIO98_BUILD_ID", "").strip()
    if env_build:
        return env_build
    manifest = ROOT / "release-manifest.json"
    if manifest.is_file():
        try:
            import json
            data = json.loads(manifest.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("build"):
                return str(data["build"])
        except (OSError, ValueError):
            pass
    return f"{BUNDLE_VERSION_PREFIX}.dev"


def is_legacy_repo_path(path: str | None) -> bool:
    if not path:
        return False
    return any(marker in path for marker in LEGACY_REPO_MARKERS)


def is_unmanaged_dev_path(path: str | None) -> bool:
    if not path:
        return False
    if "/backends/" in path or "/backend/" in path:
        return False
    return bool(_DEV_CHECKOUT_RE.search(path))


def evaluate_backend_compatibility(
    reported_version: str | None,
    *,
    backend_path: str | None = None,
    capabilities: dict | None = None,
) -> dict:
    """Validate compatibility between controller/UI and a target local or remote backend."""
    caps = capabilities if isinstance(capabilities, dict) else {}
    version = str(reported_version or "").strip()

    if is_legacy_repo_path(backend_path):
        return {
            "compatible": False,
            "updateRequired": True,
            "legacyRepo": True,
            "unmanagedPath": True,
            "code": "legacy_repository",
            "reason": (
                f"Configured path '{backend_path}' points to an obsolete repository. "
                f"Deploy the managed {RELEASE_VERSION} backend package."
            ),
        }

    if is_unmanaged_dev_path(backend_path):
        return {
            "compatible": False,
            "updateRequired": True,
            "legacyRepo": False,
            "unmanagedPath": True,
            "code": "unmanaged_checkout",
            "reason": (
                f"Remote host points to a development checkout ('{backend_path}') rather than "
                f"a managed versioned backend directory. Deploy {RELEASE_VERSION} to continue."
            ),
        }

    if not (caps.get("narrators") and caps.get("narratorPreview")):
        return {
            "compatible": False,
            "updateRequired": True,
            "legacyRepo": False,
            "unmanagedPath": False,
            "code": "missing_capabilities",
            "reason": (
                f"Remote backend {version or 'unknown'} is missing required narrator and preview "
                f"capabilities. Update the backend to {RELEASE_VERSION}."
            ),
        }

    proto = caps.get("protocolVersion")
    if version != RELEASE_VERSION or (proto is not None and int(proto) < PROTOCOL_VERSION):
        return {
            "compatible": False,
            "updateRequired": True,
            "legacyRepo": False,
            "unmanagedPath": False,
            "code": "version_mismatch",
            "reason": (
                f"Backend version {version or 'unknown'} does not match application version "
                f"{RELEASE_VERSION}. Update the remote backend package."
            ),
        }

    return {
        "compatible": True,
        "updateRequired": False,
        "legacyRepo": False,
        "unmanagedPath": False,
        "code": "ok",
        "reason": f"Compatible with Audiobook Studio 98 {RELEASE_VERSION}.",
    }
