"""RC14 regression & integration tests: version authority, 12-state host lifecycle,
resumable/fault-tolerant installation (Section 8), RC13 upgrade migration, and ZIP rollbacks."""
from __future__ import annotations

import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from installer import provision  # noqa: E402
from studio98 import api, broker, cli, hosts, profiles, store as store_mod  # noqa: E402
from studio98.provisioning import ProvisioningManager, build_backend_archive, inspect_local_environment  # noqa: E402
from studio98.transport import LocalSubprocessTransport, LocalTransport, TransportError  # noqa: E402
from studio98.version import PROTOCOL_VERSION, RELEASE_VERSION, evaluate_backend_compatibility  # noqa: E402


class _FlakyRangeHandler(BaseHTTPRequestHandler):
    """Serves a deterministic binary payload, dropping the first connection halfway
    and honoring HTTP Range requests on resumption."""
    payload = b"Studio98-Verified-Model-Weights-" * 16384  # 512 KiB
    attempts = 0
    seen_ranges: list[str | None] = []

    def log_message(self, *_args):
        return

    def do_GET(self):
        type(self).attempts += 1
        range_hdr = self.headers.get("Range")
        type(self).seen_ranges.append(range_hdr)
        data = type(self).payload
        total = len(data)

        if type(self).attempts == 1 and not range_hdr:
            # Drop mid-stream after writing half the bytes
            half = total // 2
            self.send_response(200)
            self.send_header("Content-Length", str(total))
            self.end_headers()
            self.wfile.write(data[:half])
            self.wfile.flush()
            self.close_connection = True
            return

        start = 0
        if range_hdr:
            m = re.fullmatch(r"bytes=(\d+)-", range_hdr)
            if m:
                start = int(m.group(1))
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{total - 1}/{total}")
                self.send_header("Content-Length", str(total - start))
                self.end_headers()
                self.wfile.write(data[start:])
                return

        self.send_response(200)
        self.send_header("Content-Length", str(total))
        self.end_headers()
        self.wfile.write(data)


