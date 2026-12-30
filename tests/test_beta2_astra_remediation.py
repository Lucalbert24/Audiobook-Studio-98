"""Regression tests for every defect reproduced in Astra's Beta 2 follow-up audit."""
from __future__ import annotations

import http.client
import io
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from studio98 import api, book, broker, cli, narrators, pipeline as pl, profiles, provisioning as prov, quality, version
from studio98.store import Store, StudioError
from studio98.text import atomic_json, sha


class _Wire:
    def __init__(self, store):
        self.s = store

    def rpc(self, req, body=None):
        return cli.wire_reply(cli.dispatch(self.s, req, body, activate=lambda _: None))


class _Once:
    def __init__(self):
        self.stopped = False

    def is_set(self):
        return self.stopped

    def wait(self, _n):
        self.stopped = True


class _Inline:
    def __init__(self, target, **_kwargs):
        self.go = target

    def start(self):
        self.go()


def _send_http(br, method, url):
    with api.create_server(br, port=0) as srv:
        thread = threading.Thread(target=srv.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=3)
            conn.request(method, url, headers={"Authorization": "Bearer " + srv.token})
            rep = conn.getresponse()
            data = json.loads(rep.read())
            conn.close()
            return rep.status, data.get("hostId"), data.get("error", {}).get("code")
        finally:
            srv.shutdown()
            thread.join()


