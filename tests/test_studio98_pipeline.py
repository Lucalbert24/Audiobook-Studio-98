"""CPU workflow, durable state, profile, recovery and delivery regression tests."""
import io
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np

from studio98.text import atomic_json
from studio98.manifest import checked_manifest
from studio98.book import RATE, save_audio
from studio98.engine import InvalidOutput, Render
from studio98.broker import Broker
from studio98.cli import analysis_response, dispatch, open_book_artifact, wire_reply
from studio98.ingest import ingest
from studio98.pipeline import execute, read_groups, render_group, windows
from studio98.quality import content_faults, replacement_passes, screening
from studio98.recognize import comparisons
from studio98.text import tokens
from studio98.profiles import profile, profiles
from studio98.voxtral import REVISION
from studio98.store import Store, StudioError
from studio98.transport import LocalTransport

BOOK = b"Chapter One\n\nThe ferry finally reached the shore.\n\nChapter Two\n\nMiriam found the lost key by the garden wall.\n"


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root / "jobs")
        ready = {"ready": True, "state": "ready", "conversionEnabled": True, "selectedQuantization": "6bit", "lowMemoryProfile": False, "dependenciesReady": True, "selectedWeightsReady": True, "missingComponents": []}
        p = mock.patch("studio98.provisioning.assess_host_readiness", return_value=ready)
        p.start()
        self.addCleanup(p.stop)

    def request(self, operation, body=None, **options):
        return dispatch(self.store, {"op": operation, **options}, body, activate=lambda _: None)

    def upload(self, start=True):
        return self.request("upload", BOOK, name="Test Book.txt", language="en", author="Test Author",
                            size=len(BOOK), start=start)

    def bridge(self, request, body):
        if request["op"] == "download":
            receipt, path = open_book_artifact(self.store, request["jobId"], request["artifact"])
            return receipt, path.open("rb")
        return wire_reply(dispatch(self.store, request, body, activate=lambda _: None))

    def synth(self, store, ident, directory, manifest, preview):
        (directory / "groups").mkdir(exist_ok=True)
        width = manifest["config"]["batch"]
        for offset in range(0, len(manifest["chunks"]), width):
            path = directory / "groups" / f"{offset:07}.json"
            if path.exists():
                continue
            rows = manifest["chunks"][offset:offset+width]
            receipts = []
            for row in rows:
                audio = .16 * np.sin(np.arange(RATE * 2) * (.02 + row["id"] / 1000))
                receipts.append(save_audio(directory, row, manifest["id"], audio, 25, "unit"))
            atomic_json(path, {"manifest": manifest["id"], "ids": [r["id"] for r in rows],
                               "wavs": [r["sha256"] for r in receipts], "samples": sum(r["samples"] for r in receipts),
                               "rng": [[0, 1]], "words": sum(len(r["text"].split()) for r in rows), "seconds": .1})
            if preview:
                break
        return read_groups(directory, manifest)[0]

    def verify(self, store, ident, directory, manifest):
        rows = windows(directory, manifest, directory / "checks")
        self.assertEqual(len(rows), len(manifest["chunks"]))
        for row, chunk in zip(rows, manifest["chunks"], strict=True):
            self.assertEqual((row["text"], row["start"], row["end"]), (chunk["text"], chunk["start"], chunk["end"]))
        result = {"sourceComplete": True, "chapterStructureChecked": True, "waveformsChecked": True,
                  "asrContentScreen": "passed", "seconds": .1, "pronunciationVerified": False}
        atomic_json(directory / "verification.json", result)
        return result

    def execute(self, job):
        return execute(self.store, job, synth=self.synth, verify=self.verify,
                       counter=lambda _: lambda text: len(text.split()), identify=lambda _: {"revision": REVISION})

    def test_exact_profiles_and_named_chapters(self):
        self.assertEqual({p["id"] for p in profiles()}, {"voxtral-it", "voxtral-en"})
        p = self.root / "named.txt"
        p.write_bytes(BOOK)
        self.assertEqual([x[1] for x in ingest(p)["sections"]], ["Chapter One", "Chapter Two"])
        self.assertEqual(profile("en"), profile("en"))
        self.assertEqual(profile("it")["settings"]["voice"], "it_male")
        self.assertEqual(profile("en")["settings"]["voice"], "neutral_male")
        for record in profiles():
            self.assertEqual(record["settings"]["batch"], 1)
            self.assertTrue({"predictor_step", "sparse_topk", "style"}.isdisjoint(record["settings"]))

    def test_deduplication_preview_reuse_delivery_and_cleanup(self):
        request = self.upload(start=False)
        ident = request["jobId"]
        self.assertEqual(request["status"], "uploaded")
        self.request("preview", jobId=ident)
        self.assertEqual(self.execute(self.store.claim())["status"], "preview_ready")
        folder = self.store.directory(ident)
        first_wavs = {file.name: file.read_bytes() for file in (folder / "wav").glob("*.wav")}
        self.assertTrue(first_wavs)
        self.assertEqual(self.upload()["jobId"], ident)
        self.assertEqual(self.execute(self.store.claim())["status"], "remote_ready")
        self.assertEqual(first_wavs, {name: (folder / "wav" / name).read_bytes() for name in first_wavs})
        desktop = self.root / "desktop"
        desktop.mkdir()
        (desktop / "Test Book - Test Author.m4b").write_bytes(b"unrelated")
        bridge = Broker(LocalTransport(self.bridge), desktop, self.root / "client")
        remote = bridge.rpc({"op": "get", "jobId": ident})
        self.assertEqual(remote["status"], "remote_ready")
        self.assertNotIn("result", remote)
        self.assertTrue(bridge.open_artifact(ident, "preview").is_file())
        completed = bridge.delivery(ident)
        self.assertEqual(completed["status"], "completed_verified")
        self.assertEqual(completed["profileId"], "voxtral-en")
        self.assertEqual(completed["analysis"]["chapterCount"], 2)
        self.assertEqual(completed["delivery"]["outputPath"], completed["result"]["outputPath"])
        self.assertEqual(completed["artifact"]["sizeBytes"], completed["delivery"]["sizeBytes"])
        self.assertTrue(Path(completed["result"]["outputPath"]).name.endswith(" (2).m4b"))
        self.assertEqual((desktop / "Test Book - Test Author.m4b").read_bytes(), b"unrelated")
        self.assertEqual(bridge.delivery(ident)["result"], completed["result"])
        self.assertTrue(self.request("cleanup", jobId=ident)["intermediatesCleaned"])
        self.assertTrue(bridge.open_artifact(ident, "book").exists())
        match = self.request("lookup", jobId=ident, time=0)["match"]
        self.assertEqual(match["sourceSpans"], [{"source": "source.txt", "page": None,
                                                "start": match["start"], "end": match["end"]}])

    def test_edited_chapters_use_separate_checkpoint_and_original_source_offsets(self):
        original = self.upload(start=False)["jobId"]
        receipt = self.request("analysis", jobId=original)
        options = {"jobId": original, "analysisSha256": receipt["metadata"]["analysisSha256"],
                   "chapterSelection": {"exclude": [1], "titles": {"2": "A Key by the Wall"}}}
        job = self.request("start", **options)
        ident = job["jobId"]
        self.assertNotEqual(ident, original)
        self.assertEqual(self.request("start", **options)["jobId"], ident)
        self.assertEqual(self.store.get(original)["status"], "uploaded")
        self.assertEqual(self.execute(self.store.claim())["status"], "remote_ready")
        manifest = checked_manifest(self.store.directory(ident))
        self.assertEqual({(row["chapter"], row["source_chapter"], row["title"]) for row in manifest["chunks"]},
                         {(1, 2, "A Key by the Wall")})
        match = self.request("lookup", jobId=ident, time=0)["match"]
        self.assertGreater(match["sourceSpans"][0]["start"], 0)
        with self.assertRaises(StudioError):
            self.request("start", **{**options, "chapterSelection": {"exclude": [1, 2]}})

    def test_analysis_exposes_metadata_and_pages_large_receipts(self):
        ident = self.upload(start=False)["jobId"]
        receipt = self.request("analysis", jobId=ident)
        self.assertEqual(receipt["metadata"]["title"], "Test Book")
        self.assertEqual(receipt["metadata"]["author"], "Test Author")
        page = self.request("analysis", jobId=ident, field="chapters", offset=1)
        self.assertEqual([row["title"] for row in page["analysis"]["chapters"]], ["Chapter Two"])
        self.assertIsNone(page["nextOffset"])
        data = {"source_spans": [{"source": "a" * 150, "start": index} for index in range(6000)]}
        summary = analysis_response(data, {}, {})
        self.assertEqual(summary["fieldCounts"], {"source_spans": 6000})
        page = analysis_response(data, {}, {"field": "source_spans", "offset": 1})
        self.assertEqual(page["nextOffset"], 251)
        self.assertEqual(page["analysis"]["source_spans"][0]["start"], 1)

    def test_staged_analysis_pins_the_synthesis_manifest(self):
        ident = self.upload(start=False)["jobId"]
        receipt = self.request("analysis", jobId=ident)
        checksum = receipt["metadata"]["analysisSha256"]
        with self.assertRaisesRegex(StudioError, "Book analysis changed"):
            self.request("start", jobId=ident, analysisSha256="a" * 64)
        self.assertIsNone(self.store.claim())

        self.request("start", jobId=ident, analysisSha256=checksum)

        class ManifestReady(Exception):
            pass

        def stop_before_synthesis(*args):
            raise ManifestReady

        with self.assertRaises(ManifestReady):
            execute(self.store, self.store.claim(), synth=stop_before_synthesis,
                    counter=lambda _: lambda text: len(text.split()), identify=lambda _: {"revision": REVISION})

        manifest = checked_manifest(self.store.directory(ident))
        self.assertEqual(manifest["source_analysis_sha256"], checksum)
        self.assertEqual(list(dict.fromkeys((row["source"], row["title"]) for row in manifest["chunks"])),
                         [(row["section_id"], row["title"]) for row in receipt["analysis"]["chapters"]])

    def test_claim_cancel_reconnect_and_resume(self):
        ident = self.upload()["jobId"]
        self.assertIsNotNone(self.store.claim())
        self.assertIsNone(self.store.claim())
        self.request("cancel", jobId=ident)
        self.store.recover()
        self.assertEqual(self.request("get", jobId=ident)["status"], "cancelled")
        bridge = Broker(LocalTransport(self.bridge), self.root / "Desktop", self.root / "client")
        self.assertEqual(bridge.rpc({"op": "get", "jobId": ident})["status"], "cancelled")
        self.request("resume", jobId=ident)
        self.assertEqual(self.store.claim()["jobId"], ident)
        self.store.recover()
        self.assertEqual(self.store.claim()["jobId"], ident)
        self.assertTrue(self.request("events", jobId=ident, after=0)["events"])

    def test_failed_job_does_not_stop_the_persistent_worker(self):
        from unittest.mock import patch
        from studio98.cli import work
        broken = self.upload()["jobId"]
        second = self.request("upload", BOOK, name="Italian.txt", language="it", size=len(BOOK))["jobId"]

        def execute_job(store, job):
            if job["jobId"] == broken:
                store.update(broken, "verifying", totalChunks=10, progress={"verifiedChunks": 8})
                raise KeyError("private diagnostic detail")
            store.update(second, "preview_ready")

        with patch("studio98.cli.execute", execute_job):
            work(self.store)
        failed = self.store.get(broken)
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["error"]["stage"], "verifying")
        self.assertTrue(failed["error"]["verificationResumable"])
        self.assertEqual((failed["error"]["completedChunks"], failed["error"]["remainingChunks"]), (8, 2))
        self.assertEqual(self.store.get(second)["status"], "preview_ready")
        self.assertIn("private diagnostic detail", (self.store.directory(broken) / "technical.log").read_text())
        self.assertNotIn("private diagnostic detail", str(self.store.events(broken, 0)))

    def test_delivery_preconditions_and_upload_size(self):
        ident = self.upload()["jobId"]
        with self.assertRaises(StudioError):
            self.request("delivered", jobId=ident, sha256="0" * 64)
        with self.assertRaises(StudioError):
            self.request("cleanup", jobId=ident)
        with self.assertRaises(StudioError):
            self.request("upload", io.BytesIO(b"short"), name="broken.txt", language="it", size=50)

    def test_duplicate_and_missing_render_are_rejected(self):
        ident = self.upload()["jobId"]
        self.execute(self.store.claim())
        folder = self.store.directory(ident)
        manifest = checked_manifest(folder)
        row = manifest["chunks"][0]
        wave = .16 * np.sin(np.arange(RATE) * .03)

        class Duplicate:
            def render(self, *_):
                yield Render(row["id"], wave, 1)
                yield Render(row["id"], wave, 1)

        class Missing:
            def render(self, *_):
                yield from []

        with self.assertRaises(InvalidOutput):
            render_group(Duplicate(), folder / "duplicate", manifest, [row])
        with self.assertRaises(InvalidOutput):
            render_group(Missing(), folder / "missing", manifest, [row])

    def test_resume_reuses_partial_waveform_without_calling_the_renderer(self):
        folder = self.root / "partial"
        manifest = {"id": "test"}
        row = {"id": 1, "text": "A previously synthesized passage."}
        audio = .16 * np.sin(np.arange(RATE * 2) * .03)
        record = save_audio(folder, row, manifest["id"], audio, 25, "unit")

        class DoNotRender:
            def render(self, *_):
                raise AssertionError("A valid waveform was rendered again")

        self.assertEqual(render_group(DoNotRender(), folder, manifest, [row]), [record])

    def test_voxtral_rejects_truncated_or_non_mono_audio(self):
        from types import SimpleNamespace
        from studio98.voxtral import StudioVoxtral

        engine = StudioVoxtral.__new__(StudioVoxtral)
        engine.guard = lambda: None
        engine.decode_s = 0.0
        engine.config = {"voice": "it_male", "seed": 2026, "max_tokens": 10}
        engine.mx = SimpleNamespace(random=SimpleNamespace(seed=lambda _: None))
        row = {"id": 1, "text": "Prova."}
        for audio, tokens in [(np.ones(RATE), 10), (np.ones((2, RATE)), 9)]:
            engine.model = SimpleNamespace(generate=lambda **_: [SimpleNamespace(
                audio=audio, token_count=tokens, sample_rate=RATE)])
            with self.assertRaises(InvalidOutput):
                list(engine.render([row], 1, 1))

    def test_quality_policy_distinguishes_rate_omissions_and_bad_asr(self):
        text = "Il sentiero passa sotto i rami che coprono tutta la valle."
        row = {"chapter": 1, "flags": ["rate"], "text": text}

        def measurement(hypothesis):
            return {**comparisons(row, hypothesis), "hypothesis": hypothesis}

        good = measurement(text)
        omission = measurement("Il sentiero passa sotto i rami tutta la valle.")
        issues, warnings, rates = screening([row], {1: omission}, {1: good})
        self.assertEqual((issues, warnings, rates), ([], [1], [1]))
        issues, warnings, _ = screening([row], {1: omission}, {1: omission})
        self.assertEqual([issue["code"] for issue in issues], ["omission"])
        self.assertEqual(warnings, [])
        runaway = measurement("le voci " * 120)
        issues, warnings, _ = screening([{**row, "flags": ["clipping"]}], {1: omission}, {1: runaway})
        self.assertEqual(issues, [{"chunkId": 1, "code": "audio_quality", "flags": ["clipping"]}])
        self.assertEqual(warnings, [1])

    def test_current_review_evidence_can_be_approved_without_rerender_or_rescore(self):
        from unittest.mock import patch
        ident = self.upload()["jobId"]
        initial = self.store.claim()

        def needs_review(store, job, directory, manifest):
            receipt = self.verify(store, job, directory, manifest)
            receipt.update(asrContentScreen="needs_review", unresolved=[1])
            atomic_json(directory / "verification.json", receipt)
            return receipt

        def run(job, synth, verify):
            return execute(self.store, job, synth=synth, verify=verify,
                           counter=lambda _: lambda text: len(text.split()), identify=lambda _: {"revision": REVISION})

        result = run(initial, self.synth, needs_review)
        self.assertEqual(result["status"], "needs_review")
        receipt, audio = open_book_artifact(self.store, ident, "review-1")
        self.assertEqual(receipt["size"], audio.stat().st_size)
        token = result["verification"]["reviewEvidenceSha256"]
        for invalid in ({"accept": False, "evidenceSha256": token},
                        {"accept": True, "evidenceSha256": "0" * 64}):
            with self.assertRaises(StudioError):
                self.request("accept-review", jobId=ident, **invalid)
        approval = self.request("accept-review", jobId=ident, accept=True, evidenceSha256=token)
        self.assertEqual(approval["status"], "queued")
        job = self.store.claim()
        with patch("studio98.pipeline.process_stage", side_effect=AssertionError("unexpected synthesis or ASR")):
            from studio98.pipeline import isolated_synthesis
            result = run(job, isolated_synthesis, lambda *_: self.fail("unexpected rescoring"))
        self.assertEqual(result["status"], "remote_ready")
        self.assertEqual(result["verification"]["asrContentScreen"], "needs_review")
        self.assertEqual(result["verification"]["userAcceptedReview"]["evidenceSha256"], token)
        self.assertTrue(open_book_artifact(self.store, ident, "book")[1].is_file())

    def test_source_extraction_failure_cannot_be_approved(self):
        ident = self.upload()["jobId"]
        self.store.update(ident, "needs_review", verification={"sourceComplete": False},
                          error={"code": "chapter_review"})
        with self.assertRaises(StudioError):
            self.request("accept-review", jobId=ident, accept=True, evidenceSha256="0" * 64)

    def test_candidate_clears_the_audio_gate_without_requiring_lower_wer_than_zero(self):
        text = "Il vento di ponente porta le barche fino al porto."
        words = tokens(text)

        def measurement(hypothesis):
            return {**comparisons({"text": text}, hypothesis), "hypothesis": hypothesis}

        old = {"seconds": 5, "flags": ["clipping"]}
        clean = {"seconds": 5, "flags": []}
        good = measurement(text)
        short = measurement("Il vento di ponente porta le barche.")
        self.assertEqual([item["code"] for item in content_faults(short, short, words)], ["truncation"])
        self.assertTrue(replacement_passes(words, good, good, old, clean, [{"code": "audio_quality"}]))
        self.assertFalse(replacement_passes(words, good, short, old, clean, []))
        self.assertFalse(replacement_passes(words, good, good, old, old, []))
        self.assertFalse(replacement_passes(words, good, good, old, {**clean, "seconds": 1}, []))

    def test_unscorable_symbols_and_spelling_do_not_confirm_omission(self):
        text = "Si chiama De Angelis e conosce il mare."
        reference = {"text": text}
        combined = "Si chiama DeAngelis e conosce il mare."
        result = {**comparisons(reference, combined), "hypothesis": combined}
        self.assertEqual(content_faults(result, result, tokens(text)), [])
        row = {"text": "="}
        hypotheses = ["un due tre quattro cinque", "un due sei sette otto"]
        results = [{**comparisons(row, h), "hypothesis": h} for h in hypotheses]
        self.assertEqual(content_faults(*results, []), [])
        self.assertEqual(content_faults(results[0], results[0], []), [{"code": "unscorable_source"}])


if __name__ == "__main__":
    unittest.main()
