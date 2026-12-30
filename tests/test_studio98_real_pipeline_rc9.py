"""End-to-end validation of the consolidated real Studio98 application pipeline."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from studio98.book import RATE, make_plan, save_audio
from studio98.cli import dispatch
from studio98.ingest import ingest
from studio98.pipeline import execute, read_groups
from studio98.text import atomic_json
from studio98.profiles import profile as studio_profile
from studio98.store import Store
from studio98.voxtral import REVISION


class RealPipelineRc9Test(unittest.TestCase):
    def test_real_pipeline_compiler_adaptive_and_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_text = (
                "Capitolo 1\n\n"
                "La finestra s'apre ancora sul giardino; cfr. vol. 2, pp. 10-14.\n\n"
                "Nel secolo XX percorse 15 km fino al porto.\n\n"
                ". . .\n"
            )
            book = root / "test_book.txt"
            book.write_text(raw_text, encoding="utf-8")
            extracted = ingest(book)
            cfg = {**studio_profile("it"), "segment": "adaptive", "target": 240, "max_input": 420, "chars": 450}
            plan = make_plan(extracted["sections"], cfg, len)

            # Verify compiler + non-speech integration inside make_plan
            spoken_all = " ".join(r.get("spoken_text", r["text"]) for r in plan)
            self.assertIn("si apre ancora", spoken_all)
            self.assertIn("volume due, pagine da dieci a quattordici", spoken_all)
            self.assertIn("secolo ventesimo", spoken_all)
            self.assertIn("quindici chilometri", spoken_all)
            self.assertTrue(any(r.get("non_speech", {}).get("action") == "silence" for r in plan))

            store = Store(root / "jobs")
            raw_bytes = raw_text.encode("utf-8")
            ready = {"ready": True, "state": "ready", "conversionEnabled": True, "selectedQuantization": "6bit", "lowMemoryProfile": False, "dependenciesReady": True, "selectedWeightsReady": True, "missingComponents": []}
            with mock.patch("studio98.provisioning.assess_host_readiness", return_value=ready):
                uploaded = dispatch(
                    store,
                    {"op": "upload", "name": "test_book.txt", "language": "it", "author": "Test", "size": len(raw_bytes), "start": True},
                    raw_bytes,
                    activate=lambda _: None,
                )
            ident = uploaded["jobId"]

            def fake_synth(_store, _ident, directory, manifest, preview_only):
                (directory / "groups").mkdir(exist_ok=True)
                width = manifest["config"]["batch"]
                for offset in range(0, len(manifest["chunks"]), width):
                    rows = manifest["chunks"][offset:offset + width]
                    receipts = []
                    for row in rows:
                        is_sil = row.get("non_speech", {}).get("action") == "silence"
                        if is_sil:
                            audio = np.zeros(int(RATE * 0.8), dtype=np.float32)
                        else:
                            audio = (0.16 * np.sin(np.arange(RATE * 2) * (0.02 + row["id"] / 1000))).astype(np.float32)
                        receipts.append(save_audio(directory, row, manifest["id"], audio, 20, "deterministic_pause" if is_sil else "unit"))
                    atomic_json(directory / "groups" / f"{offset:07}.json", {
                        "manifest": manifest["id"],
                        "ids": [r["id"] for r in rows],
                        "wavs": [r["sha256"] for r in receipts],
                        "samples": sum(r["samples"] for r in receipts),
                        "rng": [[0, 1]],
                        "words": sum(len(r["text"].split()) for r in rows),
                        "seconds": 0.1,
                    })
                return read_groups(directory, manifest)[0]

            def fake_verify(_store, _ident, directory, manifest):
                data = {
                    "sourceComplete": True,
                    "chapterStructureChecked": True,
                    "waveformsChecked": True,
                    "asrContentScreen": "passed",
                    "unresolved": [],
                    "reviewIssues": [],
                    "recognizerUncertaintyChunks": [],
                    "rateAdvisoryChunks": [],
                    "pronunciationVerified": False,
                    "recovery": {},
                    "verifiedChunks": len(manifest["chunks"]),
                    "problematicChunks": 0,
                    "recoveredChunks": 0,
                    "manualReviewChunks": 0,
                    "seconds": 0.1,
                }
                atomic_json(directory / "verification.json", data)
                return data

            result = execute(
                store,
                store.claim(),
                synth=fake_synth,
                verify=fake_verify,
                counter=lambda _: len,
                identify=lambda _: {"engine": "voxtral-tts-mlx", "repo": "mlx-community/Voxtral-4B-TTS-2603-mlx-6bit", "revision": REVISION},
            )
            self.assertEqual(result["status"], "remote_ready")
            self.assertGreater(result["artifact"]["size"], 0)
            self.assertTrue((store.directory(ident) / "final.m4b").is_file() or any(store.directory(ident).glob("*.m4b")))


if __name__ == "__main__":
    unittest.main()