class TestBeta2AstraRemediation(unittest.TestCase):
    def test_f01_http_explicit_remote_cancel_before_and_after_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            local = Store(p / "local")
            remote = Store(p / "remote")
            key = "1" * 64
            for store in (local, remote):
                store.insert(key, {}, "queued")
            tr_local, tr_remote = _Wire(local), _Wire(remote)

            def make_broker():
                return broker.Broker(
                    tr_local,
                    p / "desktop",
                    p / "cache",
                    home=p,
                    registry={"selectedHostId": "remote:mac", "remoteHosts": []},
                    transports={"local": tr_local, "remote:mac": tr_remote},
                )

            br = make_broker()
            br.rpc({"op": "list"})
            url = f"/api/v1/jobs/{key}/cancel?hostId=remote%3Amac"

            # Explicit hostId must route directly to remote:mac even when both hosts are indexed.
            self.assertEqual(_send_http(br, "POST", url), (200, "remote:mac", None))
            self.assertEqual(local.get(key)["status"], "queued")
            self.assertEqual(remote.get(key)["status"], "cancelled")

            # Reset remote to queued, recreate broker over saved cache, and repeat BEFORE list refresh.
            remote.update(key, "queued")
            br_restarted = make_broker()
            self.assertEqual(_send_http(br_restarted, "POST", url), (200, "remote:mac", None))
            self.assertEqual(local.get(key)["status"], "queued")
            self.assertEqual(remote.get(key)["status"], "cancelled")

            # Unscoped cancel after restart must still detect persisted collision and return 409.
            remote.update(key, "queued")
            br_restarted2 = make_broker()
            status, _hid, err_code = _send_http(br_restarted2, "POST", f"/api/v1/jobs/{key}/cancel")
            self.assertEqual(status, 409)
            self.assertEqual(err_code, "ambiguous_job_host")
            self.assertEqual(local.get(key)["status"], "queued")
            self.assertEqual(remote.get(key)["status"], "queued")

    def test_f02_edited_retry_respects_updated_narrator_and_blocks_verified_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = Store(Path(tmp) / "staging")
            ready = {"ready": True, "state": "ready", "conversionEnabled": True, "selectedQuantization": "6bit", "lowMemoryProfile": False, "dependenciesReady": True, "selectedWeightsReady": True, "missingComponents": []}
            with patch("studio98.provisioning.assess_host_readiness", return_value=ready):
                job = cli.upload(
                    s,
                    {"name": "demo.txt", "language": "it", "narrator": "gravitas", "start": False, "size": 3},
                    io.BytesIO(b"one"),
                )
            k = job["jobId"]
            d = s.directory(k)
            atomic_json(d / "chapter-analysis.json", {"chapters": [{}, {}], "completeness_verified": True})
            atomic_json(d / "extracted.json", {"sections": [[1, "One", "one"], [2, "Two", "two"]]})
            h = sha(d / "chapter-analysis.json")

            first = cli.selected_job(s, k, h, {"titles": {"1": "Edited"}})
            self.assertEqual(first["narrator"], "gravitas")

            cli.dispatch(s, {"op": "set-narrator", "jobId": k, "narrator": "classic"}, activate=lambda _: None)
            second = cli.selected_job(s, k, h, {"titles": {"1": "Edited"}})
            self.assertEqual(second["narrator"], "classic")

            # Once verified/completed, reusing the same plan with a different narrator must raise conflict.
            s.update(second["jobId"], "completed_verified")
            cli.dispatch(s, {"op": "set-narrator", "jobId": k, "narrator": "gravitas"}, activate=lambda _: None)
            with self.assertRaises(StudioError) as ctx:
                cli.selected_job(s, k, h, {"titles": {"1": "Edited"}})
            self.assertEqual(ctx.exception.code, "conflict")

    def test_f03_raw_approval_cannot_bypass_processed_screen_or_missing_peer(self):
        ev = {
            "sourceComplete": True,
            "chapterStructureChecked": True,
            "waveformsChecked": True,
            "asrContentScreen": "needs_review",
            "unresolved": [1],
            "postprocess": "gravitas",
        }
        # Raw approval alone must not clear publication when postprocessScreen is absent.
        self.assertFalse(pl.can_publish(ev, {"acceptedAt": 1}))

        # Missing peer evidence must NEVER be bypassed by human approval.
        miss = quality.screening([{"chapter": 1, "text": "one", "flags": ["rate"]}], {1: {"words": 1}}, {})[0]
        missing_peer_ev = {**ev, "asrContentScreen": "passed", "postprocessScreen": "needs_review", "reviewIssues": miss}
        self.assertFalse(pl.can_publish(missing_peer_ev, None))
        self.assertFalse(pl.can_publish(missing_peer_ev, {"acceptedAt": 1}))

        # End-to-end execute(): raw approval must still run processed screening before assembly.
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            key = "2" * 64
            store = Store(p / "review")
            u = store.directory(key)
            u.mkdir()
            (u / "source.txt").write_text("one", encoding="utf-8")
            atomic_json(u / "verification.json", ev)
            (u / "manifest.json").write_text("{}", encoding="utf-8")
            profile = profiles.profile("it")
            ev_sha = sha(u / "verification.json")
            job = store.insert(
                key,
                {
                    "profile": profile,
                    "extension": ".txt",
                    "sourceSha256": sha(u / "source.txt"),
                    "narrator": "gravitas",
                    "previewOnly": False,
                    "verification": {**ev, "reviewEvidenceSha256": ev_sha},
                    "reviewAcceptance": {"evidenceSha256": ev_sha, "acceptedAt": 1.0},
                },
                "queued",
            )
            job = store.claim()
            manifest = {
                "id": "m" * 64,
                "source_sha256": job["sourceSha256"],
                "config": profile["settings"],
                "model": {"studio_profile": profile},
                "chunks": [{"id": 1, "chapter": 1, "text": "one"}],
            }

            class ReachedAssembly(Exception):
                pass

            with (
                patch.object(pl, "checked_manifest", return_value=manifest),
                patch.object(pl, "final_verified", return_value=None),
                patch.object(pl, "scan_audio"),
                patch.object(pl, "render_postprocess") as dsp,
                patch.object(pl, "windows", return_value=[{"chapter": 1, "text": "one two three", "flags": []}]) as win,
                patch.object(
                    pl,
                    "score",
                    return_value={
                        "segments": [
                            {
                                "chapter": 1,
                                "hypothesis": "completely different words",
                                "reference": "one two three",
                                "words": 3,
                                "duration_s": 1.0,
                                "wer": 1.0,
                                "multiword_deletions": [[0, 1, 2]],
                                "repeated_trigrams": 0,
                                "max_gap": 0.0,
                                "edit_ops": [],
                            }
                        ]
                    },
                ) as score,
                patch.object(pl, "assemble", side_effect=ReachedAssembly),
            ):
                result = pl.execute(store, job, synth=lambda *args: [])
            self.assertEqual(dsp.call_count, 1)
            self.assertEqual(win.call_count, 2)  # primary + peer secondary
            self.assertEqual(score.call_count, 2)  # primary + peer secondary
            self.assertEqual(result["status"], "needs_review")
            self.assertEqual(result["verification"]["postprocessScreen"], "needs_review")

    def test_f04_health_activates_for_lone_incomplete_ready_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            orphan = Store(Path(tmp) / "orphan")
            key = "3" * 64
            orphan.insert(key, {}, "remote_ready")
            activated = []
            cli.dispatch(orphan, {"op": "health"}, activate=lambda _: activated.append(True))
            self.assertTrue(bool(activated))

    def test_f05_pending_deliveries_prioritizes_ready_behind_200_completed(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "many")
            ready_key = "4" * 64
            store.insert(ready_key, {}, "remote_ready")
            for idx in range(200):
                store.insert(f"{idx:064x}", {}, "completed_verified")
            reply = cli.dispatch(store, {"op": "pending-deliveries"})
            rows = reply["jobs"]
            self.assertEqual(len(rows), 200)
            self.assertEqual(rows[0]["jobId"], ready_key)
            self.assertEqual(rows[0]["status"], "remote_ready")
            self.assertEqual(reply["nextOffset"], 200)

    def test_f06_watcher_handles_missing_verified_at_and_continues_to_next_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            desktop = p / "desktop"
            desktop.mkdir()
            file = desktop / "ok.m4b"
            file.write_bytes(b"checked")
            st = file.stat()
            bad_key = "5" * 64
            proof = {
                "filename": file.name,
                "fileIdentity": [st.st_dev, st.st_ino, st.st_size, st.st_ctime_ns],
                "sha256": sha(file),
            }
            store = Store(p / "receipt")
            store.insert(bad_key, {"artifact": {"sha256": sha(file), "size": 7}}, "completed_verified")
            tr = _Wire(store)
            br = broker.Broker(tr, desktop, p / "cache", home=p, transports={"local": tr})
            atomic_json(br.local(bad_key) / "delivery.json", proof)
            br.retention_days = 5
            # Must not raise KeyError: 'verifiedAt'
            br.watch(_Once())

    def test_f07_authoritative_readiness_and_tier_selection(self):
        verdict = prov.assess_host_readiness(
            {
                "hardware": {"appleSilicon": False},
                "qualification": {"qualified": False},
                "summary": {"dependenciesReady": True, "modelsReady": True, "conversionEnabled": True},
            }
        )
        self.assertFalse(verdict["ready"])
        self.assertEqual(verdict["state"], "failed")

        with tempfile.TemporaryDirectory() as tmp:
            s = Store(Path(tmp) / "staging")
            health = cli.dispatch(s, {"op": "health"}, activate=lambda _: None)
            self.assertFalse(health["ready"])
            self.assertEqual(health["readiness"]["state"], "installation_required")
            with self.assertRaises(StudioError) as ctx:
                cli.upload(s, {"name": "x.txt", "size": 1, "language": "en", "start": False}, io.BytesIO(b"a"))
            self.assertEqual(ctx.exception.code, "host_not_ready")

    def test_f08_remote_provision_rolls_back_at_every_post_deploy_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            for idx, (setup_rc, health_rc, health_payload) in enumerate([
                (1, None, None),
                (20, None, None),
                (0, 1, None),
                (0, 0, {"version": version.RELEASE_VERSION, "engine": version.ENGINE_ID, "ready": False, "protocolVersion": 1}),
            ]):
                recorded = []

                def fake_run(*args, **kwargs):
                    cmd_str = " ".join(str(x) for x in args[0]) if args else ""
                    if "input" in kwargs:
                        recorded.append("deploy")
                        return SimpleNamespace(returncode=0, stdout=b"STUDIO98_PATH=/test/backends/example\n", stderr=b"")
                    if "STUDIO98_TX_ACTION=rollback" in cmd_str or ".previous-" in cmd_str:
                        recorded.append("rollback")
                        return SimpleNamespace(returncode=0, stdout="", stderr="")
                    recorded.append("health")
                    payload = health_payload or {}
                    return SimpleNamespace(returncode=health_rc, stdout=json.dumps(payload), stderr="")

                def fake_popen(*_args, **_kwargs):
                    recorded.append("setup")
                    return SimpleNamespace(stdout=[], wait=lambda: setup_rc)

                case_home = p / f"case_{idx}"
                case_home.mkdir()
                pm = prov.ProvisioningManager(home=case_home)
                with (
                    patch.object(prov, "Thread", _Inline),
                    patch.object(prov, "build_backend_archive", return_value=(b"demo", "a" * 64)),
                    patch.object(prov.subprocess, "run", fake_run),
                    patch.object(prov.subprocess, "Popen", fake_popen),
                ):
                    result = pm.start_remote_provision(
                        {"id": "remote:demo", "sshHost": "demo"},
                        on_deployed=lambda path, state, _v: recorded.append(("callback", path, state)),
                    )
                self.assertEqual(result["state"], "failed")
                self.assertIn("rollback", recorded, f"Expected rollback for setup={setup_rc}, health={health_rc}, trace={recorded}")

    def test_f10_redacts_multi_token_bearer_and_home_paths(self):
        err = str(api.service_error(ValueError("Authorization: Bearer FAKE_SENTINEL /Users/alice/secret.txt")))
        self.assertNotIn("FAKE_SENTINEL", err)
        self.assertNotIn("/Users/alice", err)

    def test_f12_descriptor_and_beta1_rejection(self):
        desc = version.release_descriptor()
        self.assertEqual(desc["version"], "1.0.0-beta.3")
        compat = version.evaluate_backend_compatibility(
            "1.0.0-beta.1",
            capabilities={"narrators": True, "narratorPreview": True, "protocolVersion": 19},
        )
        self.assertFalse(compat["compatible"])
        self.assertEqual(compat["code"], "version_mismatch")

    def test_rc17_rc18_sanitized_fixtures_all_narrators_recognized_and_checkpoint_replay(self):
        fixture_path = Path("tests/fixtures/rc17_rc18_compat/sample_compat_states.json")
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        for name, row in fixture["states"].items():
            resolved = narrators.resolve_narrator(row["data"]["language"], row["data"]["narrator"])
            self.assertEqual(resolved["id"], row["data"]["narrator"], f"Fixture {name} narrator not recognized")

        # Real checkpoint preservation replay: valid raw WAV checkpoint is reused with zero regeneration.
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            store = Store(p / "jobs")
            key = "9" * 64
            job_dir = store.directory(key)
            job_dir.mkdir(parents=True, exist_ok=True)
            src = job_dir / "source.txt"
            src.write_text("Capitolo uno.\n\nTesto di prova.", encoding="utf-8")
            prof = profiles.profile("it")
            row = {"id": 1, "chapter": 1, "title": "Ch 1", "source": "a", "start": 0, "end": 12, "text": "Capitolo uno", "boundary": 9}
            manifest_id = "f" * 64
            audio = (0.1 * np.sin(2 * np.pi * 220 * np.arange(book.RATE // 2) / book.RATE)).astype(np.float32)
            book.save_audio(job_dir, row, manifest_id, audio, 2, "initial")
            wav_path, saved = book.checkpoint(job_dir, row, manifest_id)
            self.assertTrue(wav_path.is_file())
            self.assertIsNotNone(saved)
            store.insert(
                key,
                {
                    "sourceName": "source.txt",
                    "extension": ".txt",
                    "sourceSha256": sha(src),
                    "language": "it",
                    "narrator": "gravitas",
                    "profile": prof,
                    "title": "Legacy Replay",
                    "author": "Test",
                    "previewOnly": False,
                },
                status="synthesizing",
            )
            store.recover()
            recovered = store.get(key)
            self.assertEqual(recovered["status"], "queued")
            self.assertEqual(recovered["profile"]["fingerprint"], prof["fingerprint"])
            _, saved_after = book.checkpoint(job_dir, row, manifest_id)
            self.assertEqual(saved_after["sha256"], saved["sha256"])


if __name__ == "__main__":
    unittest.main()
