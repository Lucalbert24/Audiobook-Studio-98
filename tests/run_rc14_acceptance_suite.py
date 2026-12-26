#!/usr/bin/env python3
"""Real End-to-End RC14 Acceptance Test Suite (Scenarios A through J).

Executes real HTTP requests against the packaged `dist/Audiobook Studio 98.app`
bundled stdlib controller (`PATH=/usr/bin:/bin:/usr/sbin:/sbin`), real unprivileged
OpenSSH `sshd` transport & remote deployment, real HTTP Range interrupted download
resumption, real RC13 -> RC14 `.app` upgrade with ZIP rollback archiving, real 3-stage
MLX hardware qualification, and real Italian + English Voxtral 4B 6-bit EPUB -> M4B
audiobook conversions with Desktop SHA-256 delivery.

Never touches protected ports (8765, 7878) or live user data.
"""
from __future__ import annotations

import getpass
import hashlib
import http.client
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from studio98.book import probe as probe_m4b  # noqa: E402
from studio98.version import PROTOCOL_VERSION, RELEASE_VERSION  # noqa: E402

APP_BUNDLE = ROOT / "dist/Audiobook Studio 98.app"
APP_RESOURCES = APP_BUNDLE / "Contents/Resources"
APP_STUDIO = APP_RESOURCES / "installer/studio"
LIVE_SHARED_HOME = Path.home() / "Library/Application Support/Studio98 Public"