class RC14ConsolidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_single_authoritative_version_across_all_components(self):
        version_file = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        self.assertEqual(version_file, "1.0.0-beta.3")
        self.assertEqual(RELEASE_VERSION, version_file)
        self.assertEqual(profiles.BACKEND_VERSION, version_file)

        build_info_js = (ROOT / "ui/src/buildInfo.js").read_text(encoding="utf-8")
        self.assertIn(f"export const FRONTEND_VERSION = '{version_file}';", build_info_js)
        self.assertIn(f"export const PROTOCOL_VERSION = {PROTOCOL_VERSION};", build_info_js)
        adapter_js = (ROOT / "ui/src/api/backendAdapter.js").read_text(encoding="utf-8")
        self.assertIn("FRONTEND_VERSION as RELEASE_VERSION", adapter_js)

        # Compatibility gate rejects legacy repo, dev repo, and RC13 backend
        self.assertFalse(evaluate_backend_compatibility(
            RELEASE_VERSION,
            backend_path="/Users/x/Projects/Audiobook-Studio-98-Public",
            capabilities={"narrators": True, "narratorPreview": True, "protocolVersion": PROTOCOL_VERSION},
        )["compatible"])
        self.assertFalse(evaluate_backend_compatibility(
            RELEASE_VERSION,
            backend_path="/Users/x/Projects/Audiobook-Studio-98",
            capabilities={"narrators": True, "narratorPreview": True, "protocolVersion": PROTOCOL_VERSION},
        )["compatible"])
        rc13_check = evaluate_backend_compatibility(
            "1.0.0-rc13",
            backend_path="/Users/x/Library/Application Support/Studio98 Public/backends/1.0.0-rc13",
            capabilities={"narrators": True, "narratorPreview": True, "protocolVersion": 13},
        )
        self.assertFalse(rc13_check["compatible"])
        self.assertTrue(rc13_check["updateRequired"])

        rc14_check = evaluate_backend_compatibility(
            RELEASE_VERSION,
            backend_path=f"/Users/x/Library/Application Support/Studio98 Public/backends/{RELEASE_VERSION}",
            capabilities={"narrators": True, "narratorPreview": True, "protocolVersion": PROTOCOL_VERSION},
        )
        self.assertTrue(rc14_check["compatible"])

    def test_all_12_canonical_host_lifecycle_states_have_required_metadata(self):
        expected_12 = (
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
        self.assertEqual(hosts.HOST_STATES, expected_12)
        for st in expected_12:
            lc = hosts.build_host_lifecycle(
                st,
                explanation=f"Explanation for {st}",
                action="retry" if st != "ready" else "none",
                action_label="Retry" if st != "ready" else "Ready",
                can_retry=(st != "ready"),
                diagnostics={"probe": st},
            )
            self.assertEqual(lc["state"], st)
            self.assertTrue(lc["stateLabel"])
            self.assertEqual(lc["readyForConversion"], st == "ready")
            self.assertIn("action", lc["nextStep"])
            self.assertEqual(lc["diagnostics"]["probe"], st)

    def test_rc13_config_migration_cleans_obsolete_fields_and_preserves_jobs(self):
        home = self.work / "rc13_home"
        (home / "runtime").mkdir(parents=True)
        (home / "runtime/remote.ready").write_text("")
        cfg_path = home / "config.json"
        cfg_path.write_text(json.dumps({
            "sshHost": "macmini",
            "backendRepoPath": "/Users/demo/Library/Application Support/Studio98 Public/backend/1.0.0-rc13-abc",
            "sshConfigPath": "/tmp/pinned.conf",
            "desktopPath": "~/Desktop/CustomAudio",
        }))
        # Pre-existing RC13 job in SQLite store
        st = store_mod.Store(home / "jobs")
        jid = "a" * 64
        st.insert(jid, {"title": "RC13 Book", "author": "Studio Novantotto", "language": "it"}, status="queued")

        reg = hosts.load_registry(home / "hosts.json", cfg_path)
        self.assertEqual(reg["selectedHostId"], "remote:macmini")
        self.assertEqual(len(reg["remoteHosts"]), 1)
        self.assertEqual(reg["remoteHosts"][0]["sshHost"], "macmini")
        # Obsolete remote.ready deleted and config.json stripped down to desktopPath only
        self.assertFalse((home / "runtime/remote.ready").exists())
        cleaned_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(cleaned_cfg, {"desktopPath": "~/Desktop/CustomAudio"})
        # Existing SQLite job preserved untouched
        self.assertEqual(st.get(jid)["title"], "RC13 Book")

    def test_resumable_http_download_corrupt_repair_hf_cache_reuse_and_disk_check(self):
        # 1. Real HTTP server drops TCP connection mid-download -> resumes from .part offset via HTTP Range
        _FlakyRangeHandler.attempts = 0
        _FlakyRangeHandler.seen_ranges = []
        payload = _FlakyRangeHandler.payload
        digest = hashlib.sha256(payload).hexdigest()
        item = {"path": "weights.safetensors", "bytes": len(payload), "sha256": digest}

        with ThreadingHTTPServer(("127.0.0.1", 0), _FlakyRangeHandler) as srv:
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            url = f"http://127.0.0.1:{srv.server_port}/weights.safetensors"
            target = self.work / "models/test/rev/weights.safetensors"

            orig_block = provision.BLOCK
            orig_sleep = provision.time.sleep
            try:
                provision.BLOCK = 32768
                provision.time.sleep = lambda _s: None
                provision.fetch(url, target, item, lambda _n: None)
            finally:
                provision.BLOCK = orig_block
                provision.time.sleep = orig_sleep
            srv.shutdown()

        self.assertTrue(target.is_file())
        self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), digest)
        self.assertIsNone(_FlakyRangeHandler.seen_ranges[0])
        self.assertEqual(_FlakyRangeHandler.seen_ranges[1], f"bytes={len(payload) // 2}-")

        # 2. Invalid / corrupt model file on disk is detected as 'corrupt' and repaired cleanly
        manifest_path = self.work / "models.json"
        model_entry = {
            "name": "Test Voxtral Snapshot",
            "repo": "test/voxtral",
            "revision": "rev1",
            "files": [item],
        }
        manifest_path.write_text(json.dumps([model_entry]))
        home = self.work / "home"
        corrupt_target = home / "models/test--voxtral/rev1/weights.safetensors"
        corrupt_target.parent.mkdir(parents=True)
        corrupt_target.write_bytes(b"corrupted-bytes")

        old_manifest_env = os.environ.get("STUDIO98_MODELS_MANIFEST")
        os.environ["STUDIO98_MODELS_MANIFEST"] = str(manifest_path)
        try:
            insp_corrupt = inspect_local_environment(home=home, root=ROOT, deep_verify=True)
            self.assertEqual(insp_corrupt["components"]["models"][0]["status"], "corrupt")
            self.assertFalse(insp_corrupt["summary"]["allComponentsReady"])

            # 3. Valid HuggingFace cache snapshot is detected and reused with zero network bytes
            corrupt_target.unlink()
            hf_hub = self.work / "hf_hub"
            hf_file = hf_hub / "models--test--voxtral/snapshots/rev1/weights.safetensors"
            hf_file.parent.mkdir(parents=True)
            hf_file.write_bytes(payload)
            old_hf = os.environ.get("HF_HUB_CACHE")
            os.environ["HF_HUB_CACHE"] = str(hf_hub)
            try:
                insp_cached = inspect_local_environment(home=home, root=ROOT)
                self.assertEqual(insp_cached["components"]["models"][0]["status"], "cached")
                self.assertEqual(insp_cached["components"]["models"][0]["downloadBytes"], 0)
                self.assertTrue(provision.cached_file(model_entry, item, corrupt_target))
                self.assertEqual(hashlib.sha256(corrupt_target.read_bytes()).hexdigest(), digest)
            finally:
                if old_hf is None:
                    os.environ.pop("HF_HUB_CACHE", None)
                else:
                    os.environ["HF_HUB_CACHE"] = old_hf
        finally:
            if old_manifest_env is None:
                os.environ.pop("STUDIO98_MODELS_MANIFEST", None)
            else:
                os.environ["STUDIO98_MODELS_MANIFEST"] = old_manifest_env

        # 4. Insufficient disk space is rejected deterministically before installation starts
        env = dict(os.environ)
        env["STUDIO98_HOME"] = str(self.work / "low_disk_home")
        env["STUDIO98_TEST_FAKE_FREE_KIB"] = "512000"  # 500 MiB free
        check_proc = subprocess.run(
            [str(ROOT / "installer/setup"), "check", "local"],
            env=env, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(check_proc.returncode, 0)
        chk = json.loads(check_proc.stdout.strip())
        self.assertFalse(chk["ok"])
        self.assertIn("Insufficient free disk space", chk["issue"])

        fail_install = subprocess.run(
            [str(ROOT / "installer/setup"), "local", "--accept-licenses"],
            env=env, capture_output=True, text=True, timeout=15,
        )
        self.assertNotEqual(fail_install.returncode, 0)
        self.assertFalse((Path(env["STUDIO98_HOME"]) / "runtime/local.ready").exists())

    def test_remote_deploy_upgrades_obsolete_backend_while_preserving_shared_models_and_jobs(self):
        remote_home = self.work / "remote_mac_home"
        # Simulate pre-existing RC13 installation + jobs + cached model
        old_backend = remote_home / "backend/1.0.0-rc13-oldhash"
        old_backend.mkdir(parents=True)
        (old_backend / "marker.txt").write_text("rc13")
        (remote_home / "models/mlx-community--Voxtral/rev").mkdir(parents=True)
        (remote_home / "models/mlx-community--Voxtral/rev/keep.bin").write_bytes(b"cached-weights")
        remote_store = store_mod.Store(remote_home / "jobs")
        jid = "b" * 64
        remote_store.insert(jid, {"title": "Active Remote Job", "author": "Eco", "language": "it"}, status="queued")

        tgz_bytes, tgz_sha = build_backend_archive(ROOT)
        env = dict(os.environ)
        env["STUDIO98_HOME"] = str(remote_home)
        proc = subprocess.run(
            ["/bin/bash", str(ROOT / "installer/remote-deploy"), tgz_sha],
            input=tgz_bytes,
            env=env,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", errors="replace"))
        out = proc.stdout.decode("utf-8")
        expected_dir = remote_home / "backends" / RELEASE_VERSION
        self.assertIn(f"STUDIO98_PATH={expected_dir}", out)
        self.assertTrue((expected_dir / "installer/studio").is_file())
        self.assertEqual((expected_dir / ".release-version").read_text(encoding="utf-8").strip(), RELEASE_VERSION)

        # Shared models and SQLite jobs survived untouched
        self.assertEqual((remote_home / "models/mlx-community--Voxtral/rev/keep.bin").read_bytes(), b"cached-weights")
        self.assertEqual(remote_store.get(jid)["title"], "Active Remote Job")

        # Re-running remote-deploy with identical SHA-256 is idempotent
        proc2 = subprocess.run(
            ["/bin/bash", str(ROOT / "installer/remote-deploy"), tgz_sha],
            input=tgz_bytes,
            env=env,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(proc2.returncode, 0)

    def test_offline_remote_relaunch_never_enters_preview_mode_and_keeps_host_switching(self):
        home = self.work / "offline_client_home"
        local_store = store_mod.Store(home / "jobs")
        fallback = broker.local_transport(local_store)
        local_tr = LocalSubprocessTransport(ROOT, home / "jobs", home=home, fallback=fallback)

        class OfflineSSH:
            host = "offline-air.local"
            repo = f"/Users/air/Library/Application Support/Studio98 Public/backends/{RELEASE_VERSION}"

            def rpc(self, _req, _body=None):
                raise TransportError("SSH connection to offline-air.local timed out")

        reg = {
            "selectedHostId": "remote:offline-air.local",
            "localConfigured": False,
            "remoteHosts": [{
                "id": "remote:offline-air.local",
                "label": "MacBook Air",
                "sshHost": "offline-air.local",
                "backendPath": OfflineSSH.repo,
                "remoteRepo": OfflineSSH.repo,
            }],
        }
        svc = broker.Broker(
            OfflineSSH(),
            self.work / "Desktop",
            home / "delivery",
            transports={"local": local_tr, "remote:offline-air.local": OfflineSSH()},
            registry=reg,
            hosts_path=home / "hosts.json",
            home=home,
        )
        ui_dir = self.work / "ui"
        ui_dir.mkdir()
        (ui_dir / "index.html").write_text("<html></html>")
        token = "rc14-offline-test-token-0123456789"
        with api.create_server(svc, port=0, token=token, ui_root=ui_dir) as srv:
            t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            t.start()
            conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=10)
            hdrs = {"Authorization": f"Bearer {token}", "Host": f"127.0.0.1:{srv.server_port}"}

            # 1. Health succeeds (HTTP 200) reporting controllerConnected=True & hostState='offline'
            conn.request("GET", "/api/v1/health", headers=hdrs)
            resp = conn.getresponse()
            health = json.loads(resp.read())
            self.assertEqual(resp.status, 200)
            self.assertTrue(health["controllerConnected"])
            self.assertFalse(health["ready"])
            self.assertEqual(health["hostState"], "offline")

            # 2. Library returns 0 items (never fake demo books!)
            conn.request("GET", "/api/v1/library", headers=hdrs)
            resp = conn.getresponse()
            lib = json.loads(resp.read())
            self.assertEqual(lib["items"], [])

            # 3. Switching back to This Mac succeeds immediately while remote is offline
            conn.request(
                "POST",
                "/api/v1/hosts/select",
                body=json.dumps({"hostId": "local"}).encode("utf-8"),
                headers={**hdrs, "Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            switched = json.loads(resp.read())
            self.assertEqual(resp.status, 200)
            self.assertEqual(switched["selectedHostId"], "local")
            local_host = next(h for h in switched["hosts"] if h["id"] == "local")
            self.assertEqual(local_host["state"], "installation_required")
            conn.close()
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
