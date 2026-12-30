"""Regression tests for multi-host registry, hardware viability, and per-job host isolation."""
import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from studio98 import api, broker, cli, hosts, runtime, store as store_mod  # noqa: E402
from studio98.transport import LocalTransport  # noqa: E402
from tests.test_studio98_http_multipart import build_minimal_epub, encode_multipart  # noqa: E402


class MultiHostTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.local_store = store_mod.Store(self.root / "local_jobs")
        self.remote_store = store_mod.Store(self.root / "remote_jobs")
        self.epub_bytes = build_minimal_epub(self.root / "book.epub")

        def make_endpoint(st):
            def endpoint(request, body):
                return cli.wire_reply(cli.dispatch(st, request, body, activate=lambda _s: None))
            return LocalTransport(endpoint)

        self.registry = {
            "selectedHostId": "local",
            "remoteHosts": [{"id": "remote:macmini", "label": "Mac mini", "sshHost": "macmini", "remoteRepo": "/opt/studio98"}],
        }
        self.transports = {
            "local": make_endpoint(self.local_store),
            "remote:macmini": make_endpoint(self.remote_store),
        }
        self.broker = broker.Broker(
            self.transports["local"],
            self.root / "Desktop",
            self.root / "cache",
            transports=self.transports,
            registry=self.registry,
            hosts_path=self.root / "hosts.json",
        )
        ui = self.root / "ui"
        ui.mkdir(parents=True, exist_ok=True)
        (ui / "index.html").write_text("<html></html>")
        self.server = api.create_server(self.broker, port=0, token="test-token-studio98-multihost-012345", ui_root=ui)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.port = self.server.server_port

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    def _req(self, method: str, path: str, body: bytes | None = None, content_type: str | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Authorization": "Bearer test-token-studio98-multihost-012345", "Host": f"127.0.0.1:{self.port}"}
        if content_type:
            headers["Content-Type"] = content_type
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def test_8gb_hardware_requires_qualification_and_supports_pass_or_abort(self):
        from studio98 import profiles, qualify

        qual_file = self.root / "qualification.json"
        fake_hw_base = {
            "appleSilicon": True, "arch": "arm64", "ramGb": 8.0, "diskFreeGb": 40.0,
            "localRuntimeReady": True, "modelsReady": True, "missingModels": [],
            "qualificationRequired": True, "qualified": None, "lowMemoryProfile": False,
            "viable": False, "reason": "Qualification required.",
        }

        empty_models = self.root / "no_models.json"
        empty_models.write_text("[]")
        # 1. Before qualification: 8 GB MacBook Air is marked qualificationRequired=True (not permanently blocked)
        with mock.patch("studio98.runtime.platform.machine", return_value="arm64"), \
             mock.patch("studio98.runtime.output", return_value="8589934592"), \
             mock.patch("studio98.runtime.sample_host", return_value={"free_pct": 45, "swap_mib": 128.0}), \
             mock.patch("studio98.runtime.MODELS", empty_models), \
             mock.patch("studio98.runtime.RUNTIME", self.root), \
             mock.patch("studio98.runtime.Path.is_file", return_value=True), \
             mock.patch("studio98.qualify.load_qualification", return_value=None):
            hw = runtime.hardware_capabilities()
        self.assertEqual(hw["ramGb"], 8.0)
        self.assertTrue(hw["qualificationRequired"])
        self.assertFalse(hw["viable"])

        # 2. Passing 3-stage sequential benchmark enables low-memory 64 MiB profile
        def ok_runner(code, py, timeout_s=180):
            return {"min_free_pct": 38, "max_swap_delta_mib": 96.0}

        with mock.patch("studio98.runtime.hardware_capabilities", return_value=fake_hw_base):
            res = qualify.run_qualification(qual_file, stage_runner=ok_runner)
        self.assertTrue(res["passed"])
        self.assertTrue(res["lowMemoryProfile"])
        self.assertEqual(res["cacheBytes"], 64 * 1024**2)
        self.assertIn("stage3_sustained", res["stages"])
        self.assertEqual(profiles.profile("it", low_memory=True)["settings"]["cache_bytes"], 64 * 1024**2)

        # 3. Memory pressure GateStop aborts cleanly and retains remote-only explanation
        def fail_runner(code, py, timeout_s=180):
            raise runtime.GateStop("Memory pressure or swap growth reached the Studio limit.")

        with mock.patch("studio98.runtime.hardware_capabilities", return_value=fake_hw_base):
            res_fail = qualify.run_qualification(qual_file, stage_runner=fail_runner)
        self.assertFalse(res_fail["passed"])
        self.assertIn("Stage 1", res_fail["reason"])

    def test_legacy_config_migration_and_simultaneous_per_job_host_isolation(self):
        cfg_file = self.root / "config.json"
        cfg_file.write_text(json.dumps({"sshHost": "macmini", "backendRepoPath": "/opt/studio98"}))
        migrated = hosts.load_registry(self.root / "missing_hosts.json", cfg_file)
        self.assertEqual(migrated["selectedHostId"], "remote:macmini")
        self.assertEqual(migrated["remoteHosts"][0]["sshHost"], "macmini")

        healthy_hw = {"appleSilicon": True, "arch": "arm64", "ramGb": 16.0, "diskFreeGb": 50.0,
                      "localRuntimeReady": True, "modelsReady": True, "missingModels": [], "viable": True, "reason": "Ready."}
        ready_verdict = {"ready": True, "state": "ready", "conversionEnabled": True, "selectedQuantization": "6bit", "dependenciesReady": True, "selectedWeightsReady": True, "missingComponents": []}
        with mock.patch("studio98.broker.hardware_capabilities", return_value=healthy_hw), mock.patch("studio98.provisioning.assess_host_readiness", return_value=ready_verdict):
            # 1. Upload job on local host
            ct1, body1 = encode_multipart([("language", "it"), ("hostId", "local"), ("title", "Local Book")], ("local.epub", self.epub_bytes))
            st, raw = self._req("POST", "/api/v1/uploads", body=body1, content_type=ct1)
            self.assertEqual(st, 201, raw)
            local_job = json.loads(raw)
            self.assertEqual(local_job["hostId"], "local")

            # 2. Switch active host to remote:macmini and upload remote job
            st, raw = self._req("POST", "/api/v1/hosts/select", body=json.dumps({"hostId": "remote:macmini"}).encode("utf-8"), content_type="application/json")
            self.assertEqual(st, 200, raw)
            self.assertEqual(json.loads(raw)["selectedHostId"], "remote:macmini")

            ct2, body2 = encode_multipart([("language", "en"), ("hostId", "remote:macmini"), ("title", "Remote Book")], ("remote.epub", self.epub_bytes))
            st, raw = self._req("POST", "/api/v1/uploads", body=body2, content_type=ct2)
            self.assertEqual(st, 201, raw)
            remote_job = json.loads(raw)
            self.assertEqual(remote_job["hostId"], "remote:macmini")

            # 3. Simultaneous job visibility & per-job routing even after switching back to local
            st, _ = self._req("POST", "/api/v1/hosts/select", body=json.dumps({"hostId": "local"}).encode("utf-8"), content_type="application/json")
            self.assertEqual(st, 200)
            st, raw = self._req("GET", "/api/v1/jobs")
            self.assertEqual(st, 200)
            jobs = json.loads(raw)["jobs"]
            by_id = {j["jobId"]: j for j in jobs}
            self.assertEqual(by_id[local_job["jobId"]]["hostId"], "local")
            self.assertEqual(by_id[remote_job["jobId"]]["hostId"], "remote:macmini")

            # Remote job analysis still routes to remote_store, not local_store
            st, raw = self._req("GET", f"/api/v1/jobs/{remote_job['jobId']}/analysis")
            self.assertEqual(st, 200, raw)
            self.assertEqual(json.loads(raw)["metadata"]["title"], "Remote Book")

    def test_remote_only_8gb_transition_to_local_and_this_mac_always_selectable(self):
        uninstalled_hw = {
            "appleSilicon": True, "arch": "arm64", "ramGb": 8.0, "diskFreeGb": 40.0,
            "localRuntimeReady": False, "modelsReady": False, "missingModels": ["Voxtral"],
            "qualificationRequired": False, "qualified": None, "lowMemoryProfile": False,
            "viable": False, "reason": "Local Voxtral runtime or pinned models are not installed.",
        }
        qualified_hw = {
            **uninstalled_hw,
            "localRuntimeReady": True, "modelsReady": True, "missingModels": [],
            "qualificationRequired": False, "qualified": True, "lowMemoryProfile": True,
            "viable": True, "reason": "Qualified for sequential low-memory local synthesis (8.0 GB RAM).",
        }
        with mock.patch("studio98.broker.hardware_capabilities", return_value=uninstalled_hw):
            # 1. Fresh remote-only: This Mac is visible and selectable even when unready
            st, raw = self._req("POST", "/api/v1/hosts/select", body=json.dumps({"hostId": "local"}).encode("utf-8"), content_type="application/json")
            self.assertEqual(st, 200, raw)
            body = json.loads(raw)
            self.assertEqual(body["selectedHostId"], "local")
            local_entry = next(h for h in body["hosts"] if h["id"] == "local")
            remote_entry = next(h for h in body["hosts"] if h["id"] == "remote:macmini")
            self.assertFalse(local_entry["viable"])
            self.assertEqual(remote_entry["id"], "remote:macmini")

            # 2. Attempting upload while local is unready fails cleanly (conversion blocked, not host selection)
            ct, payload = encode_multipart([("language", "it"), ("hostId", "local")], ("b.epub", self.epub_bytes))
            st, _ = self._req("POST", "/api/v1/uploads", body=payload, content_type=ct)
            self.assertNotEqual(st, 201)

        # 3. After GUI local install + qualification, local upload succeeds while remote host remains intact
        ready_8gb = {"ready": True, "state": "ready", "conversionEnabled": True, "selectedQuantization": "6bit", "lowMemoryProfile": True, "dependenciesReady": True, "selectedWeightsReady": True, "missingComponents": []}
        with mock.patch("studio98.broker.hardware_capabilities", return_value=qualified_hw), mock.patch("studio98.provisioning.assess_host_readiness", return_value=ready_8gb):
            ct, payload = encode_multipart([("language", "it"), ("hostId", "local"), ("title", "8GB Local")], ("b.epub", self.epub_bytes))
            st, raw = self._req("POST", "/api/v1/uploads", body=payload, content_type=ct)
            self.assertEqual(st, 201, raw)
            self.assertEqual(json.loads(raw)["hostId"], "local")
            st, raw = self._req("GET", "/api/v1/hosts")
            self.assertEqual(len(json.loads(raw)["hosts"]), 2)


if __name__ == "__main__":
    unittest.main()