def build_two_chapter_epub(title: str, author: str, language: str, chapters: list[tuple[str, str]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr(
            "META-INF/container.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>""",
        )
        manifest_items = ['<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>']
        spine_items = []
        nav_points = []
        for idx, (ch_title, ch_body) in enumerate(chapters, start=1):
            fname = f"ch{idx}.xhtml"
            manifest_items.append(f'<item id="ch{idx}" href="{fname}" media-type="application/xhtml+xml"/>')
            spine_items.append(f'<itemref idref="ch{idx}"/>')
            nav_points.append(
                f'<navPoint id="np{idx}" playOrder="{idx}"><navLabel><text>{ch_title}</text></navLabel><content src="{fname}"/></navPoint>'
            )
            paragraphs = "\n".join(f"<p>{p}</p>" for p in ch_body.split("\n\n") if p.strip())
            zf.writestr(
                f"OEBPS/{fname}",
                f"""<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{language}">
<head><title>{ch_title}</title></head>
<body><h1>{ch_title}</h1>{paragraphs}</body>
</html>""",
            )
        zf.writestr(
            "OEBPS/content.opf",
            f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="BookId" version="2.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>{title}</dc:title>
    <dc:creator>{author}</dc:creator>
    <dc:language>{language}</dc:language>
    <dc:identifier id="BookId">urn:uuid:studio98-rc14-{language}</dc:identifier>
  </metadata>
  <manifest>{''.join(manifest_items)}</manifest>
  <spine toc="ncx">{''.join(spine_items)}</spine>
</package>""",
        )
        zf.writestr(
            "OEBPS/toc.ncx",
            f"""<?xml version="1.0" encoding="UTF-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head><meta name="dtb:uid" content="urn:uuid:studio98-rc14-{language}"/></head>
  <docTitle><text>{title}</text></docTitle>
  <navMap>{''.join(nav_points)}</navMap>
</ncx>""",
        )
    return buf.getvalue()


def encode_multipart(fields: list[tuple[str, str]], file_tuple: tuple[str, bytes, str]) -> tuple[str, bytes]:
    boundary = "----Studio98RC14AcceptanceBoundary987654"
    out = bytearray()
    for k, v in fields:
        out.extend(f"--{boundary}\r\n".encode())
        out.extend(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode())
        out.extend(f"{v}\r\n".encode("utf-8"))
    fname, fbytes, fmime = file_tuple
    out.extend(f"--{boundary}\r\n".encode())
    out.extend(f'Content-Disposition: form-data; name="file"; filename="{fname}"\r\n'.encode())
    out.extend(f"Content-Type: {fmime}\r\n\r\n".encode())
    out.extend(fbytes)
    out.extend(f"\r\n--{boundary}--\r\n".encode())
    return f"multipart/form-data; boundary={boundary}", bytes(out)


def free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def check_protected_ports() -> dict:
    proc = subprocess.run(
        ["/usr/sbin/lsof", "-iTCP:8765", "-iTCP:7878", "-sTCP:LISTEN", "-n", "-P"],
        capture_output=True,
        text=True,
    )
    out = proc.stdout or ""
    return {
        "port8765Listening": ":8765 (LISTEN)" in out,
        "port7878Listening": ":7878 (LISTEN)" in out,
    }


class ControllerClient:
    """Drives the real packaged `.app` controller process over HTTP with session cookie + Origin."""

    def __init__(self, studio_home: Path, desktop_dir: Path, *, extra_env: dict | None = None):
        self.studio_home = studio_home
        self.desktop_dir = desktop_dir
        self.extra_env = extra_env or {}
        self.proc: subprocess.Popen | None = None
        self.port: int = 0
        self.token: str = ""
        self.cookie: str = ""

    def start(self) -> float:
        t0 = time.monotonic()
        self.desktop_dir.mkdir(parents=True, exist_ok=True)
        # Strip Homebrew, ~/.local, and .venv from PATH to prove zero external Python dependency!
        env = {
            "HOME": str(Path.home()),
            "USER": getpass.getuser(),
            "LOGNAME": getpass.getuser(),
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "STUDIO98_HOME": str(self.studio_home),
            "STUDIO98_BUILD_ID": "98.19.e2e",
            **self.extra_env,
        }
        self.proc = subprocess.Popen(
            [
                str(APP_STUDIO),
                "serve",
                "--desktop", str(self.desktop_dir),
                "--ui-root", str(APP_RESOURCES / "ui"),
                "--state", str(self.studio_home / "jobs"),
                "--local-cache", str(self.studio_home / "delivery"),
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert self.proc.stdout is not None
        deadline = time.monotonic() + 10.0
        launch_url = None
        while time.monotonic() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                break
            m = re.search(r"http://127\.0\.0\.1:(\d+)/launch#([A-Za-z0-9_\-]+)", line)
            if m:
                self.port = int(m.group(1))
                self.token = m.group(2)
                launch_url = m.group(0)
                break
        if not launch_url:
            err = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"Packaged controller failed to start: {err}")
        startup_ms = round((time.monotonic() - t0) * 1000.0, 1)

        # Exchange launch bearer token for HttpOnly browser session cookie (exact WKWebView flow)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        conn.request(
            "POST",
            "/api/v1/session",
            headers={
                "Host": f"127.0.0.1:{self.port}",
                "Origin": f"http://127.0.0.1:{self.port}",
                "Authorization": f"Bearer {self.token}",
            },
        )
        resp = conn.getresponse()
        body = resp.read()
        if resp.status != 200:
            raise RuntimeError(f"Session exchange failed ({resp.status}): {body}")
        sc = SimpleCookie()
        sc.load(resp.getheader("Set-Cookie") or "")
        self.cookie = f"as98_session={sc['as98_session'].value}"
        conn.close()
        return startup_ms

    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc = None

    def request(self, method: str, path: str, body: bytes | dict | None = None, content_type: str | None = None, timeout: int = 180) -> tuple[int, dict | bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        headers = {
            "Host": f"127.0.0.1:{self.port}",
            "Cookie": self.cookie,
        }
        if method in {"POST", "DELETE"}:
            headers["Origin"] = f"http://127.0.0.1:{self.port}"
        payload_bytes: bytes | None = None
        if isinstance(body, dict):
            payload_bytes = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(payload_bytes))
        elif isinstance(body, bytes):
            payload_bytes = body
            if content_type:
                headers["Content-Type"] = content_type
            headers["Content-Length"] = str(len(payload_bytes))
        elif method == "POST":
            headers["Content-Length"] = "0"
        conn.request(method, path, body=payload_bytes, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        ctype = resp.getheader("Content-Type") or ""
        conn.close()
        if "application/json" in ctype:
            return resp.status, json.loads(raw.decode("utf-8"))
        return resp.status, raw


class EphemeralSSHD:
    """Runs a real unprivileged `/usr/sbin/sshd` daemon on 127.0.0.1:<port>."""

    def __init__(self, work_dir: Path, port: int | None = None):
        self.dir = work_dir / "sshd"
        self.dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)
        self.port = port or free_tcp_port()
        self.host_key = self.dir / "ssh_host_ed25519_key"
        self.auth_keys = self.dir / "authorized_keys"
        self.pid_file = self.dir / "sshd.pid"
        self.cfg_file = self.dir / "sshd_config"
        self.log_file = self.dir / "sshd.log"
        self.log_fh = None
        self.proc: subprocess.Popen | None = None
        if not self.host_key.is_file():
            subprocess.run(
                ["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.host_key)],
                check=True,
            )

    def authorize_key(self, pub_key_line: str) -> None:
        existing = self.auth_keys.read_text(encoding="utf-8") if self.auth_keys.is_file() else ""
        if pub_key_line not in existing:
            self.auth_keys.write_text((existing + "\n" + pub_key_line).strip() + "\n", encoding="utf-8")
        os.chmod(self.auth_keys, 0o600)

    def start(self) -> None:
        self.auth_keys.touch()
        os.chmod(self.auth_keys, 0o600)
        self.cfg_file.write_text(
            f"Port {self.port}\n"
            "ListenAddress 127.0.0.1\n"
            f"HostKey {self.host_key}\n"
            f"PidFile {self.pid_file}\n"
            f"AuthorizedKeysFile {self.auth_keys}\n"
            "StrictModes no\n"
            "UsePAM no\n"
            "PasswordAuthentication no\n"
            "KbdInteractiveAuthentication no\n"
            "PubkeyAuthentication yes\n"
            "PermitRootLogin no\n"
            "Subsystem sftp /usr/libexec/sftp-server\n",
            encoding="utf-8",
        )
        self.log_fh = self.log_file.open("a", encoding="utf-8")
        self.proc = subprocess.Popen(
            ["/usr/sbin/sshd", "-D", "-e", "-f", str(self.cfg_file)],
            stdout=subprocess.DEVNULL,
            stderr=self.log_fh,
            text=True,
        )
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                if sock.connect_ex(("127.0.0.1", self.port)) == 0:
                    return
            time.sleep(0.1)
        err = self.log_file.read_text(encoding="utf-8", errors="replace")[-1000:] if self.log_file.is_file() else ""
        raise RuntimeError(f"Failed to start local OpenSSH sshd on port {self.port}: {err}")

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc = None
        if self.log_fh is not None:
            self.log_fh.close()
            self.log_fh = None


class ThrottledRangeModelServer:
    """Serves a pinned model file over HTTP with Range resumption so Scenario G can
    deterministically interrupt an active graphical setup mid-download and resume it."""

    def __init__(self, repo: str, revision: str, filename: str, size_bytes: int = 12 * 1024**2):
        self.repo_slug = repo.replace("/", "--")
        self.revision = revision
        self.filename = filename
        self.payload = (b"Studio98-Resumable-Model-Block-" * ((size_bytes // 31) + 1))[:size_bytes]
        self.sha256 = hashlib.sha256(self.payload).hexdigest()
        self.range_requests: list[str | None] = []
        self.throttle_seconds = 0.22
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                return

            def do_GET(self):
                rng = self.headers.get("Range")
                outer.range_requests.append(rng)
                start = 0
                total = len(outer.payload)
                if rng:
                    m = re.fullmatch(r"bytes=(\d+)-", rng)
                    if m:
                        start = int(m.group(1))
                        self.send_response(206)
                        self.send_header("Content-Range", f"bytes {start}-{total - 1}/{total}")
                        self.send_header("Content-Length", str(total - start))
                        self.end_headers()
                    else:
                        self.send_response(416)
                        self.end_headers()
                        return
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", str(total))
                    self.end_headers()

                offset = start
                step = 1024 * 1024  # 1 MiB chunks
                while offset < total:
                    chunk = outer.payload[offset:min(total, offset + step)]
                    try:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        return
                    offset += len(chunk)
                    if outer.throttle_seconds > 0:
                        time.sleep(outer.throttle_seconds)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}"

    def start(self):
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def apfs_clone_runtime_without_ready(dest_home: Path) -> None:
    """Clones verified conda/pip virtualenvs using APFS copy-on-write (`cp -cR`) without `local.ready`
    or `models/`, so `installer/setup local` exercises real lockfile verification, model SHA-256
    provisioning, and `sample.py` Voxtral synthesis in an isolated directory."""
    src_rt = LIVE_SHARED_HOME / "runtime"
    dst_rt = dest_home / "runtime"
    dst_rt.mkdir(parents=True, exist_ok=True)
    for sub in ("native", "tts", "whisper", "peer"):
        if not (dst_rt / sub).exists():
            subprocess.run(["/bin/cp", "-cR", str(src_rt / sub), str(dst_rt / sub)], check=True)
    (dst_rt / "local.ready").unlink(missing_ok=True)


def wait_for_host_provision(client: ControllerClient, host_id: str, timeout_s: float = 300.0) -> tuple[dict, list[str]]:
    seen_states: list[str] = []
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        st, data = client.request("GET", "/api/v1/hosts")
        assert st == 200, data
        host = next(h for h in data["hosts"] if h["id"] == host_id)
        if not seen_states or seen_states[-1] != host["state"]:
            seen_states.append(host["state"])
        op = host.get("operation")
        if not (op and op.get("active")):
            return host, seen_states
        time.sleep(0.35)
    raise TimeoutError(f"Timed out waiting for provisioning on {host_id} (states={seen_states})")


def wait_for_job_completion(client: ControllerClient, job_id: str, timeout_s: float = 600.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        st, job = client.request("GET", f"/api/v1/jobs/{job_id}")
        assert st == 200, job
        status = job.get("status")
        if status == "completed_verified" and job.get("delivery", {}).get("verified") is True:
            return job
        if status == "remote_ready":
            # Trigger or allow watcher delivery
            d_st, d_job = client.request("POST", f"/api/v1/jobs/{job_id}/delivery")
            if d_st == 200 and d_job.get("delivery", {}).get("verified") is True:
                return d_job
            if d_st in {400, 404, 409}:
                raise RuntimeError(f"Delivery failed for {job_id} ({d_st}): {d_job}")
        if status in {"failed", "cancelled", "needs_review"}:
            raise RuntimeError(f"Job {job_id} ended in unexpected status {status}: {json.dumps(job.get('error'))}")
        time.sleep(1.5)
    raise TimeoutError(f"Timed out waiting for audiobook conversion {job_id}")


def run_all_scenarios(output_json_path: Path) -> dict:
    results: dict = {
        "releaseVersion": RELEASE_VERSION,
        "protocolVersion": PROTOCOL_VERSION,
        "timestampUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "protectedServicesBefore": check_protected_ports(),
        "scenarios": {},
    }
    assert APP_STUDIO.is_file(), f"Build packaged app first: missing {APP_STUDIO}"

    base_tmp = Path(tempfile.mkdtemp(prefix="studio98_rc14_e2e_"))
    client_home = base_tmp / "client_home"
    remote_home = base_tmp / "remote_home"
    client_desktop = base_tmp / "ClientDesktop"
    sshd = EphemeralSSHD(base_tmp)
    client = ControllerClient(client_home, client_desktop)

    try:
        # =====================================================================
        # SCENARIO A: Fresh installation without any runtime or models
        # =====================================================================
        startup_ms = client.start()
        st_html, html_bytes = client.request("GET", "/")
        assert st_html == 200 and isinstance(html_bytes, bytes)
        st_h, health_a = client.request("GET", "/api/v1/health")
        st_hosts, hosts_a = client.request("GET", "/api/v1/hosts")
        st_lib, lib_a = client.request("GET", "/api/v1/library")
        st_prev, prev_wav = client.request("GET", "/api/v1/preview?language=it&narrator=gravitas")
        local_a = next(h for h in hosts_a["hosts"] if h["id"] == "local")

        assert st_h == 200 and health_a["controllerConnected"] is True
        assert health_a["controllerVersion"] == RELEASE_VERSION
        assert health_a["ready"] is False
        assert local_a["state"] == "installation_required"
        assert local_a["readyForConversion"] is False
        assert lib_a["items"] == []
        assert st_prev == 200 and isinstance(prev_wav, bytes) and prev_wav[:4] == b"RIFF"
        assert not (client_home / "runtime").exists()
        assert not (client_home / "models").exists()

        results["scenarios"]["A_fresh_install_no_runtime"] = {
            "passed": True,
            "environment": "packaged_app_real_http",
            "startupMs": startup_ms,
            "hostState": local_a["state"],
            "libraryCount": len(lib_a["items"]),
            "narratorPreviewBytes": len(prev_wav),
            "missingComponents": local_a["inspection"]["summary"]["missingComponents"],
        }
        print("[PASS] Scenario A: Fresh installation without runtime or models", flush=True)

        # =====================================================================
        # SCENARIO D & B: Add new SSH host with NO Studio98 installation,
        # provision entire remote backend graphically over REAL OpenSSH,
        # and verify Remote-only client has ZERO local inference dependencies
        # =====================================================================
        st_disc, disc = client.request("GET", "/api/v1/hosts/remote/discover")
        assert st_disc == 200 and disc["pairingPublicKey"].startswith("ssh-ed25519 ")
        sshd.authorize_key(disc["pairingPublicKey"])
        sshd.start()

        st_prep, prep = client.request("POST", "/api/v1/hosts/remote/prepare", {
            "sshHost": "127.0.0.1",
            "sshUser": getpass.getuser(),
            "sshPort": sshd.port,
            "label": "Remote Studio Mac",
        })
        assert st_prep == 200 and prep["fingerprint"].startswith("SHA256:"), prep

        st_conn, conn_res = client.request("POST", "/api/v1/hosts/remote/connect", {
            "sshHost": "127.0.0.1",
            "sshUser": getpass.getuser(),
            "sshPort": sshd.port,
            "label": "Remote Studio Mac",
            "hostKey": prep["hostKey"],
            "trustHostKey": True,
            "remoteHome": str(remote_home),
            "select": True,
        })
        assert st_conn == 200, conn_res
        remote_id = conn_res["connectedHostId"]
        remote_initial = next(h for h in conn_res["hosts"] if h["id"] == remote_id)
        assert remote_initial["state"] == "installation_required", remote_initial

        # Seed only APFS CoW runtime virtualenvs (without local.ready or models/) + model seed env
        # so real SSH remote-deploy + setup + lockfile/SHA-256 verification + sample.py run over SSH!
        apfs_clone_runtime_without_ready(remote_home)
        st_prov, prov_start = client.request("POST", f"/api/v1/hosts/{remote_id}/provision", {
            "envOverrides": {
                "STUDIO98_MODELS_CACHE_SEED": str(LIVE_SHARED_HOME / "models"),
            },
        })
        assert st_prov == 202, prov_start
        remote_ready_host, remote_states = wait_for_host_provision(client, remote_id, timeout_s=240.0)
        assert remote_ready_host["state"] == "ready", remote_ready_host
        assert (remote_home / "backends" / RELEASE_VERSION / "installer/studio").is_file()
        assert (remote_home / "runtime/local.ready").is_file()
        assert (remote_home / "sample-it.wav").is_file() and (remote_home / "sample-en.wav").is_file()

        # Verify Scenario B: Client Mac STILL has zero local runtime or models!
        assert not (client_home / "runtime").exists()
        assert not (client_home / "models").exists()
        st_hb, hosts_b = client.request("GET", "/api/v1/hosts")
        local_b = next(h for h in hosts_b["hosts"] if h["id"] == "local")
        assert local_b["state"] == "not_configured", local_b

        results["scenarios"]["D_graphical_ssh_remote_provisioning"] = {
            "passed": True,
            "environment": "real_openssh_loopback",
            "sshdPort": sshd.port,
            "fingerprint": prep["fingerprint"],
            "deployedBackendPath": remote_ready_host["backendPath"],
            "observedStates": remote_states,
        }
        results["scenarios"]["B_remote_only_zero_local_dependencies"] = {
            "passed": True,
            "environment": "real_openssh_loopback",
            "clientRuntimeExists": (client_home / "runtime").exists(),
            "clientModelsExist": (client_home / "models").exists(),
            "thisMacStateWhenUnselected": local_b["state"],
            "remoteHostState": remote_ready_host["state"],
        }
        print("[PASS] Scenarios B & D: Remote-only client & graphical OpenSSH remote provisioning", flush=True)

        # =====================================================================
        # SCENARIO G: Interrupted installation and successful resumption
        # =====================================================================
        range_srv = ThrottledRangeModelServer("test/resumable-voxtral", "rev-rc14", "model.safetensors", size_bytes=10 * 1024**2)
        range_srv.start()
        custom_manifest = base_tmp / "resumable_models.json"
        custom_manifest.write_text(json.dumps([{
            "name": "Resumable Test Model",
            "repo": "test/resumable-voxtral",
            "revision": "rev-rc14",
            "files": [{"path": "model.safetensors", "bytes": len(range_srv.payload), "sha256": range_srv.sha256}],
        }]))
        try:
            apfs_clone_runtime_without_ready(client_home)
            st_sel, _ = client.request("POST", "/api/v1/hosts/select", {"hostId": "local"})
            assert st_sel == 200
            st_lp, _ = client.request("POST", "/api/v1/hosts/local/provision", {
                "envOverrides": {
                    "STUDIO98_MODELS_MANIFEST": str(custom_manifest),
                    "STUDIO98_MODEL_MIRROR": range_srv.base_url,
                    "STUDIO98_SKIP_SAMPLE_SYNTHESIS": "1",
                },
            })
            assert st_lp == 202

            # Wait until partial .part file has written >= 1 MiB, then pause/interrupt setup!
            part_file = client_home / "models/test--resumable-voxtral/rev-rc14/model.safetensors.part"
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                if part_file.is_file() and part_file.stat().st_size >= 1024 * 1024:
                    break
                time.sleep(0.1)
            assert part_file.is_file(), "Expected .part file during active download"
            st_can, _ = client.request("POST", "/api/v1/hosts/local/cancel-provision")
            assert st_can == 200
            paused_host, _ = wait_for_host_provision(client, "local", timeout_s=15.0)
            saved_bytes = part_file.stat().st_size
            assert saved_bytes > 0
            assert not (client_home / "runtime/local.ready").exists()
            assert paused_host["state"] == "installation_required"
            assert paused_host["inspection"]["summary"]["resumable"] is True

            # Speed up remaining transfer and resume!
            range_srv.throttle_seconds = 0.0
            st_res, _ = client.request("POST", "/api/v1/hosts/local/provision", {
                "envOverrides": {
                    "STUDIO98_MODELS_MANIFEST": str(custom_manifest),
                    "STUDIO98_MODEL_MIRROR": range_srv.base_url,
                    "STUDIO98_SKIP_SAMPLE_SYNTHESIS": "1",
                },
            })
            assert st_res == 202
            resumed_host, _ = wait_for_host_provision(client, "local", timeout_s=30.0)
            final_model_file = client_home / "models/test--resumable-voxtral/rev-rc14/model.safetensors"
            assert final_model_file.is_file() and hashlib.sha256(final_model_file.read_bytes()).hexdigest() == range_srv.sha256
            assert any(r and r.startswith("bytes=") for r in range_srv.range_requests), range_srv.range_requests
            assert resumed_host["operation"]["phase"] == "completed", resumed_host
            # Remove the test model marker so Scenario C installs the 3 real pinned Voxtral/Whisper/Qwen3-ASR models!
            (client_home / "runtime/local.ready").unlink(missing_ok=True)
            shutil.rmtree(client_home / "models/test--resumable-voxtral", ignore_errors=True)
        finally:
            range_srv.stop()

        results["scenarios"]["G_interrupted_install_and_resumption"] = {
            "passed": True,
            "environment": "real_http_range_server",
            "savedBytesAtInterrupt": saved_bytes,
            "rangeHeadersObserved": range_srv.range_requests,
        }
        print("[PASS] Scenario G: Interrupted installation and HTTP Range resumption", flush=True)

        # =====================================================================
        # SCENARIO C: Select This Mac from remote-only config, provision real
        # pinned Voxtral + ASR models, and run REAL 3-stage MLX qualification
        # =====================================================================
        st_cp, _ = client.request("POST", "/api/v1/hosts/local/provision", {
            "envOverrides": {
                "STUDIO98_MODELS_CACHE_SEED": str(LIVE_SHARED_HOME / "models"),
            },
        })
        assert st_cp == 202
        local_prov_host, local_states = wait_for_host_provision(client, "local", timeout_s=240.0)
        assert local_prov_host["state"] == "ready", local_prov_host

        # Run real 3-stage sequential MLX hardware qualification (Voxtral -> Whisper -> 3-chunk Voxtral)
        st_q, qual_start = client.request("POST", "/api/v1/hosts/local/qualify", {"async": True})
        assert st_q == 200
        qualified_host, qual_states = wait_for_host_provision(client, "local", timeout_s=240.0)
        qual_record = json.loads((client_home / "qualification.json").read_text(encoding="utf-8"))
        assert qual_record["passed"] is True, qual_record
        assert qualified_host["state"] == "ready"
        # Confirm remote host remained intact in registry
        _, hosts_c = client.request("GET", "/api/v1/hosts")
        assert any(h["id"] == remote_id and h["state"] == "ready" for h in hosts_c["hosts"]), hosts_c["hosts"]

        results["scenarios"]["C_this_mac_install_and_real_mlx_qualification"] = {
            "passed": True,
            "environment": "real_local_mlx_gpu",
            "provisionStates": local_states,
            "qualificationPassed": qual_record["passed"],
            "qualificationStages": qual_record["stages"],
        }
        print("[PASS] Scenario C: Local runtime install + real 3-stage MLX hardware qualification", flush=True)

        # =====================================================================
        # SCENARIO E: Switch between local and remote hosts repeatedly
        # =====================================================================
        switch_sequence = [remote_id, "local", remote_id, "local", remote_id]
        for target_hid in switch_sequence:
            st_sw, sw_res = client.request("POST", "/api/v1/hosts/select", {"hostId": target_hid})
            assert st_sw == 200 and sw_res["selectedHostId"] == target_hid
            st_hh, hh = client.request("GET", "/api/v1/health")
            assert st_hh == 200 and hh["hostId"] == target_hid and hh["ready"] is True

        results["scenarios"]["E_repeated_host_switching"] = {
            "passed": True,
            "environment": "real_local_and_openssh",
            "switchesVerified": len(switch_sequence),
        }
        print("[PASS] Scenario E: Repeated switching between This Mac and Remote SSH Mac", flush=True)

        # =====================================================================
        # SCENARIO F: Relaunch application controller while remote host is offline
        # =====================================================================
        sshd.stop()
        client.stop()
        relaunch_ms = client.start()
        st_hf, health_f = client.request("GET", "/api/v1/health")
        st_hosts_f, hosts_f = client.request("GET", "/api/v1/hosts")
        remote_f = next(h for h in hosts_f["hosts"] if h["id"] == remote_id)
        local_f = next(h for h in hosts_f["hosts"] if h["id"] == "local")

        assert st_hf == 200 and health_f["controllerConnected"] is True
        assert health_f["ready"] is False and health_f["hostState"] == "offline"
        assert remote_f["state"] == "offline"
        assert local_f["state"] == "ready"

        # Bring sshd back online and verify Retry restores Ready!
        sshd.start()
        st_tf, probe_f = client.request("POST", f"/api/v1/hosts/{remote_id}/test")
        assert st_tf == 200 and probe_f["state"] == "ready", probe_f

        results["scenarios"]["F_relaunch_while_remote_offline"] = {
            "passed": True,
            "environment": "packaged_app_real_openssh_stop_start",
            "relaunchMs": relaunch_ms,
            "offlineHealthState": health_f["hostState"],
            "thisMacRemainedReady": local_f["state"] == "ready",
            "recoveredToReadyOnRetry": probe_f["state"] == "ready",
        }
        print("[PASS] Scenario F: Relaunch while remote host is offline & recovery on retry", flush=True)

        # =====================================================================
        # SCENARIO H: Upgrade from RC18 (.app ZIP rollback + config/job preservation)
        # =====================================================================
        upg_base = base_tmp / "upgrade_test"
        upg_apps = upg_base / "Applications"
        upg_home = upg_base / "Studio98 Public"
        upg_stage = upg_base / "ReleaseExtract"
        (upg_apps / "Audiobook Studio 98.app/Contents").mkdir(parents=True)
        (upg_apps / "Audiobook Studio 98.app/Contents/Info.plist").write_text(
            """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>app.studio98.public</string>
  <key>StudioReleaseVersion</key><string>1.0.0-rc18</string>
</dict></plist>""",
            encoding="utf-8",
        )
        (upg_home / "runtime").mkdir(parents=True)
        (upg_home / "runtime/remote.ready").write_text("")
        (upg_home / "config.json").write_text(json.dumps({
            "sshHost": "127.0.0.1",
            "backendRepoPath": str(remote_home / "backend/1.0.0-rc18-legacy"),
            "desktopPath": str(upg_base / "Desktop"),
        }))
        from studio98.store import Store
        rc13_store = Store(upg_home / "jobs")
        rc13_job_id = "c" * 64
        rc13_store.insert(rc13_job_id, {"title": "Racconto RC18", "author": "Studio Novantotto", "language": "it"}, status="needs_review")
        rc13_ckpt = upg_home / "jobs" / rc13_job_id / "wav/0000001.wav"
        rc13_ckpt.parent.mkdir(parents=True)
        rc13_ckpt.write_bytes(b"RIFF-preserved-rc18-checkpoint")

        upg_stage.mkdir(parents=True)
        subprocess.run(["/usr/bin/ditto", str(APP_BUNDLE), str(upg_stage / "Audiobook Studio 98.app")], check=True)
        shutil.copy2(ROOT / "installer/Install Audiobook Studio 98.command", upg_stage / "Install Audiobook Studio 98.command")

        upg_env = {
            **os.environ,
            "STUDIO98_INSTALL_DIR": str(upg_apps),
            "STUDIO98_HOME": str(upg_home),
            "STUDIO98_NONINTERACTIVE": "1",
            "STUDIO98_NO_OPEN": "1",
        }
        upg_proc = subprocess.run(
            ["/bin/bash", str(upg_stage / "Install Audiobook Studio 98.command")],
            env=upg_env, capture_output=True, text=True, timeout=60,
        )
        assert upg_proc.returncode == 0, upg_proc.stderr
        rollback_zips = list((upg_home / "rollbacks").glob("Audiobook-Studio-98-rollback-1.0.0-rc18-*.zip"))
        loose_apps = list(upg_apps.glob("*.app"))
        installed_ver = subprocess.check_output(
            ["/usr/libexec/PlistBuddy", "-c", "Print :StudioReleaseVersion", str(upg_apps / "Audiobook Studio 98.app/Contents/Info.plist")],
            text=True,
        ).strip()
        assert len(rollback_zips) == 1 and rollback_zips[0].stat().st_size > 0
        assert len(loose_apps) == 1 and loose_apps[0].name == "Audiobook Studio 98.app"
        assert installed_ver == RELEASE_VERSION

        # Boot Beta 1 controller against upgraded RC18 STUDIO98_HOME -> verifies migration & preservation
        upg_client = ControllerClient(upg_home, upg_base / "Desktop")
        try:
            upg_client.start()
            st_uj, u_jobs = upg_client.request("GET", "/api/v1/jobs")
            assert st_uj == 200 and any(j["jobId"] == rc13_job_id for j in u_jobs["jobs"])
            assert (upg_home / "hosts.json").is_file()
            assert not (upg_home / "runtime/remote.ready").exists()
            assert rc13_ckpt.read_bytes() == b"RIFF-preserved-rc18-checkpoint"
        finally:
            upg_client.stop()
            shutil.rmtree(upg_stage, ignore_errors=True)
            shutil.rmtree(upg_apps, ignore_errors=True)

        results["scenarios"]["H_rc18_upgrade_and_zip_rollback"] = {
            "passed": True,
            "environment": "packaged_installer_and_controller",
            "rollbackZip": rollback_zips[0].name,
            "installedVersion": installed_ver,
            "preservedJobId": rc13_job_id,
            "preservedCheckpoint": True,
        }
        print("[PASS] Scenario H: RC18 upgrade migration, job/checkpoint preservation, and ZIP rollback", flush=True)

        # =====================================================================
        # SCENARIOS I & J: Real Italian (`This Mac`) and English (`Remote SSH Mac`)
        # Audiobook Conversions + Active Job Survival Across Host Switch & Restart
        # =====================================================================
        it_epub = build_two_chapter_epub(
            title="Piccola Cronaca Italiana",
            author="Studio Novantotto",
            language="it",
            chapters=[
                ("Capitolo Primo", "Il mare calmo rifletteva le luci della sera lungo il porto silenzioso."),
                ("Capitolo Secondo", "All'alba il vento leggero apriva una nuova giornata luminosa e serena."),
            ],
        )
        en_epub = build_two_chapter_epub(
            title="Harbour Morning Notes",
            author="Studio Ninety Eight",
            language="en",
            chapters=[
                ("Chapter One", "Calm morning light drifted quietly across the stone harbour wall."),
                ("Chapter Two", "A gentle breeze carried the clear sound of distant bells over the water."),
            ],
        )

        # Check available Italian narrators (use Gravitas if optional Praat DSP is installed, else Original)
        _, nar_res = client.request("GET", "/api/v1/narrators?language=it")
        it_narrators = nar_res.get("narrators", [])
        it_chosen = "gravitas" if any(n["id"] == "gravitas" and n.get("available") for n in it_narrators) else "original"

        # 1. Select This Mac & convert Italian EPUB
        client.request("POST", "/api/v1/hosts/select", {"hostId": "local"})
        ct_it, body_it = encode_multipart(
            [("language", "it"), ("narrator", it_chosen), ("hostId", "local"), ("title", "Piccola Cronaca Italiana"), ("author", "Studio Novantotto")],
            ("piccola_cronaca.epub", it_epub, "application/epub+zip"),
        )
        t_it0 = time.monotonic()
        st_up_it, up_it = client.request("POST", "/api/v1/uploads", body=body_it, content_type=ct_it)
        assert st_up_it == 201, up_it
        it_job_id = up_it["jobId"]

        st_an_it, an_it = client.request("GET", f"/api/v1/jobs/{it_job_id}/analysis")
        assert st_an_it == 200 and an_it["analysis"]["completeness_verified"] is True, an_it
        assert len(an_it["analysis"]["chapters"]) == 2

        st_go_it, _ = client.request("POST", "/api/v1/jobs", {
            "uploadId": it_job_id,
            "analysisSha256": an_it["metadata"]["analysisSha256"],
        })
        assert st_go_it == 202
        done_it = wait_for_job_completion(client, it_job_id, timeout_s=420.0)
        it_elapsed = round(time.monotonic() - t_it0, 2)
        it_m4b = Path(done_it["delivery"]["outputPath"])
        assert it_m4b.is_file() and it_m4b.parent == client_desktop
        assert hashlib.sha256(it_m4b.read_bytes()).hexdigest() == done_it["delivery"]["sha256"]
        it_probe = probe_m4b(it_m4b)
        it_audio = [s for s in it_probe["streams"] if s.get("codec_type") == "audio"]
        assert len(it_audio) == 1 and it_audio[0]["codec_name"] == "aac" and len(it_probe.get("chapters", [])) == 2, it_probe

        # Check available English narrators on the selected Remote OpenSSH host
        client.request("POST", "/api/v1/hosts/select", {"hostId": remote_id})
        _, en_nar_res = client.request("GET", "/api/v1/narrators?language=en")
        en_narrators = en_nar_res.get("narrators", [])
        en_chosen = next(
            (cand for cand in ("casual_female", "neutral_male") if any(n["id"] == cand and n.get("available") for n in en_narrators)),
            "neutral_male",
        )

        # 2. Upload & start English EPUB on Remote OpenSSH Mac,
        #    then IMMEDIATELY switch host back to `local` AND restart the client controller (Scenario J!)
        ct_en, body_en = encode_multipart(
            [("language", "en"), ("narrator", en_chosen), ("hostId", remote_id), ("title", "Harbour Morning Notes"), ("author", "Studio Ninety Eight")],
            ("harbour_notes.epub", en_epub, "application/epub+zip"),
        )
        t_en0 = time.monotonic()
        st_up_en, up_en = client.request("POST", "/api/v1/uploads", body=body_en, content_type=ct_en)
        assert st_up_en == 201, up_en
        en_job_id = up_en["jobId"]

        st_an_en, an_en = client.request("GET", f"/api/v1/jobs/{en_job_id}/analysis")
        assert st_an_en == 200 and an_en["analysis"]["completeness_verified"] is True, an_en
        assert len(an_en["analysis"]["chapters"]) == 2

        st_go_en, _ = client.request("POST", "/api/v1/jobs", {
            "uploadId": en_job_id,
            "analysisSha256": an_en["metadata"]["analysisSha256"],
        })
        assert st_go_en == 202

        # Scenario J: While remote job is running over SSH, switch client's selectedHostId to 'local'
        # AND restart the client controller process!
        st_sw_j, _ = client.request("POST", "/api/v1/hosts/select", {"hostId": "local"})
        assert st_sw_j == 200
        client.stop()
        time.sleep(0.5)
        client.start()

        # Confirm active remote job survived client restart AND host switch, and delivers verified M4B over SSH!
        _, health_j = client.request("GET", "/api/v1/health")
        assert health_j["hostId"] == "local"
        done_en = wait_for_job_completion(client, en_job_id, timeout_s=420.0)
        en_elapsed = round(time.monotonic() - t_en0, 2)
        en_m4b = Path(done_en["delivery"]["outputPath"])
        assert en_m4b.is_file() and en_m4b.parent == client_desktop
        assert hashlib.sha256(en_m4b.read_bytes()).hexdigest() == done_en["delivery"]["sha256"]
        assert done_en["hostId"] == remote_id
        en_probe = probe_m4b(en_m4b)
        en_audio = [s for s in en_probe["streams"] if s.get("codec_type") == "audio"]
        assert len(en_audio) == 1 and en_audio[0]["codec_name"] == "aac" and len(en_probe.get("chapters", [])) == 2, en_probe

        # Verify unified library contains BOTH verified audiobooks (1 local IT, 1 remote SSH EN)
        _, final_lib = client.request("GET", "/api/v1/library")
        lib_ids = {item["id"] for item in final_lib["items"]}
        assert {it_job_id, en_job_id}.issubset(lib_ids)

        results["scenarios"]["I_real_italian_and_english_audiobook_conversion"] = {
            "passed": True,
            "italian": {
                "host": "local (This Mac)",
                "narrator": it_chosen,
                "jobId": it_job_id,
                "chapters": 2,
                "durationSeconds": round(done_it["artifact"]["durationSeconds"], 2),
                "sizeBytes": it_m4b.stat().st_size,
                "sha256": done_it["delivery"]["sha256"],
                "elapsedSeconds": it_elapsed,
                "m4bValidated": bool(it_probe),
            },
            "english": {
                "host": f"{remote_id} (Real OpenSSH)",
                "narrator": en_chosen,
                "jobId": en_job_id,
                "chapters": 2,
                "durationSeconds": round(done_en["artifact"]["durationSeconds"], 2),
                "sizeBytes": en_m4b.stat().st_size,
                "sha256": done_en["delivery"]["sha256"],
                "elapsedSeconds": en_elapsed,
                "m4bValidated": bool(en_probe),
            },
        }
        results["scenarios"]["J_active_job_survives_host_switch_and_client_restart"] = {
            "passed": True,
            "environment": "real_openssh_and_controller_restart",
            "selectedHostAfterRestart": health_j["hostId"],
            "remoteJobHostId": done_en["hostId"],
            "bothBooksInVerifiedLibrary": True,
        }
        print("[PASS] Scenarios I & J: Real IT + EN Voxtral conversions, SSH delivery & active job survival", flush=True)

    finally:
        client.stop()
        sshd.stop()
        shutil.rmtree(base_tmp, ignore_errors=True)

    results["protectedServicesAfter"] = check_protected_ports()
    assert results["protectedServicesAfter"] == results["protectedServicesBefore"]
    results["allPassed"] = all(s.get("passed") is True for s in results["scenarios"].values())

    output_json_path.parent.mkdir(parents=True, exist_ok=True)
    output_json_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"==> ALL 10 ACCEPTANCE SCENARIOS (A-J) PASSED! Results written to {output_json_path}", flush=True)
    return results


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/rc14_acceptance_results.json")
    # Prepend verified native bin (ffprobe/ffmpeg) so verify_m4b in the harness can inspect delivered M4Bs
    os.environ["PATH"] = f"{LIVE_SHARED_HOME / 'runtime/native/bin'}:{os.environ.get('PATH', '')}"
    run_all_scenarios(out)
