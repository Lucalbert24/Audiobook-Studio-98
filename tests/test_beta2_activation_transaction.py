"""Real-filesystem tests for target-owned installer/activation transaction, recovery idempotency, and admission exclusion."""
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from studio98 import cli, hosts, provisioning as prov, version
from studio98.store import Store
from studio98.text import atomic_json, sha

ROOT = Path(__file__).resolve().parents[1]
ACTIVATION_HELPER = ROOT / "installer" / "activation"


def _run_activation(home: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "STUDIO98_HOME": str(home)}
    return subprocess.run(
        [str(ACTIVATION_HELPER), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
    )


class ActivationTransactionTests(unittest.TestCase):
    def _seed_prior(self, home: Path) -> tuple[Path, Path]:
        prior_backend = home / "backends" / "1.0.0-beta.1"
        prior_backend.mkdir(parents=True)
        (prior_backend / ".release-sha256").write_text("1" * 64 + "\n", encoding="utf-8")
        (prior_backend / "VERSION").write_text("1.0.0-beta.1\n", encoding="utf-8")
        tts = home / "runtime" / "tts"
        tts.mkdir(parents=True)
        (tts / "sentinel").write_text("prior-tts-bytes", encoding="utf-8")
        (home / "runtime" / "local.ready").write_text("ready\n", encoding="utf-8")
        atomic_json(home / "qualification.json", {"passed": True, "quantizationTier": "6bit"})
        hosts.set_local_quantization("6bit", home / "hosts.json")
        candidate = home / "activation" / "staged" / ("a" * 32)
        candidate.mkdir(parents=True)
        (candidate / ".release-sha256").write_text("2" * 64 + "\n", encoding="utf-8")
        return prior_backend, candidate

    def test_trial_mutate_rollback_verifies_exact_inventory_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            prior_backend, candidate = self._seed_prior(home)
            op_id = "a" * 32

            prior_rt = _run_activation(home, "inventory-runtime", str(home)).stdout.strip()
            prior_mk = _run_activation(home, "inventory-markers", str(home)).stdout.strip()
            self.assertEqual(len(prior_rt), 64)
            self.assertEqual(len(prior_mk), 64)

            p = _run_activation(home, "begin-trial", op_id, str(candidate), "2" * 64, "4bit", str(prior_backend))
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertTrue((home / "activation" / "active.json").is_file())
            self.assertTrue((home / "activation" / "helper" / "activation").is_file())

            # Simulate component swap + marker mutation, then process crash before commit
            p = _run_activation(home, "backup-component", op_id, "tts", str(home / "runtime" / "tts"))
            self.assertEqual(p.returncode, 0, p.stderr)
            (home / "runtime" / "tts").mkdir(parents=True)
            (home / "runtime" / "tts" / "sentinel").write_text("trial-broken-tts", encoding="utf-8")
            atomic_json(home / "qualification.json", {"passed": False, "reason": "crashed"})

            # Recovery runs from the stable helper copy outside candidate directory
            rb = _run_activation(home, "rollback", op_id)
            self.assertEqual(rb.returncode, 0, rb.stderr)
            proof = json.loads(rb.stdout.strip().splitlines()[-1])
            self.assertEqual(proof["tx"], "restored")
            self.assertEqual(proof["operationId"], op_id)
            self.assertEqual(proof["runtimeSha256"], prior_rt)
            self.assertEqual(proof["markersSha256"], prior_mk)
            self.assertEqual((home / "runtime" / "tts" / "sentinel").read_text(), "prior-tts-bytes")
            self.assertTrue(json.loads((home / "qualification.json").read_text())["passed"])
            self.assertFalse((home / "activation" / "active.json").exists())

            # Duplicate rollback is idempotent and returns identical proof
            rb2 = _run_activation(home, "rollback", op_id)
            self.assertEqual(rb2.returncode, 0, rb2.stderr)
            self.assertEqual(json.loads(rb2.stdout.strip().splitlines()[-1]), proof)

    def test_commit_is_idempotent_and_rollback_never_reverts_committed_op(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            prior_backend, candidate = self._seed_prior(home)
            op_id = "b" * 32

            self.assertEqual(
                _run_activation(home, "begin-trial", op_id, str(candidate), "2" * 64, "6bit", str(prior_backend)).returncode,
                0,
            )
            ready = _run_activation(home, "mark-trial-ready", op_id)
            self.assertEqual(ready.returncode, 0, ready.stderr)
            ready_evt = json.loads(ready.stdout.strip().splitlines()[-1])
            self.assertEqual(ready_evt["tx"], "trial_ready")
            self.assertEqual(ready_evt["operationId"], op_id)

            c1 = _run_activation(home, "commit", op_id)
            self.assertEqual(c1.returncode, 0, c1.stderr)
            proof1 = json.loads(c1.stdout.strip().splitlines()[-1])
            self.assertEqual(proof1["tx"], "committed")
            self.assertFalse((home / "activation" / "active.json").exists())

            # Duplicate commit returns identical proof
            c2 = _run_activation(home, "commit", op_id)
            self.assertEqual(c2.returncode, 0, c2.stderr)
            self.assertEqual(json.loads(c2.stdout.strip().splitlines()[-1]), proof1)

            # Stale rollback against committed op MUST NOT revert and MUST return committed status
            rb = _run_activation(home, "rollback", op_id)
            self.assertEqual(rb.returncode, 0, rb.stderr)
            self.assertEqual(json.loads(rb.stdout.strip().splitlines()[-1])["tx"], "committed")

    def test_corrupt_or_missing_journal_and_missing_backup_block_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            prior_backend, candidate = self._seed_prior(home)
            # Missing journal refuses blind rollback
            missing = _run_activation(home, "rollback", "c" * 32)
            self.assertNotEqual(missing.returncode, 0)

            # Missing backup during rollback marks rollback_unconfirmed and retains active.json
            op_id = "d" * 32
            self.assertEqual(
                _run_activation(home, "begin-trial", op_id, str(candidate), "2" * 64, "6bit", str(prior_backend)).returncode,
                0,
            )
            self.assertEqual(
                _run_activation(home, "backup-component", op_id, "tts", str(home / "runtime" / "tts")).returncode,
                0,
            )
            (home / "runtime" / "tts").mkdir(parents=True)
            (home / "runtime" / "tts" / "sentinel").write_text("trial-tts", encoding="utf-8")
            # Simulate lost backup directory before rollback
            import shutil
            shutil.rmtree(home / "activation" / "backups" / op_id / "tts")

            rb = _run_activation(home, "rollback", op_id)
            self.assertNotEqual(rb.returncode, 0)
            active = prov.read_active_activation(home)
            self.assertIsNotNone(active)
            self.assertEqual(active["phase"], "rollback_unconfirmed")

    def test_lost_commit_ack_reconciles_via_status_without_blind_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            prior_backend, candidate = self._seed_prior(home)
            pm = prov.ProvisioningManager(home=home)
            seen = []

            class InlineThread:
                def __init__(self, target, **kw):
                    self.target = target
                def start(self):
                    self.target()

            stdin_written = io.StringIO()

            def fake_run(argv, **kw):
                cmd = argv[-1]
                if "input" in kw:
                    seen.append("stage")
                    return SimpleNamespace(returncode=0, stdout=f"STUDIO98_PATH={candidate}\n".encode(), stderr=b"")
                if "STUDIO98_TX_ACTION=status" in cmd:
                    seen.append("status")
                    # First status check during drop fails (network offline)
                    return SimpleNamespace(returncode=255, stdout="", stderr="offline")
                if "STUDIO98_TX_ACTION=rollback" in cmd:
                    seen.append("rollback")
                    return SimpleNamespace(returncode=1, stdout="", stderr="should not rollback")
                seen.append("health")
                health = {
                    "version": version.RELEASE_VERSION,
                    "engine": version.ENGINE_ID,
                    "protocolVersion": version.PROTOCOL_VERSION,
                    "capabilities": {"narrators": True, "narratorPreview": True, "protocolVersion": version.PROTOCOL_VERSION},
                    "ready": True,
                    "readiness": {"ready": True, "selectedQuantization": "6bit"},
                }
                return SimpleNamespace(returncode=0, stdout=json.dumps(health), stderr="")

            def fake_popen(argv, **kw):
                cmd = argv[-1]
                import re
                op_id = re.search(r"STUDIO98_TX_ID=([0-9a-f]{32})", cmd)[1]
                # Emit trial_ready, then simulate SSH disconnect right after commit is written (no committed line, rc=255)
                lines = [
                    json.dumps({
                        "tx": "trial_ready",
                        "operationId": op_id,
                        "path": str(candidate),
                        "archiveSha256": "a" * 64,
                        "tier": "6bit",
                    }) + "\n"
                ]
                return SimpleNamespace(stdin=stdin_written, stdout=iter(lines), wait=lambda: 255)

            entry = {"id": "remote:mac", "sshHost": "mock", "remoteHome": str(home), "backendPath": str(prior_backend)}
            with patch.object(prov, "Thread", InlineThread), \
                 patch.object(prov, "build_backend_archive", return_value=(b"demo", "a" * 64)), \
                 patch.object(prov.subprocess, "run", fake_run), \
                 patch.object(prov.subprocess, "Popen", fake_popen):
                op = pm.start_remote_provision(entry)

            self.assertNotIn("rollback", seen)
            self.assertIn("status", seen)
            self.assertEqual(op["subState"], "activation_unconfirmed")
            op_id = op["operationId"]

            # Restart manager and reconcile once target comes back reporting committed
            restarted = prov.ProvisioningManager(home=home)
            self.assertEqual(restarted.get_operation("remote:mac")["subState"], "activation_unconfirmed")

            def status_committed(argv, **kw):
                proof = {
                    "tx": "committed",
                    "operationId": op_id,
                    "path": str(candidate),
                    "archiveSha256": "a" * 64,
                    "runtimeSha256": "3" * 64,
                    "markersSha256": "4" * 64,
                    "tier": "6bit",
                }
                return SimpleNamespace(returncode=0, stdout=json.dumps(proof) + "\n", stderr="")

            with patch.object(prov.subprocess, "run", status_committed):
                reconciled = restarted.reconcile_pending_operation(entry)
            self.assertEqual(reconciled["phase"], "committed")
            self.assertEqual(reconciled["reconciledOutcome"], "committed")

    def test_private_trial_health_suppresses_activate_while_ordinary_health_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            prior_backend, candidate = self._seed_prior(home)
            op_id = "e" * 32
            self.assertEqual(
                _run_activation(home, "begin-trial", op_id, str(candidate), "2" * 64, "6bit", str(prior_backend)).returncode,
                0,
            )
            store = Store(home / "jobs")
            store.insert("9" * 64, {"title": "Pending"}, status="queued")
            activated = []
            # Ordinary health sees blocked readiness and does NOT activate worker while trial is active
            h_public = cli.dispatch(store, {"op": "health"}, activate=lambda _: activated.append(True))
            self.assertFalse(h_public["ready"])
            self.assertEqual(activated, [])
            # Private trial health suppresses activate(store) and does not deadlock
            with patch.dict(os.environ, {"STUDIO98_TRIAL_TX_ID": op_id}):
                h_trial = cli.dispatch(store, {"op": "health"}, activate=lambda _: activated.append(True))
            self.assertEqual(activated, [])
            self.assertIn("readiness", h_trial)

    def test_state_machine_ownership_mode_backend_and_partial_rollback_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            prior_backend, candidate = self._seed_prior(home)
            op_a = "1" * 32
            op_b = "2" * 32
            exe = home / "runtime" / "tts" / "run"
            exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            exe.chmod(0o755)
            active = home / "activation" / "active.json"

            # T01: commit in trial phase with failed qualification must fail and keep active marker
            self.assertEqual(_run_activation(home, "begin-trial", op_a, str(candidate), "2" * 64, "6bit", str(prior_backend)).returncode, 0)
            atomic_json(home / "qualification.json", {"passed": False})
            self.assertNotEqual(_run_activation(home, "commit", op_a).returncode, 0)
            self.assertTrue(active.is_file())

            # T02: duplicate begin-trial must not overwrite immutable pre-trial baseline
            orig_mk = json.loads((home / "activation" / "ops" / f"{op_a}.json").read_text())["priorMarkersSha256"]
            self.assertEqual(_run_activation(home, "begin-trial", op_a, str(candidate), "2" * 64, "6bit", str(prior_backend)).returncode, 0)
            self.assertEqual(json.loads((home / "activation" / "ops" / f"{op_a}.json").read_text())["priorMarkersSha256"], orig_mk)

            # T05: stripping executable bit fails rollback verification
            exe.chmod(0o644)
            self.assertNotEqual(_run_activation(home, "rollback", op_a).returncode, 0)
            exe.chmod(0o755)

            # T07: altered prior backend .release-sha256 fails rollback verification
            (prior_backend / ".release-sha256").write_text("9" * 64 + "\n", encoding="utf-8")
            self.assertNotEqual(_run_activation(home, "rollback", op_a).returncode, 0)
            (prior_backend / ".release-sha256").write_text("1" * 64 + "\n", encoding="utf-8")

            # Clean rollback succeeds, then T03: stale op_a cannot take ownership from op_b
            self.assertEqual(_run_activation(home, "rollback", op_a).returncode, 0)
            self.assertEqual(_run_activation(home, "begin-trial", op_b, str(candidate), "2" * 64, "6bit", str(prior_backend)).returncode, 0)
            self.assertNotEqual(_run_activation(home, "mark-trial-ready", op_a).returncode, 0)
            self.assertEqual(json.loads(active.read_text())["operationId"], op_b)

            # T06: committed op retry clears leftover own active marker
            self.assertEqual(_run_activation(home, "mark-trial-ready", op_b).returncode, 0)
            saved_active = active.read_bytes()
            self.assertEqual(_run_activation(home, "commit", op_b).returncode, 0)
            active.write_bytes(saved_active)
            self.assertEqual(_run_activation(home, "commit", op_b).returncode, 0)
            self.assertFalse(active.exists())

    def test_remote_commit_reconciliation_publishes_registry_and_clears_pending(self):
        from studio98.broker import Broker
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            op_id = "f" * 32
            hid = "remote:mac"
            prior = "/remote/backends/prior"
            deployed = f"/remote/activation/staged/{op_id}"
            entry = {"id": hid, "sshHost": "fixture", "backendPath": prior, "remoteRepo": prior, "lastState": "ready"}
            registry = {"selectedHostId": hid, "localQuantization": "6bit", "remoteHosts": [entry]}
            hosts_file = home / "hosts.json"
            atomic_json(hosts_file, registry)
            atomic_json(home / "pending-operations.json", {
                hid: {
                    "hostId": hid,
                    "operationId": op_id,
                    "priorBackendPath": prior,
                    "deployedPath": deployed,
                    "active": False,
                    "state": "failed",
                    "phase": "failed",
                    "subState": "activation_unconfirmed",
                }
            })
            pm = prov.ProvisioningManager(home=home)
            probed_paths = []

            class FakeTransport:
                def __init__(self, path):
                    self.path = path
                def rpc(self, req):
                    probed_paths.append((self.path, req.get("op")))
                    return {
                        "version": version.RELEASE_VERSION,
                        "engine": version.ENGINE_ID,
                        "protocolVersion": version.PROTOCOL_VERSION,
                        "capabilities": {"narrators": True, "narratorPreview": True, "protocolVersion": version.PROTOCOL_VERSION},
                        "ready": True,
                        "readiness": {"ready": True, "selectedQuantization": "6bit"},
                    }

            old_tr = FakeTransport(prior)
            br = Broker(old_tr, home / "Desktop", home / "cache", transports={hid: old_tr}, registry=registry, hosts_path=hosts_file, home=home, provisioner=pm)
            proof = {
                "tx": "committed", "operationId": op_id, "path": deployed,
                "archiveSha256": "2" * 64, "tier": "6bit", "runtimeSha256": "3" * 64, "markersSha256": "4" * 64,
            }
            with patch.object(prov.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=json.dumps(proof) + "\n", stderr="")), \
                 patch.object(br, "_make_ssh_transport", side_effect=lambda e: FakeTransport(e["backendPath"])):
                info1 = br.test_host(hid)
                info2 = br.test_host(hid)
            self.assertEqual(info1["state"], "ready")
            self.assertEqual(info2["state"], "ready")
            self.assertEqual(json.loads(hosts_file.read_text())["remoteHosts"][0]["backendPath"], deployed)
            self.assertEqual(br._remote_entry(hid)["backendPath"], deployed)
            self.assertFalse((home / "pending-operations.json").exists())
            self.assertTrue(all(p == deployed for p, _ in probed_paths))

    def test_local_4bit_commit_requires_durable_journal_and_commits_cleanly(self):
        class InlineThread:
            def __init__(self, target, **kwargs):
                self.target = target
            def start(self):
                self.target()

        def run_case(remove_journal: bool):
            with tempfile.TemporaryDirectory() as td:
                home = Path(td)
                (home / "runtime" / "tts").mkdir(parents=True)
                (home / "runtime" / "tts" / "fixture").write_text("prior", encoding="utf-8")
                atomic_json(home / "qualification.json", {"passed": True, "quantizationTier": "6bit"})
                atomic_json(home / "hosts.json", {"localQuantization": "6bit"})
                pm = prov.ProvisioningManager(home=home, root=ROOT)
                real_popen = subprocess.Popen
                seen = {}

                def fake_setup(argv, **kwargs):
                    if str(argv[0]) != str(ROOT / "installer" / "setup"):
                        return real_popen(argv, **kwargs)
                    op = kwargs["env"]["STUDIO98_TX_ID"]
                    seen["id"] = op
                    p = _run_activation(home, "begin-trial", op, str(ROOT), "", "4bit", "")
                    self.assertEqual(p.returncode, 0, p.stderr)
                    return SimpleNamespace(stdout=iter(p.stdout.splitlines()), wait=lambda: 0)

                def fake_qual(qual_path, **kwargs):
                    rec = {"passed": True, "quantizationTier": "4bit", "reason": "ok"}
                    qual_path.write_text(json.dumps(rec), encoding="utf-8")
                    if remove_journal:
                        (home / "activation" / "ops" / f"{seen['id']}.json").unlink()
                    return rec

                with patch.object(prov, "Thread", InlineThread), \
                     patch.object(prov.subprocess, "Popen", fake_setup), \
                     patch.object(prov, "inspect_local_environment", return_value={"summary": {"lowMemory4BitReady": True}}), \
                     patch.object(prov, "run_qualification", fake_qual):
                    op = pm.start_local_provision(low_memory_4bit=True)
                journal = home / "activation" / "ops" / f"{seen['id']}.json"
                phase = json.loads(journal.read_text())["phase"] if journal.exists() else None
                return op, phase, (home / "activation" / "active.json").exists(), (home / "pending-operations.json").exists()

        good_op, good_phase, good_active, good_pending = run_case(False)
        self.assertEqual(good_op["state"], "ready")
        self.assertEqual(good_phase, "committed")
        self.assertFalse(good_active)
        self.assertFalse(good_pending)

        bad_op, bad_phase, bad_active, bad_pending = run_case(True)
        self.assertEqual(bad_op["state"], "failed")
        self.assertEqual(bad_op.get("subState"), "rollback_unconfirmed")
        self.assertIsNone(bad_phase)
        self.assertTrue(bad_active)
        self.assertTrue(bad_pending)


if __name__ == "__main__":
    unittest.main(verbosity=2)
