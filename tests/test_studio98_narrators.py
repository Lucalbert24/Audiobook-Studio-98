"""Tests for language-dependent narrator selection, previews, and decoupled post-processing."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from studio98 import book, narrators, postprocess, profiles  # noqa: E402
from studio98.store import StudioError  # noqa: E402


class NarratorIntegrationTests(unittest.TestCase):
    def test_narrator_catalog_and_previews_exist(self):
        it_items = narrators.list_narrators("it")
        en_items = narrators.list_narrators("en")
        self.assertEqual([i["id"] for i in it_items], ["original", "gravitas", "classic"])
        self.assertEqual(
            [i["id"] for i in en_items],
            ["neutral_male", "neutral_female", "casual_male", "casual_female", "cheerful_female"],
        )
        for item in (*it_items, *en_items):
            p = narrators.preview_path(item["language"], item["id"])
            self.assertTrue(p.is_file(), f"Missing preview WAV: {p}")
            info = sf.info(p)
            self.assertEqual(info.samplerate, book.RATE)
            self.assertEqual(info.channels, 1)

    def test_english_profile_preserves_default_fingerprint(self):
        self.assertEqual(profiles.profile("en")["fingerprint"], profiles.profile("en", "neutral_male")["fingerprint"])
        self.assertNotEqual(profiles.profile("en")["fingerprint"], profiles.profile("en", "casual_female")["fingerprint"])

    def test_postprocess_none_is_identity_and_missing_praat_raises_cleanly(self):
        x = np.sin(2 * np.pi * 120 * np.arange(book.RATE) / book.RATE).astype(np.float32) * 0.2
        y = postprocess.apply_postprocess(x, book.RATE, "none")
        np.testing.assert_array_equal(x, y)

        with mock.patch.dict(sys.modules, {"parselmouth": None}):
            with self.assertRaises(StudioError) as ctx:
                postprocess._praat_prosody(x, book.RATE, postprocess.POSTPROCESS_CONFIGS["gravitas"]["prosody"])
            self.assertEqual(ctx.exception.code, "missing_voice_dsp")

    def test_assemble_with_postprocess_recalculates_chapters_and_preserves_raw(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            sr = book.RATE
            t = np.arange(sr) / sr
            sig = (0.15 * np.sin(2 * np.pi * 150 * t)).astype(np.float32)
            rows = [
                {"id": 1, "chapter": 1, "title": "Ch 1", "source": "a", "start": 0, "end": 10, "text": "One", "boundary": 9},
                {"id": 2, "chapter": 2, "title": "Ch 2", "source": "b", "start": 10, "end": 20, "text": "Two", "boundary": 9},
            ]
            manifest = {
                "id": "a" * 64,
                "title": "Test Book",
                "author": "Tester",
                "cover_sha256": None,
                "config": {"language": "it", "paragraph_ms": 190},
                "chunks": rows,
            }
            for row in rows:
                book.save_audio(d, row, manifest["id"], sig, 10, "initial")
            raw_before = (d / "wav" / "0000001.wav").read_bytes()

            # Simulate processed chunks without requiring optional praat/scipy in base test venv
            for row in rows:
                _, raw_rec = book.checkpoint(d, row, manifest["id"])
                book.save_processed_audio(d, row, manifest["id"], "gravitas", raw_rec["sha256"], sig * 0.9)

            res = book.assemble(d, manifest, postprocess_id="gravitas")
            self.assertEqual(res["postprocess"], "gravitas")
            self.assertEqual(len(res["chapters"]), 2)
            self.assertEqual((d / "wav" / "0000001.wav").read_bytes(), raw_before)
            self.assertIsNotNone(book.final_verified(d, manifest, "gravitas"))
            self.assertIsNone(book.final_verified(d, manifest, "classic"))

            # Regression test: open_book_artifact & verify_checkpoints must honor postprocess="gravitas"
            import json
            import shutil
            from studio98.cli import open_book_artifact
            from studio98.manifest import digest, verify_checkpoints
            from studio98.store import Store, StudioError
            from studio98.text import atomic_json, sha

            store = Store(Path(tmp) / "store_jobs")
            jid = "b" * 64
            jdir = store.directory(jid)
            jdir.mkdir(parents=True, exist_ok=True)
            base_manifest = {k: v for k, v in manifest.items() if k != "id"}
            valid_manifest = {"id": digest(base_manifest), **base_manifest}
            atomic_json(jdir / "manifest.json", valid_manifest)
            # Re-stamp checkpoints & assembly against valid_manifest["id"]
            for row in rows:
                book.save_audio(jdir, row, valid_manifest["id"], sig, 10, "initial")
                _, raw_rec = book.checkpoint(jdir, row, valid_manifest["id"])
                book.save_processed_audio(jdir, row, valid_manifest["id"], "gravitas", raw_rec["sha256"], sig * 0.9)
            assembled = book.assemble(jdir, valid_manifest, postprocess_id="gravitas")
            ev_path = jdir / "verification.json"
            atomic_json(ev_path, {
                "sourceComplete": True,
                "chapterStructureChecked": True,
                "waveformsChecked": True,
                "asrContentScreen": "passed",
                "unresolved": [],
                "postprocess": "gravitas",
                "postprocessScreen": "passed",
                "m4bValidated": True,
            })
            asm_rec = json.loads((jdir / "assembly.json").read_text(encoding="utf-8"))
            asm_rec["contentSha256"] = sha(ev_path)
            atomic_json(jdir / "assembly.json", asm_rec)
            store.insert(jid, {
                "title": "Test Book",
                "author": "Tester",
                "language": "it",
                "narrator": "gravitas",
                "artifact": {
                    "filename": "Test Book - Tester.m4b",
                    "size": (jdir / "audiobook.m4b").stat().st_size,
                    "sha256": assembled["sha256"],
                    "durationSeconds": assembled.get("duration", 1.0),
                    "chapters": 2,
                },
            }, status="remote_ready")

            ckpt_res = verify_checkpoints(jdir, valid_manifest)
            self.assertTrue(ckpt_res["verified_m4b"])
            header, m4b_path = open_book_artifact(store, jid, "book")
            self.assertEqual(header["sha256"], assembled["sha256"])
            self.assertEqual(m4b_path, jdir / "audiobook.m4b")

            # Mismatched narrator ("classic" vs "gravitas" receipt) must be rejected
            store.update(jid, narrator="classic")
            with self.assertRaises(StudioError):
                open_book_artifact(store, jid, "book")


if __name__ == "__main__":
    unittest.main()
