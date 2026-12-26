"""Lightweight application controller and multi-host job router.

Separates application startup, host lifecycle, and installation orchestration from
the heavy Voxtral/ASR inference runtime. Only a verified local Desktop M4B receipt
completes a job.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import tempfile
from threading import Event, Lock, Thread
import time

from studio98.cli import dispatch, filename, open_book_artifact, wire_reply
from studio98.hosts import (
    HOST_STATE_LABELS,
    build_host_lifecycle,
    current_home,
    default_managed_backend_path,
    load_registry,
    save_registry,
    validate_remote_host,
)
from studio98.provisioning import (
    ProvisioningManager,
    discover_ssh_hosts,
    inspect_local_environment,
    inspect_remote_host_ssh,
    pin_remote_trust,
    prepare_remote_endpoint,
    resolve_ssh_endpoint,
)
from studio98.runtime import HOME, ROOT, hardware_capabilities
from studio98.store import ID, Store, StudioError
from studio98.text import atomic_json, load_json, sha
from studio98.transport import (
    LocalSubprocessTransport,
    LocalTransport,
    RemoteError,
    SSHTransport,
    TransportError,
    deliver,
)
from studio98.version import (
    ENGINE_ID,
    PROTOCOL_VERSION,
    RELEASE_VERSION,
    build_identifier,
    evaluate_backend_compatibility,
)


class Broker:
    def __init__(
        self,
        transport,
        desktop,
        cache,
        retention_days=None,
        *,
        transports=None,
        registry=None,
        hosts_path=None,
        home=None,
        provisioner: ProvisioningManager | None = None,
    ):
        self.transport = transport
        self.desktop = Path(desktop)
        self.cache = Path(cache)
        self.cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = Lock()
        self.errors = {}
        self.transfer = {}
        self.retention_days = retention_days
        self.home = Path(home) if home is not None else (Path(hosts_path).parent if hosts_path else current_home())
        self.hosts_path = Path(hosts_path) if hosts_path else (self.home / "hosts.json")
        self.registry = registry if registry is not None else load_registry(self.hosts_path)
        self.provisioner = provisioner or ProvisioningManager(root=ROOT, home=self.home)
        self._remote_inspections: dict[str, dict] = {}
        if transports is not None:
            self.transports = dict(transports)
        else:
            default_id = "remote" if isinstance(transport, SSHTransport) else "local"
            self.transports = {default_id: transport}
            self.registry["selectedHostId"] = default_id
        self.job_hosts_file = self.cache / "job_hosts.json"
        self.job_hosts = self._load_job_hosts()

    def _save_registry(self):
        self.registry = save_registry(self.registry, self.hosts_path)
        return self.registry

    def _load_job_hosts(self):
        if self.job_hosts_file.is_file():
            try:
                data = json.loads(self.job_hosts_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return {str(k): str(v) for k, v in data.items()}
            except (OSError, ValueError):
                pass
        return {}

    def _bind_job_host(self, ident, host_id):
        if isinstance(ident, str) and ID.fullmatch(ident) and self.job_hosts.get(ident) != host_id:
            self.job_hosts[ident] = host_id
            atomic_json(self.job_hosts_file, self.job_hosts)

    def _transport_for_id(self, host_id):
        if host_id in self.transports:
            return host_id, self.transports[host_id]
        if len(self.transports) == 1:
            only_id = next(iter(self.transports))
            return only_id, self.transports[only_id]
        raise RemoteError("host_unavailable", f"Processing host '{host_id}' is not configured.")

    def _host_for_job(self, ident):
        if ident in self.job_hosts and self.job_hosts[ident] in self.transports:
            return self.job_hosts[ident]
        for hid, tr in self.transports.items():
            try:
                tr.rpc({"op": "get", "jobId": ident})
                self._bind_job_host(ident, hid)
                return hid
            except (OSError, TransportError):
                continue
        selected = self.registry.get("selectedHostId", "local")
        return selected if selected in self.transports else next(iter(self.transports))

    def _remote_entry(self, host_id: str) -> dict | None:
        return next((h for h in self.registry.get("remoteHosts", []) if h["id"] == host_id), None)

    def _host_label(self, host_id):
        if host_id == "local":
            return "This Mac"
        entry = self._remote_entry(host_id)
        if entry:
            return entry.get("label") or f"Remote Mac ({entry['sshHost']})"
        tr = self.transports.get(host_id)
        if isinstance(tr, SSHTransport):
            return f"Remote Mac ({tr.host})"
        return host_id

    def local(self, ident):
        if not isinstance(ident, str) or not ID.fullmatch(ident):
            raise RemoteError("not_found", "Unknown job.")
        return self.cache / ident

    def receipt(self, job):
        stored = self.local(job["jobId"]) / "delivery.json"
        if not stored.is_file():
            return None
        result = load_json(stored)
        path = self.desktop / result["filename"]
        if path.is_symlink() or not path.is_file() or result["sha256"] != job.get("artifact", {}).get("sha256"):
            return None
        stat = path.stat()
        if [stat.st_dev, stat.st_ino, stat.st_size, stat.st_ctime_ns] != result["fileIdentity"]:
            if stat.st_size != job["artifact"]["size"] or sha(path) != result["sha256"]:
                return None
            return None
        return {**result, "path": str(path), "verified": True}

    def public(self, job, host_id=None):
        hid = host_id or self.job_hosts.get(job.get("jobId")) or self.registry.get("selectedHostId", "local")
        tr = self.transports.get(hid)
        is_remote = isinstance(tr, SSHTransport) or str(hid).startswith("remote:")
        job = {
            **job,
            "hostId": hid,
            "hostLabel": self._host_label(hid),
            "executionMode": "remote" if is_remote else "local",
        }
        if profile := job.get("profile"):
            job = {**job, "profileId": profile["id"]}
        if chapters := job.get("chapters"):
            job = {**job, "analysis": {"chapterCount": chapters}}
        if artifact := job.get("artifact"):
            job = {**job, "artifact": {**artifact, "sizeBytes": artifact["size"]}}
        if job.get("status") not in {"remote_ready", "completed_verified"}:
            return job
        local = self.receipt(job)
        if not local or job["status"] != "completed_verified":
            metrics = self.transfer.get(job["jobId"])
            return {**job, "status": "remote_ready", "deliveryError": self.errors.get(job["jobId"]),
                    **({"progress": metrics} if metrics else {})}
        artifact = job["artifact"]
        profile = job["profile"]
        delivery = {**local, "outputPath": local["path"], "completedAt": job["completedAt"],
                    "sizeBytes": artifact["size"], "durationSeconds": artifact["durationSeconds"]}
        return {**job, "delivery": delivery, "result": {
            "id": job["jobId"], "title": job["title"], "author": job["author"], "language": job["language"],
            "engine": profile["engine"], "profile": profile["name"], "chapters": artifact["chapters"],
            "durationSeconds": artifact["durationSeconds"], "completedAt": job["completedAt"],
            "outputPath": local["path"], "sha256": local["sha256"], "verified": True}}

    def _probe_local_host(self, hid: str, tr) -> dict:
        op = self.provisioner.get_operation(hid)
        hw = hardware_capabilities(home=self.home) if self.home != HOME else hardware_capabilities()
        uses_subprocess_runtime = isinstance(tr, LocalSubprocessTransport)
        inspection = inspect_local_environment(home=self.home) if uses_subprocess_runtime else None

        if uses_subprocess_runtime and inspection is not None:
            summary = inspection["summary"]
            qual_info = inspection["qualification"]
            hw_info = inspection["hardware"]
            stages_info = inspection.get("stages") or {}
            deps_ready = bool(summary.get("dependenciesReady"))
            models_ready = bool(summary.get("modelsReady"))
            runtime_ready = bool(summary.get("allComponentsReady"))
            conversion_enabled = bool(summary.get("conversionEnabled"))
        else:
            runtime_ready = bool(hw.get("localRuntimeReady"))
            deps_ready = bool(hw.get("dependenciesReady", runtime_ready))
            models_ready = bool(hw.get("modelsReady", runtime_ready))
            conversion_enabled = runtime_ready and bool(hw.get("viable", True))
            stages_info = {
                "dependencies": {"status": "installed" if deps_ready else "missing", "ready": deps_ready},
                "models": {"status": "installed" if models_ready else "missing", "ready": models_ready, "lowMemory4BitReady": bool(hw.get("lowMemory4BitReady"))},
                "qualification": {
                    "status": "passed" if hw.get("qualified") is True else ("failed" if hw.get("qualified") is False else ("required" if hw.get("qualificationRequired") else "pending")),
                    "passed": hw.get("qualified"),
                    "required": bool(hw.get("qualificationRequired")),
                    "quantizationTier": str(hw.get("quantizationTier") or "6bit"),
                },
                "samples": {"status": "available" if runtime_ready else "missing", "optional": True, "available": runtime_ready},
                "conversionEnabled": conversion_enabled,
            }
            summary = {
                "allComponentsReady": runtime_ready,
                "dependenciesReady": deps_ready,
                "modelsReady": models_ready,
                "lowMemory4BitReady": bool(hw.get("lowMemory4BitReady")),
                "conversionEnabled": conversion_enabled,
                "hasAnyComponent": runtime_ready,
                "resumable": False,
                "missingComponents": hw.get("missingModels", []),
                "reusableComponents": [],
                "downloadBytesRequired": 0,
                "diskBytesRequired": 0,
                "sufficientDisk": True,
            }
            qual_info = {
                "required": bool(hw.get("qualificationRequired")),
                "qualified": hw.get("qualified"),
                "lowMemoryProfile": bool(hw.get("lowMemoryProfile")),
                "quantizationTier": str(hw.get("quantizationTier") or "6bit"),
                "failedStage": None,
                "failureTelemetry": None,
                "failedReason": None if hw.get("viable") else hw.get("reason"),
            }
            hw_info = hw

        diagnostics = {
            "hostId": hid,
            "type": "local",
            "studioHome": str(self.home),
            "controllerVersion": RELEASE_VERSION,
            "buildId": build_identifier(),
            "hardware": hw_info,
            "stages": stages_info,
            "missingComponents": summary.get("missingComponents", []),
            "reusableComponents": summary.get("reusableComponents", []),
            **({"failedStage": qual_info.get("failedStage")} if qual_info.get("failedStage") else {}),
            **({"failureTelemetry": qual_info.get("failureTelemetry")} if qual_info.get("failureTelemetry") else {}),
        }
        extra_meta = {
            "stages": stages_info,
            "selectedQuantization": summary.get("selectedQuantization") or self.registry.get("localQuantization") or "6bit",
            "quantizationTier": qual_info.get("quantizationTier") or summary.get("selectedQuantization") or "6bit",
            "executionProfile": qual_info.get("executionProfile") or ("low-memory" if (hw_info.get("ramGb") and hw_info.get("ramGb") < 12.0) else "standard"),
            "modelRepo": qual_info.get("modelRepo") or summary.get("selectedModelRepo"),
            "modelRevision": qual_info.get("modelRevision") or summary.get("selectedModelRevision"),
            "lowMemory4BitReady": bool(summary.get("lowMemory4BitReady")),
            "controllerBuildId": build_identifier(),
            **({"failureTelemetry": qual_info.get("failureTelemetry")} if qual_info.get("failureTelemetry") else {}),
        }

        # 1. Active background setup / download / validation / qualification
        if op and op.get("active"):
            live_state = op.get("state") or "installing"
            lifecycle = build_host_lifecycle(
                live_state,
                explanation=op.get("message") or f"{HOST_STATE_LABELS.get(live_state, 'Preparing')} on this Mac…",
                action="cancel_provision",
                action_label="Pause Setup",
                can_retry=False,
                diagnostics={**diagnostics, "operation": op},
                operation=op,
                inspection=inspection,
            )
            return {
                "id": hid,
                "type": "local",
                "label": self._host_label(hid),
                "connected": False,
                "compatible": True,
                "legacyBackend": False,
                "compatibilityError": None,
                "viable": False,
                "reason": lifecycle["explanation"],
                "version": RELEASE_VERSION,
                "hardware": hw,
                **lifecycle,
            }

        # 2. Failed last operation (distinguish qualification failure from dependency/model install failure)
        if op and op.get("state") == "failed" and not conversion_enabled:
            is_qual_fail = op.get("subState") == "qualification_failed" or (deps_ready and models_ready)
            err_msg = op.get("error") or op.get("message") or "Local setup failed."
            lifecycle = build_host_lifecycle(
                "failed",
                explanation=err_msg,
                action="qualify_local" if is_qual_fail else "install_local",
                action_label="Retry Qualification" if is_qual_fail else ("Resume Local Setup" if summary.get("resumable") else "Retry Local Setup"),
                can_retry=True,
                diagnostics={
                    **diagnostics,
                    "lastError": err_msg,
                    "operation": op,
                    **({"failureTelemetry": op.get("failureTelemetry")} if op.get("failureTelemetry") else {}),
                },
                operation=op,
                inspection=inspection,
            )
            return {
                "id": hid,
                "type": "local",
                "label": self._host_label(hid),
                "connected": is_qual_fail,
                "compatible": True,
                "legacyBackend": False,
                "compatibilityError": None,
                "viable": False,
                "reason": err_msg,
                "version": RELEASE_VERSION,
                "hardware": hw,
                **({"subState": "qualification_failed"} if is_qual_fail else {}),
                **extra_meta,
                **lifecycle,
            }

        # 3.Unsupported Apple Silicon check
        if not hw.get("appleSilicon", True):
            reason = hw.get("reason") or "Local Voxtral synthesis requires an Apple Silicon Mac."
            lifecycle = build_host_lifecycle(
                "failed",
                explanation=reason,
                action="add_remote",
                action_label="Add Remote Mac",
                can_retry=False,
                diagnostics=diagnostics,
                inspection=inspection,
            )
            return {
                "id": hid, "type": "local", "label": self._host_label(hid),
                "connected": False, "compatible": True, "legacyBackend": False, "compatibilityError": None,
                "viable": False, "reason": reason, "version": RELEASE_VERSION, "hardware": hw, **extra_meta, **lifecycle,
            }

        # 4. Dependencies or models not yet installed
        if not (deps_ready and models_ready):
            has_remotes = len(self.registry.get("remoteHosts", [])) > 0
            selected_is_local = self.registry.get("selectedHostId", "local") == "local"
            not_configured_yet = (
                not self.registry.get("localConfigured")
                and not summary.get("hasAnyComponent")
                and has_remotes
                and not selected_is_local
            )
            if not_configured_yet:
                state = "not_configured"
                explanation = "Local processing has not been set up on this Mac. You can prepare this Mac whenever you want offline narration."
                cta_label = "Set Up This Mac"
            elif summary.get("resumable"):
                state = "installation_required"
                dl_gib = summary.get("downloadBytesRequired", 0) / (1024**3)
                explanation = f"Local setup was interrupted and can be resumed ({dl_gib:.2f} GiB remaining)."
                cta_label = "Resume Local Setup"
            else:
                state = "installation_required"
                dl_gib = summary.get("downloadBytesRequired", 0) / (1024**3)
                explanation = (
                    f"Local Voxtral runtime and models are not installed yet (~{dl_gib:.2f} GiB to download)."
                    if dl_gib > 0
                    else (hw.get("reason") or "Local Voxtral runtime and verified models need to be installed.")
                )
                cta_label = "Install on This Mac"
            lifecycle = build_host_lifecycle(
                state,
                explanation=explanation,
                action="install_local",
                action_label=cta_label,
                can_retry=True,
                diagnostics=diagnostics,
                operation=op,
                inspection=inspection,
            )
            return {
                "id": hid, "type": "local", "label": self._host_label(hid),
                "connected": False, "compatible": True, "legacyBackend": False, "compatibilityError": None,
                "viable": False, "reason": explanation, "version": RELEASE_VERSION, "hardware": hw, **extra_meta, **lifecycle,
            }

        # 5. Dependencies & models installed — distinguish qualification required vs failed
        if qual_info.get("qualified") is False:
            reason = qual_info.get("failedReason") or hw.get("reason") or "Hardware qualification failed on this Mac."
            lifecycle = build_host_lifecycle(
                "failed",
                explanation=reason,
                action="qualify_local",
                action_label="Retry Qualification",
                can_retry=True,
                diagnostics=diagnostics,
                operation=op,
                inspection=inspection,
            )
            return {
                "id": hid, "type": "local", "label": self._host_label(hid),
                "connected": True, "compatible": True, "legacyBackend": False, "compatibilityError": None,
                "viable": False, "reason": reason, "version": RELEASE_VERSION, "hardware": hw,
                "subState": "qualification_failed",
                **extra_meta,
                **lifecycle,
            }

        if qual_info.get("required") or hw.get("qualificationRequired") or not conversion_enabled:
            ram_val = hw.get("ramGb", 8)
            explanation = (
                f"Dependencies and models are installed ({ram_val:.0f} GB RAM). Run guarded Hardware Qualification "
                "to verify safe sequential Voxtral + ASR execution and enable conversion."
            )
            lifecycle = build_host_lifecycle(
                "qualification_required",
                explanation=explanation,
                action="qualify_local",
                action_label="Qualify This Mac",
                can_retry=True,
                diagnostics=diagnostics,
                operation=op,
                inspection=inspection,
            )
            return {
                "id": hid, "type": "local", "label": self._host_label(hid),
                "connected": True, "compatible": True, "legacyBackend": False, "compatibilityError": None,
                "viable": False, "reason": explanation, "version": RELEASE_VERSION, "hardware": hw, **extra_meta, **lifecycle,
            }

        # 6. Verify local worker RPC responds cleanly (optional sample failure never blocks conversion!)
        try:
            answer = tr.rpc({"op": "health"})
            caps = answer.get("capabilities") if isinstance(answer.get("capabilities"), dict) else {}
            sample_stage = stages_info.get("samples") or {}
            sample_failed = sample_stage.get("status") == "failed"
            explanation = (
                f"Ready for conversion (optional voice samples failed: {sample_stage.get('error') or 'retry anytime'})."
                if sample_failed
                else (hw.get("reason") or "Local Voxtral runtime and models are verified and ready.")
            )
            lifecycle = build_host_lifecycle(
                "ready",
                explanation=explanation,
                action="none",
                action_label="Ready",
                can_retry=False,
                diagnostics={**diagnostics, "gpuStatus": answer.get("gpuStatus")},
                inspection=inspection,
            )
            return {
                "id": hid,
                "type": "local",
                "label": self._host_label(hid),
                "sshHost": None,
                "remoteRepo": None,
                "backendPath": None,
                "connected": True,
                "compatible": True,
                "legacyBackend": False,
                "compatibilityError": None,
                "viable": True,
                "reason": explanation,
                "version": answer.get("version") or RELEASE_VERSION,
                "backendBuildId": answer.get("buildId") or build_identifier(),
                "capabilities": caps,
                "hardware": hw,
                "gpuStatus": answer.get("gpuStatus"),
                **({"subState": "optional_samples_failed"} if sample_failed else {}),
                **extra_meta,
                **lifecycle,
            }
        except (OSError, TransportError) as error:
            err_str = str(error)
            lifecycle = build_host_lifecycle(
                "failed",
                explanation=f"Local runtime failed health check: {err_str}",
                action="install_local",
                action_label="Repair Local Runtime",
                can_retry=True,
                diagnostics={**diagnostics, "rpcError": err_str},
                inspection=inspection,
            )
            return {
                "id": hid, "type": "local", "label": self._host_label(hid),
                "connected": False, "compatible": False, "legacyBackend": False,
                "compatibilityError": err_str, "viable": False, "reason": err_str,
                "version": RELEASE_VERSION, "hardware": hw, **lifecycle,
            }

    def _probe_remote_host(self, hid: str, tr) -> dict:
        entry = self._remote_entry(hid) or {}
        ssh_host = entry.get("sshHost") or (tr.host if isinstance(tr, SSHTransport) else hid.removeprefix("remote:"))
        backend_path = entry.get("backendPath") or entry.get("remoteRepo") or (tr.repo if isinstance(tr, SSHTransport) else None)
        op = self.provisioner.get_operation(hid)
        cached_insp = self._remote_inspections.get(hid)

        diagnostics = {
            "hostId": hid,
            "type": "remote",
            "sshHost": ssh_host,
            "sshUser": entry.get("sshUser"),
            "sshPort": entry.get("sshPort") or 22,
            "backendPath": backend_path,
            "hostKeyFingerprint": entry.get("hostKeyFingerprint"),
            "controllerVersion": RELEASE_VERSION,
        }

        if op and op.get("active"):
            live_state = op.get("state") or "installing"
            lifecycle = build_host_lifecycle(
                live_state,
                explanation=op.get("message") or f"{HOST_STATE_LABELS.get(live_state, 'Provisioning')} {self._host_label(hid)}…",
                action="cancel_provision",
                action_label="Pause Setup",
                can_retry=False,
                diagnostics={**diagnostics, "operation": op},
                operation=op,
                inspection=cached_insp,
            )
            return {
                "id": hid, "type": "remote", "label": self._host_label(hid),
                "sshHost": ssh_host, "remoteRepo": backend_path, "backendPath": backend_path,
                "connected": False, "compatible": False, "legacyBackend": False,
                "compatibilityError": None, "viable": False, "reason": lifecycle["explanation"],
                **lifecycle,
            }

        if op and op.get("state") == "failed":
            err_msg = op.get("error") or op.get("message") or "Remote provisioning failed."
            lifecycle = build_host_lifecycle(
                "failed",
                explanation=err_msg,
                action="provision_remote",
                action_label="Resume Remote Setup",
                can_retry=True,
                diagnostics={**diagnostics, "lastError": err_msg, "operation": op},
                operation=op,
                inspection=cached_insp,
            )
            return {
                "id": hid, "type": "remote", "label": self._host_label(hid),
                "sshHost": ssh_host, "remoteRepo": backend_path, "backendPath": backend_path,
                "connected": False, "compatible": False, "legacyBackend": False,
                "compatibilityError": err_msg, "viable": False, "reason": err_msg,
                **lifecycle,
            }

        try:
            answer = tr.rpc({"op": "health"})
            caps = answer.get("capabilities") if isinstance(answer.get("capabilities"), dict) else {}
            compat = evaluate_backend_compatibility(
                answer.get("version"),
                backend_path=backend_path,
                capabilities=caps,
            )
            if not compat["compatible"]:
                lifecycle = build_host_lifecycle(
                    "update_required",
                    explanation=compat["reason"],
                    action="update_remote",
                    action_label=f"Update to {RELEASE_VERSION}",
                    can_retry=True,
                    diagnostics={**diagnostics, "remoteVersion": answer.get("version"), "compatibility": compat},
                    inspection=cached_insp,
                )
                return {
                    "id": hid, "type": "remote", "label": self._host_label(hid),
                    "sshHost": ssh_host, "remoteRepo": backend_path, "backendPath": backend_path,
                    "connected": True, "compatible": False, "legacyBackend": True,
                    "compatibilityError": compat["reason"], "viable": False, "reason": compat["reason"],
                    "version": answer.get("version"), "capabilities": caps, "gpuStatus": answer.get("gpuStatus"),
                    **lifecycle,
                }

            # If connected via real SSHTransport, verify remote runtime/models are actually provisioned
            if isinstance(tr, SSHTransport) and entry.get("lastState") == "installation_required":
                insp = inspect_remote_host_ssh(
                    ssh_host,
                    ssh_config_path=entry.get("sshConfigPath"),
                    remote_home=entry.get("remoteHome"),
                )
                self._remote_inspections[hid] = insp
                if not insp["summary"]["allComponentsReady"]:
                    explanation = "Remote Mac is reachable over SSH, but its Voxtral runtime or models need installation."
                    lifecycle = build_host_lifecycle(
                        "installation_required",
                        explanation=explanation,
                        action="provision_remote",
                        action_label="Install Remote Runtime",
                        can_retry=True,
                        diagnostics={**diagnostics, "inspection": insp["summary"]},
                        inspection=insp,
                    )
                    return {
                        "id": hid, "type": "remote", "label": self._host_label(hid),
                        "sshHost": ssh_host, "remoteRepo": backend_path, "backendPath": backend_path,
                        "connected": True, "compatible": True, "legacyBackend": False,
                        "compatibilityError": None, "viable": False, "reason": explanation,
                        "version": answer.get("version"), "capabilities": caps,
                        "hardware": insp.get("hardware"), **lifecycle,
                    }

            explanation = f"Connected to {self._host_label(hid)} ({answer.get('version', RELEASE_VERSION)})."
            lifecycle = build_host_lifecycle(
                "ready",
                explanation=explanation,
                action="none",
                action_label="Ready",
                can_retry=False,
                diagnostics={**diagnostics, "remoteVersion": answer.get("version"), "gpuStatus": answer.get("gpuStatus")},
                inspection=cached_insp,
            )
            return {
                "id": hid,
                "type": "remote",
                "label": self._host_label(hid),
                "sshHost": ssh_host,
                "remoteRepo": backend_path,
                "backendPath": backend_path,
                "connected": True,
                "compatible": True,
                "legacyBackend": False,
                "compatibilityError": None,
                "viable": True,
                "reason": explanation,
                "version": answer.get("version"),
                "capabilities": caps,
                "hardware": cached_insp.get("hardware") if cached_insp else None,
                "gpuStatus": answer.get("gpuStatus"),
                **lifecycle,
            }
        except (OSError, TransportError) as error:
            err_text = str(error)
            # Distinguish an unprovisioned reachable SSH Mac from an offline/unreachable Mac
            if isinstance(tr, SSHTransport):
                lower = err_text.lower()
                missing_backend_hints = ("no such file or directory", "not provisioned yet", "status 127", "status 1:")
                if entry.get("lastState") in {"installation_required", "update_required"} or any(h in lower for h in missing_backend_hints):
                    try:
                        insp = inspect_remote_host_ssh(
                            ssh_host,
                            ssh_config_path=entry.get("sshConfigPath"),
                            remote_home=entry.get("remoteHome"),
                            timeout=6,
                        )
                        self._remote_inspections[hid] = insp
                        if insp["summary"]["updateRequired"]:
                            st_name = "update_required"
                            expl = f"Remote Mac has an older Studio 98 installation ({', '.join(insp['otherBackends'])}). Update to {RELEASE_VERSION}."
                            act, act_lbl = "update_remote", f"Update to {RELEASE_VERSION}"
                        else:
                            st_name = "installation_required"
                            expl = "Connected over SSH. Deploy the Studio 98 backend and models on this remote Mac to begin."
                            act, act_lbl = "provision_remote", "Resume Remote Setup" if insp["summary"]["resumable"] else "Set Up Remote Mac"
                        lifecycle = build_host_lifecycle(
                            st_name,
                            explanation=expl,
                            action=act,
                            action_label=act_lbl,
                            can_retry=True,
                            diagnostics={**diagnostics, "rpcError": err_text, "inspection": insp["summary"]},
                            inspection=insp,
                        )
                        return {
                            "id": hid, "type": "remote", "label": self._host_label(hid),
                            "sshHost": ssh_host, "remoteRepo": backend_path, "backendPath": backend_path,
                            "connected": False, "compatible": False, "legacyBackend": st_name == "update_required",
                            "compatibilityError": expl, "viable": False, "reason": expl,
                            "hardware": insp.get("hardware"), **lifecycle,
                        }
                    except Exception:
                        pass

                if "permission denied" in lower or "host key verification failed" in lower:
                    expl = f"SSH authentication failed for {ssh_host}: {err_text}"
                    lifecycle = build_host_lifecycle(
                        "failed",
                        explanation=expl,
                        action="retry_host",
                        action_label="Re-authenticate SSH",
                        can_retry=True,
                        diagnostics={**diagnostics, "sshError": err_text},
                        inspection=cached_insp,
                    )
                    return {
                        "id": hid, "type": "remote", "label": self._host_label(hid),
                        "sshHost": ssh_host, "remoteRepo": backend_path, "backendPath": backend_path,
                        "connected": False, "compatible": False, "legacyBackend": False,
                        "compatibilityError": expl, "viable": False, "reason": expl, **lifecycle,
                    }

            expl = f"{self._host_label(hid)} is currently unreachable ({err_text}). You can retry or switch to another host."
            lifecycle = build_host_lifecycle(
                "offline",
                explanation=expl,
                action="retry_host",
                action_label="Retry Connection",
                can_retry=True,
                diagnostics={**diagnostics, "transportError": err_text},
                inspection=cached_insp,
            )
            return {
                "id": hid,
                "type": "remote",
                "label": self._host_label(hid),
                "sshHost": ssh_host,
                "remoteRepo": backend_path,
                "backendPath": backend_path,
                "connected": False,
                "compatible": False,
                "legacyBackend": False,
                "compatibilityError": err_text,
                "viable": False,
                "reason": expl,
                **lifecycle,
            }

    def _probe_host(self, hid, tr):
        if hid == "local" and not isinstance(tr, SSHTransport):
            return self._probe_local_host(hid, tr)
        return self._probe_remote_host(hid, tr)

    def list_hosts(self):
        items = [self._probe_host(hid, tr) for hid, tr in self.transports.items()]
        selected = self.registry.get("selectedHostId", "local")
        if selected not in self.transports:
            selected = next(iter(self.transports))
        return {
            "hosts": items,
            "selectedHostId": selected,
            "controllerVersion": RELEASE_VERSION,
            "buildId": build_identifier(),
            "protocolVersion": PROTOCOL_VERSION,
        }

    def select_host(self, host_id):
        if host_id not in self.transports:
            raise RemoteError("not_found", f"Unknown processing host '{host_id}'.")
        self.registry["selectedHostId"] = host_id
        if host_id == "local":
            self.registry["localConfigured"] = True
        self._save_registry()
        return self.list_hosts()

    def _make_ssh_transport(self, entry: dict) -> SSHTransport:
        remote_state = f"{entry['remoteHome'].rstrip('/')}/jobs" if entry.get("remoteHome") else None
        return SSHTransport(
            host=entry["sshHost"],
            repo=entry["backendPath"],
            state=remote_state,
            ssh_config=entry.get("sshConfigPath"),
        )

    def upsert_host(self, payload):
        try:
            entry = validate_remote_host(
                payload.get("sshHost", ""),
                payload.get("remoteRepo", ""),
                payload.get("label", ""),
                payload.get("sshConfigPath"),
                backend_path=payload.get("backendPath", ""),
                ssh_user=payload.get("sshUser"),
                ssh_port=payload.get("sshPort"),
                host_key_fingerprint=payload.get("hostKeyFingerprint"),
                remote_home=payload.get("remoteHome"),
            )
        except ValueError as exc:
            raise RemoteError("bad_request", str(exc)) from exc
        remote_hosts = [h for h in self.registry.get("remoteHosts", []) if h["id"] != entry["id"]]
        remote_hosts.append(entry)
        self.registry["remoteHosts"] = remote_hosts
        self.transports[entry["id"]] = self._make_ssh_transport(entry)
        if payload.get("select"):
            self.registry["selectedHostId"] = entry["id"]
        self._save_registry()
        return self.list_hosts()

    def connect_remote_host(self, payload: dict) -> dict:
        ssh_host = str(payload.get("sshHost") or "").strip()
        ssh_user = str(payload.get("sshUser") or "").strip()
        ssh_port = payload.get("sshPort") or ""
        host_key = str(payload.get("hostKey") or "").strip()
        label = str(payload.get("label") or "").strip()
        remote_home = str(payload.get("remoteHome") or "").strip() or None
        try:
            resolved = resolve_ssh_endpoint(ssh_host, ssh_user, ssh_port)
            if not host_key:
                prep = prepare_remote_endpoint(ssh_host, ssh_user, ssh_port, home=self.home)
                if not prep["alreadyTrusted"] and not payload.get("trustHostKey"):
                    return {"requiresTrust": True, **prep}
                host_key = prep["hostKey"]
            conf_path, fingerprint = pin_remote_trust(resolved, host_key, home=self.home)
            insp = inspect_remote_host_ssh(
                resolved["alias"],
                ssh_config_path=str(conf_path),
                remote_home=remote_home,
            )
        except PermissionError as exc:
            raise RemoteError("ssh_auth_failed", str(exc)) from exc
        except (ValueError, RuntimeError, OSError) as exc:
            raise RemoteError("transport_unavailable", str(exc)) from exc

        backend_path = insp.get("currentBackendPath") or default_managed_backend_path(insp.get("remoteHome"))
        initial_state = (
            "ready" if insp["summary"]["allComponentsReady"]
            else ("update_required" if insp["summary"]["updateRequired"] else "installation_required")
        )
        entry = validate_remote_host(
            resolved["alias"],
            label=label or f"Remote Mac ({resolved['alias']})",
            ssh_config_path=str(conf_path),
            backend_path=backend_path,
            ssh_user=resolved.get("user") or None,
            ssh_port=resolved.get("port"),
            host_key_fingerprint=fingerprint,
            remote_home=insp.get("remoteHome"),
        )
        entry["lastState"] = initial_state
        self._remote_inspections[entry["id"]] = insp
        self.provisioner.clear_finished_operation(entry["id"])

        remote_hosts = [h for h in self.registry.get("remoteHosts", []) if h["id"] != entry["id"]]
        remote_hosts.append(entry)
        self.registry["remoteHosts"] = remote_hosts
        self.transports[entry["id"]] = self._make_ssh_transport(entry)
        if payload.get("select", True):
            self.registry["selectedHostId"] = entry["id"]
        self._save_registry()
        return {"connectedHostId": entry["id"], "inspection": insp, **self.list_hosts()}

    def start_host_provision(self, host_id: str, *, repair: bool = False, env_overrides: dict | None = None) -> dict:
        if host_id == "local":
            self.registry["localConfigured"] = True
            self._save_registry()
            op = self.provisioner.start_local_provision(repair=repair, env_overrides=env_overrides)
            return {"operation": op, **self.list_hosts()}
        entry = self._remote_entry(host_id)
        if not entry:
            raise RemoteError("not_found", f"Unknown remote host '{host_id}'.")

        def on_deployed(deployed_path, new_state, version_or_err):
            with self.lock:
                target = self._remote_entry(host_id)
                if not target:
                    return
                if deployed_path:
                    target["backendPath"] = deployed_path
                    target["remoteRepo"] = deployed_path
                target["lastState"] = new_state
                if new_state == "ready":
                    target["lastVersion"] = version_or_err
                    target["lastError"] = None
                    self._remote_inspections.pop(host_id, None)
                elif new_state == "failed":
                    target["lastError"] = version_or_err
                self.transports[host_id] = self._make_ssh_transport(target)
                self._save_registry()

        op = self.provisioner.start_remote_provision(
            entry,
            repair=repair,
            remote_env_overrides=env_overrides,
            on_deployed=on_deployed,
        )
        return {"operation": op, **self.list_hosts()}

    def cancel_host_provision(self, host_id: str) -> dict:
        op = self.provisioner.cancel(host_id)
        return {"operation": op, **self.list_hosts()}

    def remove_host(self, host_id):
        if host_id == "local":
            raise RemoteError("bad_request", "The local host cannot be removed.")
        self.provisioner.cancel(host_id)
        self.registry["remoteHosts"] = [h for h in self.registry.get("remoteHosts", []) if h["id"] != host_id]
        self.transports.pop(host_id, None)
        self._remote_inspections.pop(host_id, None)
        if self.registry.get("selectedHostId") == host_id:
            self.registry["selectedHostId"] = "local"
        self._save_registry()
        return self.list_hosts()

    def test_host(self, host_id):
        self.provisioner.clear_finished_operation(host_id)
        _, tr = self._transport_for_id(host_id)
        return self._probe_host(host_id, tr)

    def rpc(self, request, body=None):
        op = request.get("op")
        if op == "hosts":
            return self.list_hosts()
        if op == "select-host":
            return self.select_host(request.get("hostId"))
        if op == "upsert-host":
            return self.upsert_host(request)
        if op == "remove-host":
            return self.remove_host(request.get("hostId"))
        if op == "test-host":
            return self.test_host(request.get("hostId"))
        if op == "inspect-local":
            return {"inspection": inspect_local_environment(home=self.home), **self.list_hosts()}
        if op == "discover-ssh":
            return discover_ssh_hosts(home=self.home)
        if op == "prepare-remote":
            try:
                return prepare_remote_endpoint(
                    request.get("sshHost", ""),
                    request.get("sshUser", ""),
                    request.get("sshPort", ""),
                    home=self.home,
                )
            except (ValueError, RuntimeError, OSError) as exc:
                raise RemoteError("transport_unavailable", str(exc)) from exc
        if op == "connect-remote":
            return self.connect_remote_host(request)
        if op == "provision-host":
            return self.start_host_provision(
                request.get("hostId") or "local",
                repair=bool(request.get("repair", False)),
                env_overrides=request.get("envOverrides") if isinstance(request.get("envOverrides"), dict) else None,
            )
        if op == "cancel-provision":
            return self.cancel_host_provision(request.get("hostId") or "local")
        if op == "qualify-local":
            quant = request.get("quantization") or self.registry.get("localQuantization") or "6bit"
            if quant not in {"6bit", "4bit"}:
                raise RemoteError("bad_request", "Unsupported quantization tier.")
            if request.get("async"):
                op_state = self.provisioner.start_local_qualification(quantization=quant)
                return {"operation": op_state, **self.list_hosts()}
            from studio98.qualify import run_qualification
            self.provisioner.clear_finished_operation("local")
            res = run_qualification(self.home / "qualification.json", quantization=quant, home=self.home)
            return {"qualification": res, **self.list_hosts()}
        if op == "generate-samples":
            op_state = self.provisioner.start_optional_samples()
            return {"operation": op_state, **self.list_hosts()}
        if op == "enable-low-memory-4bit":
            confirm = request.get("confirmQuantization")
            if confirm not in {"4bit", "6bit"}:
                raise RemoteError(
                    "bad_request",
                    "Explicit user confirmation (confirmQuantization='4bit' or '6bit') is required before changing model quantization.",
                )
            self.registry["localQuantization"] = confirm
            self._save_registry()
            if confirm == "6bit":
                op_state = self.provisioner.start_local_qualification(quantization="6bit")
                return {"operation": op_state, "selectedQuantization": "6bit", **self.list_hosts()}
            insp = inspect_local_environment(home=self.home)
            if insp["summary"]["lowMemory4BitReady"]:
                op_state = self.provisioner.start_local_qualification(quantization="4bit")
            else:
                op_state = self.provisioner.start_local_provision(low_memory_4bit=True)
            return {"operation": op_state, "selectedQuantization": "4bit", **self.list_hosts()}
        if op == "health":
            selected = request.get("hostId") or self.registry.get("selectedHostId", "local")
            hid, tr = self._transport_for_id(selected)
            probe = self._probe_host(hid, tr)
            return {
                "controllerConnected": True,
                "controllerVersion": RELEASE_VERSION,
                "buildId": build_identifier(),
                "controllerBuildId": build_identifier(),
                "backendBuildId": probe.get("backendBuildId") or probe.get("diagnostics", {}).get("buildId") or build_identifier(),
                "protocolVersion": PROTOCOL_VERSION,
                "engine": ENGINE_ID,
                "version": probe.get("version") or RELEASE_VERSION,
                "gpuStatus": probe.get("gpuStatus") or probe.get("stateLabel"),
                "connected": bool(probe["connected"]),
                "ready": bool(probe["readyForConversion"]),
                "hostState": probe["state"],
                "hostStateLabel": probe["stateLabel"],
                "subState": probe.get("subState"),
                "stages": probe.get("stages"),
                "failureTelemetry": probe.get("failureTelemetry"),
                "lowMemory4BitReady": bool(probe.get("lowMemory4BitReady")),
                "selectedQuantization": probe.get("selectedQuantization") or self.registry.get("localQuantization") or "6bit",
                "quantizationTier": probe.get("quantizationTier") or "6bit",
                "executionProfile": probe.get("executionProfile") or "standard",
                "modelRepo": probe.get("modelRepo"),
                "modelRevision": probe.get("modelRevision"),
                "explanation": probe["explanation"],
                "nextStep": probe["nextStep"],
                "canRetry": probe["canRetry"],
                "operation": probe.get("operation"),
                "diagnostics": probe.get("diagnostics", {}),
                "capabilities": probe.get("capabilities", {}),
                "executionMode": probe["type"],
                "host": probe.get("sshHost") or "This Mac",
                "hostId": hid,
                "hostLabel": probe["label"],
                **({"remoteRepo": probe["remoteRepo"], "backendPath": probe["backendPath"]} if probe.get("remoteRepo") else {}),
                "legacyBackend": probe["legacyBackend"],
                "backendCompatible": probe["compatible"],
                "compatibilityError": probe["compatibilityError"],
                "hardware": probe.get("hardware"),
                "viable": probe["viable"],
                "viabilityReason": probe["reason"],
            }
        if op in {"list", "storage"}:
            merged = []
            for hid, tr in self.transports.items():
                try:
                    items = tr.rpc(request, body).get("jobs", [])
                except (OSError, TransportError):
                    continue
                for job in items:
                    self._bind_job_host(job.get("jobId"), hid)
                    merged.append(self.public(job, host_id=hid))
            merged.sort(key=lambda item: item.get("updatedAt", 0), reverse=True)
            return {"jobs": merged}
        if op == "upload":
            requested_host = request.get("hostId") or self.registry.get("selectedHostId", "local")
            hid, tr = self._transport_for_id(requested_host)
            probe = self._probe_host(hid, tr)
            if not probe["readyForConversion"]:
                code_map = {
                    "offline": "transport_unavailable",
                    "update_required": "legacy_backend",
                    "qualification_required": "hardware_unviable",
                }
                raise RemoteError(code_map.get(probe["state"], "host_not_ready"), probe["explanation"])
            answer = tr.rpc(request, body)
            job = answer.get("job", answer)
            self._bind_job_host(job.get("jobId"), hid)
            return self.public(job, host_id=hid)
        if op == "install-voice-dsp":
            if request.get("acceptLicenses") is not True:
                raise RemoteError(
                    "bad_request",
                    "Explicit user consent and license acceptance are required to install optional Voice DSP enhancements.",
                )
            requested_host = request.get("hostId") or self.registry.get("selectedHostId", "local")
            hid, tr = self._transport_for_id(requested_host)
            answer = tr.rpc({"op": "install-voice-dsp", "acceptLicenses": True})
            return {"hostId": hid, **answer}
        if op in {"profiles", "narrators"}:
            hid, tr = self._transport_for_id(self.registry.get("selectedHostId", "local"))
            try:
                return tr.rpc(request, body)
            except (OSError, TransportError):
                if op == "narrators":
                    from studio98.narrators import list_narrators
                    return {"narrators": list_narrators(request.get("language"))}
                from studio98.profiles import profiles as list_profiles
                return {"profiles": list_profiles(), "languages": ["it", "en"]}

        ident = request.get("jobId")
        hid = self._host_for_job(ident) if ident else self.registry.get("selectedHostId", "local")
        _, tr = self._transport_for_id(hid)
        answer = tr.rpc(request, body)
        answer = answer.get("job", answer)
        if op in {"get", "start", "resume", "cancel", "preview", "cleanup", "accept-review", "set-narrator"} and "jobId" in answer:
            self._bind_job_host(answer.get("jobId"), hid)
            return self.public(answer, host_id=hid)
        return answer

    def delivery(self, ident):
        with self.lock:
            self.local(ident).mkdir(mode=0o700, exist_ok=True)
            hid = self._host_for_job(ident)
            _, tr = self._transport_for_id(hid)
            reply = tr.rpc({"op": "get", "jobId": ident})
            job = reply.get("job", reply)
            artifact = job.get("artifact")
            if job["status"] not in {"remote_ready", "completed_verified"} or not artifact:
                raise RemoteError("not_ready", "No validated M4B is ready for delivery.")
            if not self.receipt(job):
                base = filename(artifact["filename"])
                request = {"op": "download", "jobId": ident, "artifact": "book"}
                tick = time.monotonic()

                def progress(sent, count):
                    self.transfer[ident] = {
                        "type": "progress", "stageKey": "deliver",
                        "stageLabel": "Transferring verified M4B", "progress": 96 + 3 * sent / count,
                        "deliveryBytes": sent, "deliveryTotalBytes": count, "connectionStatus": "Verified delivery",
                        "elapsedSeconds": time.monotonic() - tick,
                    }

                for index in range(1, 101):
                    selected = base if index == 1 else f"{Path(base).stem} ({index}).m4b"
                    try:
                        path = deliver(tr, request, self.desktop, selected, progress=progress)
                    except FileExistsError:
                        continue
                    break
                else:
                    raise RemoteError("filename_collision", "Every Desktop filename variant already exists.")
                stat = path.stat()
                if path.is_symlink() or stat.st_size != artifact["size"] or sha(path) != artifact["sha256"]:
                    raise RemoteError("checksum_conflict", "Desktop bytes differ from the remote receipt.")
                atomic_json(
                    self.local(ident) / "delivery.json",
                    {
                        "filename": path.name,
                        "sha256": artifact["sha256"],
                        "fileIdentity": [stat.st_dev, stat.st_ino, stat.st_size, stat.st_ctime_ns],
                        "verifiedAt": time.time(),
                        "transferSeconds": time.monotonic() - tick,
                    },
                )
            answer = tr.rpc({"op": "delivered", "jobId": ident, "sha256": artifact["sha256"]})
            self.errors.pop(ident, None)
            self.transfer.pop(ident, None)
            return self.public(answer.get("job", answer), host_id=hid)

    def open_artifact(self, ident, artifact):
        hid = self._host_for_job(ident)
        _, tr = self._transport_for_id(hid)
        answer = tr.rpc({"op": "get", "jobId": ident})
        job = answer.get("job", answer)
        if artifact == "book":
            local = self.receipt(job)
            if job["status"] != "completed_verified" or not local:
                raise RemoteError("not_ready", "The local copy is not verified.")
            return Path(local["path"])
        review = re.fullmatch(r"review-([1-9][0-9]{0,8})", artifact)
        wanted = job.get("preview") if artifact == "preview" else None
        if artifact != "cover" and not wanted and not (
            review and job["status"] == "needs_review"
            and int(review[1]) in job.get("verification", {}).get("unresolved", [])
        ):
            raise RemoteError("not_ready", "The requested audio is not ready.")
        directory = self.local(ident)
        directory.mkdir(mode=0o700, exist_ok=True)
        target = directory / f"{artifact}.wav"
        if wanted and target.is_file() and not target.is_symlink() and sha(target) == wanted["sha256"]:
            return target
        with tempfile.NamedTemporaryFile(dir=directory, suffix=".part") as staged:
            request = {"op": "download", "jobId": ident, "artifact": artifact}
            with tr.download(request) as (header, stream):
                limit = 12 * 1024**2 if artifact == "cover" else 8 * 1024**2
                if (
                    wanted and (header["size"], header["sha256"]) != (wanted["size"], wanted["sha256"])
                    or not 1 <= header["size"] <= limit
                ):
                    raise RemoteError("checksum_conflict", "The artifact receipt changed or exceeds its size limit.")
                if artifact == "cover":
                    if not re.fullmatch(r"cover\.(jpg|png|gif|webp)", header["filename"]):
                        raise RemoteError("checksum_conflict", "Unrecognized cover file format.")
                    target = directory / header["filename"]
                checksum = hashlib.sha256()
                while blob := stream.read(1024**2):
                    staged.write(blob)
                    checksum.update(blob)
                if checksum.hexdigest() != header["sha256"]:
                    raise RemoteError("checksum_conflict", "Artifact checksum verification failed.")
            staged.flush()
            from studio98.book import temporary_file
            temporary_file(target, lambda file: file.write_bytes(Path(staged.name).read_bytes()))
        return target

    def watch(self, stop):
        while not stop.is_set():
            for hid, tr in list(self.transports.items()):
                try:
                    if isinstance(tr, LocalSubprocessTransport) and not tr.is_runtime_ready():
                        continue
                    tr.rpc({"op": "health"})
                    for job in tr.rpc({"op": "list"})["jobs"]:
                        self._bind_job_host(job.get("jobId"), hid)
                        if job["status"] in {"remote_ready", "completed_verified"}:
                            if job["status"] == "completed_verified" and (receipt := self.receipt(job)):
                                if (
                                    self.retention_days and not job.get("intermediatesCleaned")
                                    and time.time() - receipt["verifiedAt"] >= self.retention_days * 86400
                                ):
                                    tr.rpc({"op": "cleanup", "jobId": job["jobId"]})
                                continue
                            ident = job["jobId"]
                            try:
                                self.delivery(ident)
                            except (OSError, TransportError) as error:
                                self.transfer.pop(ident, None)
                                self.errors[ident] = {
                                    "code": getattr(error, "code", "delivery_pending"),
                                    "message": "Delivery will retry. The M4B is retained.",
                                }
                except (OSError, TransportError):
                    pass
            stop.wait(10)


def local_transport(store):
    def endpoint(request, body):
        try:
            if request["op"] == "download":
                header, path = open_book_artifact(store, request["jobId"], request.get("artifact", "book"))
                return header, path.open("rb")
            return wire_reply(dispatch(store, request, body))
        except StudioError as error:
            return {"error": {"code": error.code, "message": str(error)}}
    return LocalTransport(endpoint)


def serve(args):
    from studio98.api import create_server

    home = current_home()
    hosts_path = home / "hosts.json"
    registry = load_registry(hosts_path)

    fallback = local_transport(Store(args.state))
    local_tr = LocalSubprocessTransport(ROOT, args.state, home=home, fallback=fallback)
    transports: dict[str, object] = {"local": local_tr}

    for item in registry.get("remoteHosts", []):
        remote_state = args.remote_state or (f"{item['remoteHome'].rstrip('/')}/jobs" if item.get("remoteHome") else None)
        transports[item["id"]] = SSHTransport(
            host=item["sshHost"],
            repo=item["backendPath"],
            state=remote_state,
            ssh_config=item.get("sshConfigPath"),
        )
    if args.host:
        hid = f"remote:{args.host}"
        transports[hid] = SSHTransport(
            host=args.host,
            repo=args.remote_repo,
            state=args.remote_state,
            ssh_config=args.ssh_config,
        )
        if not any(h["id"] == hid for h in registry.get("remoteHosts", [])):
            registry["remoteHosts"].append({
                "id": hid,
                "label": f"Remote Mac ({args.host})",
                "sshHost": args.host,
                "backendPath": args.remote_repo,
                "remoteRepo": args.remote_repo,
                "sshConfigPath": str(args.ssh_config) if args.ssh_config else None,
            })
        if not registry.get("selectedHostId"):
            registry["selectedHostId"] = hid
        save_registry(registry, hosts_path)

    service = Broker(
        transports.get(registry.get("selectedHostId", "local"), transports["local"]),
        args.desktop,
        args.local_cache,
        args.retention_days,
        transports=transports,
        registry=registry,
        hosts_path=hosts_path,
        home=home,
    )
    stop = Event()
    with create_server(service, port=args.port, ui_root=args.ui_root) as server:
        Thread(target=service.watch, args=(stop,), daemon=True).start()
        print(f"Open this local launch URL: {server.launch_url}", flush=True)
        try:
            server.serve_forever()
        finally:
            stop.set()
