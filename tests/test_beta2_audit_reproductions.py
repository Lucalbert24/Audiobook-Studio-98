"""Independent evidence-based reproduction fixtures for Astra's Beta 1 Architecture Audit.

Each test asserts the *desired* Beta 2 contract against the current Beta 1 code.
Currently broken contracts are marked with ``@unittest.expectedFailure`` so:
1. Running the suite documents each confirmed defect with executable evidence.
2. Fixing a defect causes unittest to report ``unexpected success``, prompting
   removal of the decorator and locking in the regression gate.

No private books, credentials, network calls, or ML weights are used.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from studio98.broker import Broker
from studio98.cli import selected_job
from studio98.pipeline import can_publish
from studio98.quality import screening
from studio98.store import Store


class _MemoryTransport:
    """Minimal RPC transport backed by a real temporary SQLite Store."""

    def __init__(self, store: Store, host_label: str):
        self.store = store
        self.host_label = host_label
        self.calls: list[tuple[str, str | None]] = []

    def rpc(self, payload: dict, timeout=None):
        op = payload.get("op")
        ident = payload.get("jobId")
        self.calls.append((op, ident))
        if op == "list":
            return {"jobs": self.store.list()}
        if op == "get":
            return {"job": self.store.get(ident)}
        if op == "health":
            return {"ready": True, "activeJobs": 0}
        raise AssertionError(f"Unexpected RPC op: {op}")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_fake_job(ident: str, *, status: str = "uploaded", **extra) -> dict:
    base = {
        "sourceName": "sample.txt",
        "extension": ".txt",
        "sourceSha256": "0" * 64,
        "language": "it",
        "profile": {"id": "voxtral-it", "language": "it", "fingerprint": "fp-it", "settings": {"language": "it"}},
        "narrator": "it-gravitas",
        "titleOverride": "Sample",
        "authorOverride": "Author",
        "title": "Sample",
        "author": "Author",
        "previewOnly": False,
    }
    base.update(extra)
    return base


class Beta2AuditReproductionTests(unittest.TestCase):
    """Executable reproductions for F01, F02, F03, F04, F05, F06, and F15."""

    def test_f01_job_identity_must_not_reroute_after_list(self):
        """F01 (P0): Listing two hosts with identical jobId must preserve host-scoped routing."""
        from studio98.broker import RemoteError
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_store = Store(root / "local-jobs")
            remote_store = Store(root / "remote-jobs")
            shared_id = "a" * 64
            local_store.insert(shared_id, _make_fake_job(shared_id, title="Local Copy"), status="queued")
            remote_store.insert(shared_id, _make_fake_job(shared_id, title="Remote Copy"), status="queued")

            local_tr = _MemoryTransport(local_store, "local")
            remote_tr = _MemoryTransport(remote_store, "remote:mac-mini")

            broker = Broker.__new__(Broker)
            broker.cache = root / "delivery"
            broker.cache.mkdir(parents=True, exist_ok=True)
            broker.desktop = root / "desktop"
            broker.desktop.mkdir(parents=True, exist_ok=True)
            broker.job_hosts_file = broker.cache / "job_hosts.json"
            broker.job_hosts = {}
            broker.registry = {"selectedHostId": "local", "remoteHosts": [{"id": "remote:mac-mini", "label": "Remote"}]}
            broker.transports = {"local": local_tr, "remote:mac-mini": remote_tr}

            # Simulate listing both hosts containing the same canonical jobId.
            broker._bind_job_host(shared_id, "local")
            broker._bind_job_host(shared_id, "remote:mac-mini")

            # Explicit hostId must resolve deterministically to the requested host.
            self.assertEqual(broker._host_for_job(shared_id, host_id="local"), "local")
            self.assertEqual(broker._host_for_job(shared_id, host_id="remote:mac-mini"), "remote:mac-mini")
            # First binding in legacy map is never silently overwritten.
            self.assertEqual(broker.job_hosts[shared_id], "local")
            # Unscoped lookup across colliding hosts must fail explicitly rather than misroute.
            with self.assertRaises(RemoteError) as ctx:
                broker._host_for_job(shared_id)
            self.assertEqual(ctx.exception.code, "ambiguous_job_host")

    def test_f01_missing_host_must_not_fallback_to_single_remaining_transport(self):
        """F01 (P0): Removing remote host must not silently route remote requests to local."""
        from studio98.broker import RemoteError
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_tr = _MemoryTransport(Store(root / "local-jobs"), "local")
            broker = Broker.__new__(Broker)
            broker.transports = {"local": local_tr}
            with self.assertRaises(RemoteError) as ctx:
                broker._transport_for_id("remote:removed-mac")
            self.assertEqual(ctx.exception.code, "host_unavailable")

    def test_f02_selected_child_job_must_preserve_narrator(self):
        """F02 (P0): Renaming a chapter creates a child job that preserves parent's 'narrator'."""
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "jobs")
            parent_id = "b" * 64
            parent_dir = store.directory(parent_id)
            parent_dir.mkdir(parents=True, exist_ok=True)
            (parent_dir / "source.txt").write_text("Capitolo uno.\nTesto di prova.\n", encoding="utf-8")
            extracted = {"sections": [[1, "Capitolo uno", "Testo di prova."]]}
            (parent_dir / "extracted.json").write_text(json.dumps(extracted), encoding="utf-8")
            analysis = {
                "completeness_verified": True,
                "manual_review_required": False,
                "chapters": [{"index": 1, "title": "Capitolo uno"}],
            }
            analysis_bytes = json.dumps(analysis).encode("utf-8")
            (parent_dir / "chapter-analysis.json").write_bytes(analysis_bytes)
            analysis_sha = _sha256_bytes(analysis_bytes)

            store.insert(parent_id, _make_fake_job(parent_id, narrator="it-gravitas"), status="uploaded")
            child = selected_job(store, parent_id, analysis_sha, {"exclude": [], "titles": {"1": "Prologo"}})

            self.assertEqual(child.get("narrator"), "it-gravitas")

    def test_f03_dsp_screening_must_not_keyerror_without_peer_evidence(self):
        """F03 (P0): screening() with missing peer evidence fails closed with missing_peer_evidence."""
        records = [{"chapter": 1, "flags": ["low_snr"], "text": "Ciao mondo di prova."}]
        primary = {
            1: {
                "hypothesis": "ciao mondo",
                "complete": True,
                "words": 4,
                "edits": 2,
                "wer": 0.5,
                "cer": 0.4,
            }
        }
        issues, uncertainty, _rates = screening(records, primary, {}, default_language="it")
        self.assertTrue(any(issue["code"] == "missing_peer_evidence" for issue in issues))
        self.assertIn(1, uncertainty)

    def test_f03_can_publish_must_reject_unresolved_postprocess_screen(self):
        """F03 (P0): can_publish() must fail closed when postprocessScreen is needs_review."""
        evidence = {
            "sourceComplete": True,
            "chapterStructureChecked": True,
            "waveformsChecked": True,
            "asrContentScreen": "passed",
            "postprocessScreen": "needs_review",
            "unresolved": [1],
        }
        self.assertFalse(can_publish(evidence, approval=None))
        self.assertTrue(can_publish(evidence, approval={"evidenceSha256": "a" * 64}))

    def test_f04_recover_must_not_leave_remote_ready_without_artifact(self):
        """F04 (P0): Incomplete remote_ready rows without artifact must be recovered cleanly."""
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "jobs")
            ident = "c" * 64
            store.insert(ident, _make_fake_job(ident), status="assembling")
            # Simulate a legacy/pre-fix row left in remote_ready without an artifact receipt.
            store.progress(ident, "remote_ready", progress=96, verificationProgress=1)
            store.recover()
            row = store.get(ident)
            self.assertEqual(row["status"], "queued")
            self.assertIsNone(row.get("artifact"))

    def test_f04_publish_ready_commits_atomically_and_respects_cancel(self):
        """F04 (P0): publish_ready commits status, artifact, verification, and event together."""
        from studio98.store import Cancelled
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "jobs")
            ident = "c" * 63 + "1"
            store.insert(ident, _make_fake_job(ident), status="assembling")
            artifact = {"filename": "Book.m4b", "size": 1024, "sha256": "f" * 64, "durationSeconds": 10.0, "chapters": 1}
            published = store.publish_ready(
                ident,
                verification={"m4bValidated": True},
                artifact=artifact,
                remote_completed_at="2026-12-26T00:00:00Z",
                verifiedChunks=1,
            )
            self.assertEqual(published["status"], "remote_ready")
            self.assertEqual(published["artifact"], artifact)
            self.assertEqual(published["verification"]["m4bValidated"], True)

            cancel_id = "c" * 63 + "2"
            store.insert(cancel_id, _make_fake_job(cancel_id), status="assembling")
            store.cancel(cancel_id)
            with self.assertRaises(Cancelled):
                store.publish_ready(
                    cancel_id,
                    verification={"m4bValidated": True},
                    artifact=artifact,
                    remote_completed_at="2026-12-26T00:00:00Z",
                )
            self.assertNotEqual(store.get(cancel_id)["status"], "remote_ready")

    def test_f05_active_job_behind_200_uploads_must_remain_visible(self):
        """F05 (P1): Operational queries detect active/pending jobs behind 200+ uploads."""
        from studio98.store import RUNNING
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "jobs")
            old_active_id = "0" * 64
            old_ready_id = "f" * 64
            store.insert(old_active_id, _make_fake_job(old_active_id), status="assembling")
            store.insert(old_ready_id, _make_fake_job(old_ready_id), status="remote_ready")
            for idx in range(205):
                newer_id = f"{idx + 1:064x}"
                store.insert(newer_id, _make_fake_job(newer_id), status="uploaded")

            self.assertTrue(store.has_status(RUNNING))
            self.assertTrue(store.has_status(RUNNING | {"queued"}))
            active_ids = {row["jobId"] for row in store.list_by_status(RUNNING)}
            pending_ids = {row["jobId"] for row in store.list_by_status({"remote_ready", "completed_verified"})}
            self.assertIn(old_active_id, active_ids)
            self.assertIn(old_ready_id, pending_ids)

    def test_f06_corrupt_delivery_receipt_must_not_crash_watcher(self):
        """F06 (P1): Corrupt delivery.json is quarantined and returns None without crashing."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            broker = Broker.__new__(Broker)
            broker.cache = root / "delivery"
            broker.desktop = root / "desktop"
            broker.desktop.mkdir(parents=True, exist_ok=True)
            ident = "d" * 64
            job_dir = broker.cache / ident
            job_dir.mkdir(parents=True, exist_ok=True)
            (job_dir / "delivery.json").write_text("{corrupt json", encoding="utf-8")

            result = broker.receipt({"jobId": ident, "artifact": {"sha256": "0" * 64, "size": 1}})
            self.assertIsNone(result)
            self.assertFalse((job_dir / "delivery.json").exists())
            self.assertTrue((job_dir / "delivery.corrupt").is_file())

    def test_f06_atomic_json_supports_concurrent_writers(self):
        """F06 (P1): Concurrent atomic_json writes use unique sibling temp files without colliding."""
        import threading
        from studio98.text import atomic_json
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "state.json"
            errors = []

            def writer(worker_id: int):
                try:
                    for step in range(25):
                        atomic_json(target, {"worker": worker_id, "step": step})
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])
            self.assertTrue(isinstance(json.loads(target.read_text(encoding="utf-8")), dict))

    def test_f15_selected_job_must_reject_reordered_sections(self):
        """F15 (P2): selected_job() enforces monotonic (section, offset) ordering across sections."""
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "jobs")
            parent_id = "e" * 64
            parent_dir = store.directory(parent_id)
            parent_dir.mkdir(parents=True, exist_ok=True)
            (parent_dir / "source.txt").write_text("Uno.\nDue.\n", encoding="utf-8")
            extracted = {
                "sections": [
                    [1, "Cap 1", "Testo uno."],
                    [2, "Cap 2", "Testo due."],
                ]
            }
            (parent_dir / "extracted.json").write_text(json.dumps(extracted), encoding="utf-8")
            analysis = {
                "completeness_verified": True,
                "manual_review_required": False,
                "chapters": [{"index": 1, "title": "Cap 1"}, {"index": 2, "title": "Cap 2"}],
            }
            analysis_bytes = json.dumps(analysis).encode("utf-8")
            (parent_dir / "chapter-analysis.json").write_bytes(analysis_bytes)
            analysis_sha = _sha256_bytes(analysis_bytes)
            store.insert(parent_id, _make_fake_job(parent_id), status="uploaded")

            selection = {
                "exclude": [],
                "titles": {},
                "structure": [
                    {"title": "Second First", "sources": [{"section": 2, "start": 0, "end": 10}]},
                    {"title": "First Second", "sources": [{"section": 1, "start": 0, "end": 10}]},
                ],
            }
            with self.assertRaises(Exception):
                selected_job(store, parent_id, analysis_sha, selection)


if __name__ == "__main__":
    unittest.main()
