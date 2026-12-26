"""Single authoritative multi-host registry and explicit 12-state host lifecycle."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import time

from studio98.runtime import HOME
from studio98.text import atomic_json
from studio98.version import RELEASE_VERSION

SCHEMA_VERSION = 2
HOSTS_FILE = HOME / "hosts.json"
CONFIG_FILE = HOME / "config.json"
SSH_ALIAS = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,254}")

# Canonical 12-state host lifecycle (Section 7)
HOST_STATES = (
    "not_configured",
    "connecting",
    "installation_required",
    "installing",
    "downloading_models",
    "validating",
    "qualification_required",
    "qualifying",
    "ready",
    "offline",
    "update_required",
    "failed",
)

HOST_STATE_LABELS = {
    "not_configured": "Not configured",
    "connecting": "Connecting",
    "installation_required": "Installation required",
    "installing": "Installing",
    "downloading_models": "Downloading models",
    "validating": "Validating",
    "qualification_required": "Qualification required",
    "qualifying": "Qualifying",
    "ready": "Ready",
    "offline": "Offline",
    "update_required": "Update required",
    "failed": "Failed",
}


def current_home() -> Path:
    env = os.environ.get("STUDIO98_HOME", "").strip()
    return Path(env) if env else HOME


def default_managed_backend_path(remote_home: str | None = None, version: str = RELEASE_VERSION) -> str:
    base = (remote_home or "~/Library/Application Support/Studio98 Public").rstrip("/")
    return f"{base}/backends/{version}"


def default_registry() -> dict:
    return {
        "schemaVersion": SCHEMA_VERSION,
        "selectedHostId": "local",
        "localConfigured": False,
        "localQuantization": "6bit",
        "remoteHosts": [],
    }


def _normalize_remote_entry(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    sh = str(item.get("sshHost") or "").strip()
    bp = str(item.get("backendPath") or item.get("remoteRepo") or item.get("backendRepoPath") or "").strip()
    if not sh:
        return None
    if not bp:
        bp = default_managed_backend_path(item.get("remoteHome"))
    hid = str(item.get("id") or f"remote:{sh}").strip()
    if not hid.startswith("remote:"):
        hid = f"remote:{hid}"
    label = str(item.get("label") or "").strip() or f"Remote Mac ({sh})"
    ssh_user = str(item.get("sshUser") or "").strip() or None
    ssh_port_raw = item.get("sshPort")
    try:
        ssh_port = int(ssh_port_raw) if ssh_port_raw not in (None, "", 0) else None
    except (TypeError, ValueError):
        ssh_port = None
    last_state = str(item.get("lastState") or "").strip()
    if last_state not in HOST_STATES:
        last_state = None
    return {
        "id": hid,
        "label": label,
        "sshHost": sh,
        "sshUser": ssh_user,
        "sshPort": ssh_port,
        "sshAlias": str(item.get("sshAlias") or sh).strip(),
        "backendPath": bp,
        "remoteRepo": bp,  # Backward-compatible read/write alias for existing callers
        "remoteHome": str(item.get("remoteHome") or "").strip() or None,
        "sshConfigPath": str(item.get("sshConfigPath") or "").strip() or None,
        "hostKeyFingerprint": str(item.get("hostKeyFingerprint") or "").strip() or None,
        "lastState": last_state,
        "lastError": str(item.get("lastError") or "").strip() or None,
        "lastVersion": str(item.get("lastVersion") or "").strip() or None,
        "updatedAt": float(item.get("updatedAt") or time.time()),
    }


def _seed_from_legacy_config(config_path: Path) -> tuple[dict, bool]:
    reg = default_registry()
    if not config_path.is_file():
        return reg, False
    try:
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return reg, False
    if not isinstance(cfg, dict):
        return reg, False

    migrated = False
    ssh_host = str(cfg.get("sshHost") or cfg.get("remoteAddress") or "").strip()
    repo = str(cfg.get("backendRepoPath") or "").strip()
    ssh_cfg = cfg.get("sshConfigPath")
    if ssh_host:
        entry = _normalize_remote_entry({
            "id": f"remote:{ssh_host}",
            "label": f"Remote Mac ({ssh_host})",
            "sshHost": ssh_host,
            "sshUser": cfg.get("remoteUser"),
            "sshPort": cfg.get("remotePort"),
            "backendPath": repo or default_managed_backend_path(),
            "sshConfigPath": ssh_cfg or None,
        })
        if entry:
            reg["remoteHosts"].append(entry)
            reg["selectedHostId"] = str(cfg.get("selectedHostId") or entry["id"])
            migrated = True

    if isinstance(cfg.get("hosts"), list):
        seen = {h["id"] for h in reg["remoteHosts"]}
        for raw in cfg["hosts"]:
            entry = _normalize_remote_entry(raw)
            if not entry or entry["id"] in seen:
                continue
            seen.add(entry["id"])
            reg["remoteHosts"].append(entry)
            migrated = True
        if cfg.get("selectedHostId"):
            reg["selectedHostId"] = str(cfg["selectedHostId"])

    return reg, migrated


def _clean_obsolete_legacy_files(config_path: Path) -> None:
    """Strip obsolete host fields from legacy config.json and remove obsolete remote.ready."""
    if config_path.is_file():
        try:
            cfg = json.loads(config_path.read_text(encoding="utf-8"))
            if isinstance(cfg, dict):
                obsolete_keys = {
                    "sshHost", "backendRepoPath", "sshConfigPath",
                    "remoteAddress", "remoteUser", "remotePort", "hosts", "selectedHostId",
                }
                if obsolete_keys & set(cfg.keys()):
                    cleaned = {"desktopPath": str(cfg.get("desktopPath") or "~/Desktop")}
                    atomic_json(config_path, cleaned)
        except (OSError, ValueError):
            pass
    remote_ready = config_path.parent / "runtime" / "remote.ready"
    try:
        remote_ready.unlink(missing_ok=True)
    except OSError:
        pass


def load_registry(hosts_path: Path | None = None, config_path: Path | None = None) -> dict:
    base = current_home()
    hpath = Path(hosts_path) if hosts_path is not None else (base / "hosts.json")
    cpath = Path(config_path) if config_path is not None else (hpath.parent / "config.json")

    if hpath.is_file():
        try:
            data = json.loads(hpath.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("remoteHosts"), list):
                remotes = []
                seen = set()
                for raw in data["remoteHosts"]:
                    entry = _normalize_remote_entry(raw)
                    if entry and entry["id"] not in seen:
                        seen.add(entry["id"])
                        remotes.append(entry)
                selected = str(data.get("selectedHostId") or "local")
                valid_ids = {"local"} | {h["id"] for h in remotes}
                if selected not in valid_ids:
                    selected = "local"
                local_quant = str(data.get("localQuantization") or "6bit").strip()
                if local_quant not in {"6bit", "4bit"}:
                    local_quant = "6bit"
                return {
                    "schemaVersion": SCHEMA_VERSION,
                    "selectedHostId": selected,
                    "localConfigured": bool(data.get("localConfigured", False)),
                    "localQuantization": local_quant,
                    "remoteHosts": remotes,
                }
        except (OSError, ValueError):
            pass

    seeded, had_legacy = _seed_from_legacy_config(cpath)
    if had_legacy:
        try:
            save_registry(seeded, hpath)
            _clean_obsolete_legacy_files(cpath)
        except OSError:
            pass
    return seeded


def save_registry(registry: dict, hosts_path: Path | None = None) -> dict:
    base = current_home()
    hpath = Path(hosts_path) if hosts_path is not None else (base / "hosts.json")
    hpath.parent.mkdir(mode=0o700, parents=True, exist_ok=True)

    remotes = []
    seen = set()
    for raw in registry.get("remoteHosts", []):
        entry = _normalize_remote_entry(raw)
        if entry and entry["id"] not in seen:
            seen.add(entry["id"])
            remotes.append(entry)

    selected = str(registry.get("selectedHostId") or "local")
    valid_ids = {"local"} | {h["id"] for h in remotes}
    if selected not in valid_ids:
        selected = "local"

    local_quant = str(registry.get("localQuantization") or "6bit").strip()
    if local_quant not in {"6bit", "4bit"}:
        local_quant = "6bit"
    clean = {
        "schemaVersion": SCHEMA_VERSION,
        "selectedHostId": selected,
        "localConfigured": bool(registry.get("localConfigured", False)),
        "localQuantization": local_quant,
        "remoteHosts": remotes,
    }
    atomic_json(hpath, clean)
    return clean


def get_local_quantization(hosts_path: Path | None = None) -> str:
    reg = load_registry(hosts_path)
    q = str(reg.get("localQuantization") or "6bit").strip()
    return q if q in {"6bit", "4bit"} else "6bit"


def set_local_quantization(quantization: str, hosts_path: Path | None = None) -> dict:
    if quantization not in {"6bit", "4bit"}:
        raise ValueError("Quantization must be '6bit' or '4bit'.")
    reg = load_registry(hosts_path)
    reg["localQuantization"] = quantization
    return save_registry(reg, hosts_path)


def validate_remote_host(
    ssh_host: str,
    remote_repo: str = "",
    label: str = "",
    ssh_config_path: str | None = None,
    *,
    backend_path: str = "",
    ssh_user: str | None = None,
    ssh_port: int | str | None = None,
    host_key_fingerprint: str | None = None,
    remote_home: str | None = None,
) -> dict:
    sh = str(ssh_host or "").strip()
    if "@" in sh and not ssh_user:
        user_part, host_part = sh.split("@", 1)
        ssh_user = user_part.strip() or None
        sh = host_part.strip()
    if not sh or not SSH_ALIAS.fullmatch(sh):
        raise ValueError("Provide a valid SSH host alias, hostname, or IP address.")
    bp = str(backend_path or remote_repo or "").strip()
    if not bp:
        bp = default_managed_backend_path(remote_home)
    if any(ord(c) < 32 for c in bp):
        raise ValueError("Invalid remote backend directory path.")
    if ssh_config_path is not None and (not isinstance(ssh_config_path, str) or any(ord(c) < 32 for c in ssh_config_path)):
        raise ValueError("Invalid SSH config path.")
    entry = _normalize_remote_entry({
        "id": f"remote:{sh}",
        "label": str(label or "").strip() or f"Remote Mac ({sh})",
        "sshHost": sh,
        "sshUser": ssh_user,
        "sshPort": ssh_port,
        "backendPath": bp,
        "remoteHome": remote_home,
        "sshConfigPath": ssh_config_path or None,
        "hostKeyFingerprint": host_key_fingerprint,
    })
    assert entry is not None
    return entry


def build_host_lifecycle(
    state: str,
    *,
    explanation: str,
    action: str = "none",
    action_label: str = "",
    can_retry: bool = False,
    diagnostics: dict | None = None,
    operation: dict | None = None,
    inspection: dict | None = None,
) -> dict:
    if state not in HOST_STATES:
        raise ValueError(f"Unknown host lifecycle state: {state}")
    return {
        "state": state,
        "stateLabel": HOST_STATE_LABELS[state],
        "explanation": explanation,
        "nextStep": {
            "action": action,
            "label": action_label,
        },
        "canRetry": bool(can_retry),
        "readyForConversion": state == "ready",
        "operation": operation,
        "inspection": inspection,
        "diagnostics": diagnostics or {},
    }
