"""RC16 end-to-end regression tests:
1. HTTP API framing for POST /api/v1/hosts/local/low-memory-profile (fixing RC15 HTTP 400).
2. Persistent localQuantization='4bit' across restarts and Retry Qualification (never reverting to 6bit).
3. Complete 4-bit download -> SHA-256 verification -> setup.log -> 4-bit qualification -> qualification.json.
4. Build-aware HTTP cache-busting headers (?v=<buildId>, X-Studio98-Build, __STUDIO98_CONTROLLER_BUILD__).
5. Diagnostic CLI fallback (installer/studio provision-4bit).
"""
from __future__ import annotations

import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from studio98 import api, broker, hosts, qualify, runtime  # noqa: E402
from studio98.provisioning import ProvisioningManager, inspect_local_environment  # noqa: E402
from studio98.transport import LocalSubprocessTransport  # noqa: E402
from studio98.version import PROTOCOL_VERSION, RELEASE_VERSION, build_identifier  # noqa: E402


class _MockModelMirror(BaseHTTPRequestHandler):
    payloads: dict[str, bytes] = {}

    def log_message(self, *_args):
        return

    def do_GET(self):
        data = type(self).payloads.get(self.path)
        if data is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class RC16LowMemory4BitE2ETests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / "runtime").mkdir(parents=True, exist_ok=True)
        (self.home / "jobs").mkdir(parents=True, exist_ok=True)
        self.token = "test-token-studio98-rc16-e2e-0123456789"

    def tearDown(self):
        self.tmp.cleanup()

    def _start_server(self, svc):
        server = api.create_server(svc, port=0, token=self.token, ui_root=ROOT / "ui")
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        return server, thread

    def _req(self, port: int, method: str, path: str, body: bytes | None = None, content_type: str | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Host": f"127.0.0.1:{port}",
            "Origin": f"http://127.0.0.1:{port}",
        }
        if content_type:
            headers["Content-Type"] = content_type
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        hdrs = dict(resp.getheaders())
        conn.close()
        return resp.status, hdrs, data

    def test_01_http_low_memory_profile_route_accepts_json_and_persists_4bit_across_restart(self):
        mgr = ProvisioningManager(root=ROOT, home=self.home)
        local_tr = LocalSubprocessTransport(ROOT, self.home / "jobs", home=self.home)
        svc = broker.Broker(local_tr, self.home / "Desktop", self.home / "cache", home=self.home, provisioner=mgr)
        server, thread = self._start_server(svc)
        try:
            with mock.patch.object(mgr, "start_local_provision", return_value={"hostId": "local", "active": True, "state": "downloading_models", "quantization": "4bit"}) as mock_prov:
                # Real HTTP POST through validate_request() — previously failed with HTTP 400 invalid_framing!
                st, _hdrs, raw = self._req(
                    server.server_port,
                    "POST",
                    "/api/v1/hosts/local/low-memory-profile",
                    body=json.dumps({"confirmQuantization": "4bit"}).encode("utf-8"),
                    content_type="application/json",
                )
                self.assertEqual(st, 202, raw)
                payload = json.loads(raw)
                self.assertEqual(payload["selectedQuantization"], "4bit")
                mock_prov.assert_called_once_with(low_memory_4bit=True)

            # Confirm persistence in hosts.json across restart!
            reloaded = hosts.load_registry(self.home / "hosts.json")
            self.assertEqual(reloaded["localQuantization"], "4bit")

            # Restart broker and verify Retry Qualification defaults to persisted 4bit (never reverts to 6bit)!
            mgr2 = ProvisioningManager(root=ROOT, home=self.home)
            svc2 = broker.Broker(local_tr, self.home / "Desktop", self.home / "cache", home=self.home, provisioner=mgr2)
            with mock.patch.object(mgr2, "start_local_qualification", return_value={"hostId": "local", "active": True, "state": "qualifying", "quantization": "4bit"}) as mock_qual:
                res_q = svc2.rpc({"op": "qualify-local", "async": True})
                self.assertEqual(res_q["operation"]["quantization"], "4bit")
                mock_qual.assert_called_once_with(quantization="4bit")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_02_build_aware_cache_busting_headers_and_boot_metadata(self):
        mgr = ProvisioningManager(root=ROOT, home=self.home)
        local_tr = LocalSubprocessTransport(ROOT, self.home / "jobs", home=self.home)
        svc = broker.Broker(local_tr, self.home / "Desktop", self.home / "cache", home=self.home, provisioner=mgr)
        server, thread = self._start_server(svc)
        try:
            st_idx, hdrs_idx, raw_idx = self._req(server.server_port, "GET", "/")
            self.assertEqual(st_idx, 200)
            html = raw_idx.decode("utf-8")
            bid = build_identifier()
            self.assertIn(f"./src/main.js?v={bid}", html)
            self.assertIn(f"./src/styles/win98-vaporwave.css?v={bid}", html)
            self.assertIn(f"/__studio98_boot.js?v={bid}", html)
            self.assertIn("no-store", hdrs_idx.get("Cache-Control", ""))
            self.assertEqual(hdrs_idx.get("X-Studio98-Build"), bid)

            st_boot, _hdrs_b, raw_boot = self._req(server.server_port, "GET", "/__studio98_boot.js")
            self.assertEqual(st_boot, 200)
            boot_js = raw_boot.decode("utf-8")
            self.assertIn("__STUDIO98_CONTROLLER_BUILD__", boot_js)
            self.assertIn(RELEASE_VERSION, boot_js)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_03_4bit_download_verify_setup_log_and_qualification_json(self):
        # Create fake pinned 4-bit manifest served from local HTTP mirror
        payload = b"studio98-4bit-verified-model-weights-" * 4096
        digest = hashlib.sha256(payload).hexdigest()
        lowmem_manifest = self.home / "models-lowmem.json"
        lowmem_manifest.write_text(json.dumps([{
            "name": "Voxtral 4B TTS 4-bit",
            "repo": "mlx-community/Voxtral-4B-TTS-2603-mlx-4bit",
            "revision": "f98fc91b9cb5adc7dab56102c690458276c14c6a",
            "files": [{"path": "model.safetensors", "bytes": len(payload), "sha256": digest}],
        }]), encoding="utf-8")

        _MockModelMirror.payloads = {
            "/mlx-community--Voxtral-4B-TTS-2603-mlx-4bit/f98fc91b9cb5adc7dab56102c690458276c14c6a/model.safetensors": payload,
        }
        mirror = ThreadingHTTPServer(("127.0.0.1", 0), _MockModelMirror)
        mirror_port = mirror.server_address[1]
        m_thread = threading.Thread(target=mirror.serve_forever, daemon=True)
        m_thread.start()
        try:
            # 1. Run provision.py --low-memory-4bit against the mirror
            from installer import provision
            with mock.patch.object(provision, "MODELS_LOWMEM", lowmem_manifest), \
                 mock.patch.dict(os.environ, {"STUDIO98_HOME": str(self.home), "STUDIO98_MODEL_MIRROR": f"http://127.0.0.1:{mirror_port}"}):
                changed, verified = provision.models(lowmem_only=True)
                self.assertTrue(changed)
                self.assertEqual(verified[0]["repo"], "mlx-community/Voxtral-4B-TTS-2603-mlx-4bit")
                provision._write_models_ready(verified, filename="models-lowmem.ready")

            # Verify SHA-256 on disk
            dest = self.home / "models/mlx-community--Voxtral-4B-TTS-2603-mlx-4bit/f98fc91b9cb5adc7dab56102c690458276c14c6a/model.safetensors"
            self.assertTrue(dest.is_file())
            self.assertEqual(hashlib.sha256(dest.read_bytes()).hexdigest(), digest)

            # 2. Run 4-bit qualification and verify qualification.json records 4bit repo & revision
            fake_hw = {
                "appleSilicon": True, "arch": "arm64", "ramGb": 8.0, "diskFreeGb": 40.0,
                "dependenciesReady": True, "modelsReady": True, "localRuntimeReady": False,
                "lowMemory4BitReady": True, "missingModels": [],
                "qualificationRequired": True, "qualified": None, "lowMemoryProfile": False,
                "viable": False, "reason": "Run qualification.",
            }
            seen_codes = []

            def fake_runner(code, _py, _to):
                seen_codes.append(code)
                return {"ok": True, "min_free_pct": 44, "max_swap_delta_mib": 10.0, "peak_mlx_mb": 3890.0}

            with mock.patch("studio98.runtime.hardware_capabilities", return_value=fake_hw):
                q_res = qualify.run_qualification(
                    self.home / "qualification.json",
                    stage_runner=fake_runner,
                    quantization="4bit",
                    home=self.home,
                )
            self.assertTrue(q_res["passed"])
            self.assertEqual(q_res["quantizationTier"], "4bit")
            self.assertEqual(q_res["profileId"], "voxtral-low-memory-4bit")
            self.assertEqual(q_res["modelRepo"], "mlx-community/Voxtral-4B-TTS-2603-mlx-4bit")
            self.assertEqual(q_res["modelRevision"], "f98fc91b9cb5adc7dab56102c690458276c14c6a")
            self.assertEqual(q_res["cacheBytes"], 32 * 1024**2)
            # Confirm Stage 1 & Stage 3 scripts actually loaded the 4-bit repo, NOT 6-bit!
            self.assertIn("Voxtral-4B-TTS-2603-mlx-4bit", seen_codes[0])
            self.assertIn("Voxtral-4B-TTS-2603-mlx-4bit", seen_codes[2])
            self.assertNotIn("Voxtral-4B-TTS-2603-mlx-6bit", seen_codes[0])

            # 3. Verify setup.log helper writes auditable trace
            mgr = ProvisioningManager(root=ROOT, home=self.home)
            mgr._append_setup_log("Verified 4-bit download and qualification")
            log_text = (self.home / "setup.log").read_text(encoding="utf-8")
            self.assertIn("Verified 4-bit download and qualification", log_text)
        finally:
            mirror.shutdown()
            mirror.server_close()
            m_thread.join(timeout=2)

    def test_04_diagnostic_cli_provision_4bit_subcommand_exists(self):
        proc = subprocess.run(
            [str(ROOT / "installer/studio"), "provision-4bit", "--help"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--skip-qualify", proc.stdout)
        self.assertEqual(RELEASE_VERSION, "1.0.0-beta.1")
        self.assertEqual(PROTOCOL_VERSION, 19)


if __name__ == "__main__":
    unittest.main()
