"""Automatic Recovery regressions for preserved audio, bounded retries and split coverage."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from studio98.book import RATE, checkpoint, save_audio
from studio98.profiles import profile
from studio98.recognize import comparisons
from studio98.recovery import (attempt_directory, candidate_id, original_checkpoint,
                               recover, recovery_parts)
from studio98.text import atomic_json, load_json, sha


class RecoveryTest(unittest.TestCase):
    def test_three_attempts_reuse_evidence_and_never_request_valid_chunk(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            first = {"id": 1, "chapter": 1, "start": 0, "end": 24, "raw": "The other ferry sailed.",
                     "text": "The other ferry sailed."}
            second = {"id": 2, "chapter": 2, "start": 0, "end": 28, "raw": "The small red ferry sailed.",
                      "text": "The small red ferry sailed."}
            manifest = {"id": "test", "chunks": [first, second], "config": profile("en")["settings"]}
            shape = np.sin(np.arange(RATE * 2) * .03).astype("float32")
            for row in manifest["chunks"]:
                save_audio(folder, row, manifest["id"], .14 * shape, 20, "original")
            original, before = checkpoint(folder, second, manifest["id"])
            other, saved = checkpoint(folder, first, manifest["id"])
            visited = []

            def process(store, ident, args, log, code, message, **options):
                if args[0] == "recover-audio":
                    request = load_json(folder / "recovery/pending.json")
                    self.assertEqual(request["ids"], [2])
                    attempt = request["attempt"]
                    visited.append(attempt)
                    take = attempt_directory(folder, second, attempt)
                    identity = candidate_id(manifest, second, attempt)
                    audio = shape * (1.01 if attempt < 3 else .22)
                    save_audio(take, second, identity, audio, 20, "candidate")
                    atomic_json(take / "candidate.json", {"seconds": .1, "parts": []})
                else:
                    peer = args[-1] == "--peer"
                    for scores in args[1:-1] if peer else args[1:]:
                        record = load_json(scores / "windows.json")["windows"][0]
                        hypothesis = second["text"]
                        atomic_json(scores / ("matched-peer.json" if peer else "matched-whisper.json"),
                                    {"segments": [{**record, **comparisons(record, hypothesis),
                                                   "hypothesis": hypothesis}]})

            class Store:
                root = folder
                def progress(self, *args, **kwargs):
                    pass

            issues = [{"chunkId": 2, "code": "audio_quality", "flags": ["clipping"]}]
            with patch("studio98.pipeline.process_stage", process):
                attempts, selected = recover(Store(), "test", folder, manifest, issues, 2)
                self.assertEqual(selected, {2})
                self.assertEqual(visited, [1, 2, 3])
                self.assertEqual([item["accepted"] for item in attempts], [False, False, True])
                self.assertNotEqual(sha(original), before["sha256"])
                self.assertEqual(sha(original_checkpoint(folder, second, manifest)[0]), before["sha256"])
                self.assertEqual(sha(other), saved["sha256"])
                self.assertEqual(recover(Store(), "test", folder, manifest, issues, 2)[1], {2})
                self.assertEqual(visited, [1, 2, 3])

    def test_split_retains_spaces_offsets_and_transcript(self):
        paragraphs = ["Il marinaio tornò al molo e guardò le luci della città.",
                      "La barca proseguì lungo la costa, fino a scomparire dietro il promontorio.",
                      "Quando il vento si alzò, la ragazza chiuse la finestra e tornò a leggere."]
        raw = "  " + "\n\n".join(paragraphs) + "\n"
        row = {"raw": raw, "text": " ".join(raw.split())}
        parts = recovery_parts(row, profile("it")["settings"], 3)
        self.assertGreater(len(parts), 1)
        self.assertEqual("".join(raw[start:end] for start, end, _ in parts), raw)
        self.assertEqual(" ".join(text for _, _, text in parts), row["text"])
