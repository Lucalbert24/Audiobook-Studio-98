"""Milestone 4 integration & compatibility tests (F01, F02, F03, F07, F12, RC17/RC18)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from studio98.broker import Broker
from studio98.cli import upload
from studio98.pipeline import can_publish
from studio98.provisioning import assess_host_readiness
from studio98.store import Store, StudioError
from studio98.version import ENGINE_ID, PROTOCOL_VERSION, RELEASE_VERSION, release_descriptor

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "rc17_rc18_compat" / "sample_compat_states.json"


class _StoreRPC:
    def __init__(self, store: Store):
        self.store = store
        self.mutations: list[tuple[str, str | None]] = []

    def rpc(self, request: dict, body=None):
        op = request.get("op")
        ident = request.get("jobId")
        if op in {"cancel", "resume", "start", "set-narrator", "cleanup"}:
            self.mutations.append((op, ident))
        if op == "cancel":
            return {"job": self.store.cancel(ident)}
        if op == "get":
            return {"job": self.store.get(ident)}
        if op == "list":
            return {"jobs": self.store.list()}
        if op == "pending-deliveries":
            return {"jobs": self.store.list_by_status({"remote_ready", "completed_verified"})}
        raise AssertionError(f"Unexpected op: {op}")


class Beta2Milestone4Tests(unittest.TestCase):
    def test_f01_multihost_cancel_never_mutates_unintended_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shared_id = "1" * 64
            base_data = {
                "sourceName": "book.txt",
                "extension": ".txt",
                "sourceSha256": "a" * 64,
                "language": "it",
                "narrator": "it-gravitas",
                "profile": {"id": "voxtral-it", "language": "it", "fingerprint": "fp", "settings": {"language": "it"}},
                "title": "Book",
                "author": "Author",
                "previewOnly": False,
            }
            local_store = Store(root / "local")
            remote_store = Store(root / "remote")
            local_store.insert(shared_id, base_data, status="queued")
            remote_store.insert(shared_id, base_data, status="queued")

            local_tr = _StoreRPC(local_store)
            remote_tr = _StoreRPC(remote_store)
            broker = Broker.__new__(Broker)
            broker.cache = root / "delivery"
            broker.cache.mkdir(parents=True, exist_ok=True)
            broker.desktop = root / "desktop"
            broker.desktop.mkdir(parents=True, exist_ok=True)
            broker.job_hosts_file = broker.cache / "job_hosts.json"
            broker.job_hosts = {}
            broker.registry = {"selectedHostId": "local", "remoteHosts": [{"id": "remote:mac-mini", "label": "Remote"}]}
            broker.transports = {"local": local_tr, "remote:mac-mini": remote_tr}

            broker._bind_job_host(shared_id, "local")
            broker._bind_job_host(shared_id, "remote:mac-mini")

            res = broker.rpc({"op": "cancel", "jobId": shared_id, "hostId": "remote:mac-mini"})
            self.assertEqual(res["status"], "cancelled")
            self.assertEqual(res["hostId"], "remote:mac-mini")
            self.assertEqual(local_tr.mutations, [])
            self.assertEqual(remote_tr.mutations, [("cancel", shared_id)])
            self.assertEqual(local_store.get(shared_id)["status"], "queued")

    def test_f02_repeat_upload_with_different_narrator_raises_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "jobs")
            import io
            content = b"Testo di esempio per il libro."
            fake_profile = {
                "id": "voxtral-it",
                "language": "it",
                "fingerprint": "fp-it-same",
                "settings": {"language": "it", "voice": "italian_male"},
            }
            fake_hw = {"ramGb": 16.0, "appleSilicon": True, "diskFreeGb": 50.0, "memoryTier": "recommended"}
            ready = {"ready": True, "state": "ready", "conversionEnabled": True, "selectedQuantization": "6bit", "lowMemoryProfile": False, "dependenciesReady": True, "selectedWeightsReady": True, "missingComponents": []}
            with mock.patch("studio98.provisioning.assess_host_readiness", return_value=ready), \
                 mock.patch("studio98.cli.profile", return_value=fake_profile):
                first = upload(
                    store,
                    {"name": "book.txt", "language": "it", "narrator": "gravitas", "size": len(content)},
                    io.BytesIO(content),
                )
                self.assertEqual(first["narrator"], "gravitas")
                with self.assertRaises(StudioError) as ctx:
                    upload(
                        store,
                        {"name": "book.txt", "language": "it", "narrator": "classic", "size": len(content)},
                        io.BytesIO(content),
                    )
                self.assertEqual(ctx.exception.code, "conflict")
                self.assertEqual(store.get(first["jobId"])["narrator"], "gravitas")

    def test_f07_assess_host_readiness_single_decision(self):
        ready = assess_host_readiness({
            "hardware": {"appleSilicon": True},
            "summary": {"dependenciesReady": True, "modelsReady": True, "selectedQuantization": "6bit", "conversionEnabled": True},
            "qualification": {"required": False, "qualified": True},
        })
        self.assertTrue(ready["ready"])
        self.assertEqual(ready["state"], "ready")

        missing_models = assess_host_readiness({
            "hardware": {"appleSilicon": True},
            "summary": {"dependenciesReady": True, "modelsReady": False, "selectedQuantization": "6bit", "conversionEnabled": False},
            "qualification": {"required": False, "qualified": None},
        })
        self.assertFalse(missing_models["ready"])
        self.assertEqual(missing_models["state"], "downloading_models")

        qual_needed = assess_host_readiness({
            "hardware": {"appleSilicon": True},
            "summary": {"dependenciesReady": True, "modelsReady": True, "selectedQuantization": "6bit", "conversionEnabled": False},
            "qualification": {"required": True, "qualified": None},
        })
        self.assertFalse(qual_needed["ready"])
        self.assertEqual(qual_needed["state"], "qualification_required")

    def test_f12_release_descriptor_matches_authoritative_constants(self):
        desc = release_descriptor()
        self.assertEqual(desc["version"], RELEASE_VERSION)
        self.assertEqual(desc["protocolVersion"], PROTOCOL_VERSION)
        self.assertEqual(desc["engine"], ENGINE_ID)
        self.assertIn("buildId", desc)

    def test_rc17_rc18_sanitized_fixtures_compatibility(self):
        fixtures = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        self.assertFalse(fixtures["containsPrivateUserData"])
        states = fixtures["states"]
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "jobs")
            for spec in states.values():
                store.insert(spec["jobId"], spec["data"], status=spec["status"])
            store.recover()

            # Interrupted RC17 raw synthesis job resumes as queued preserving narrator & profile fingerprint.
            partial = store.get(states["rc17_partial_raw_wav"]["jobId"])
            self.assertEqual(partial["status"], "queued")
            self.assertEqual(partial["narrator"], "gravitas")
            self.assertEqual(partial["profile"]["fingerprint"], "legacy-rc17-fp-it")

            # Incomplete RC18 remote_ready job without artifact is recovered to queued.
            incomplete = store.get(states["rc18_remote_ready_incomplete_artifact"]["jobId"])
            self.assertEqual(incomplete["status"], "queued")

            # Completed RC18 verified job stays completed_verified and passes can_publish.
            completed = store.get(states["rc18_completed_verified"]["jobId"])
            self.assertEqual(completed["status"], "completed_verified")
            self.assertTrue(can_publish(completed["verification"], approval=None))


if __name__ == "__main__":
    unittest.main()
