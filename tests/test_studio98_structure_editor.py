"""Tests for manual editorial chapter structure editing (merge, split, preview, manifest parity)."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from studio98.cli import dispatch
from studio98.engine import Render
from studio98.pipeline import execute
from studio98.profiles import profile as studio_profile
from studio98.store import Store, StudioError
from studio98.voxtral import REVISION


def _build_synthetic_italian_epub(target: Path) -> Path:
    """Create a self-contained multi-section Italian EPUB fixture without personal host paths."""
    para = (
        "Nel silenzio luminoso della biblioteca antica, il lettore osservava i fogli "
        "ordinati sul tavolo di quercia mentre la pioggia leggera batteva sui vetri alti. "
        "Ogni capitolo raccontava un viaggio attraverso città lontane, orologi meccanici, "
        "ponti di pietra e conversazioni notturne intorno al fuoco. "
    )
    long_body = "\n".join(f"<p>Paragrafo {idx}. {para * 4}</p>" for idx in range(1, 18))
    with zipfile.ZipFile(target, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
            "</container>",
        )
        zf.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<dc:title>Quaderni della Lanterna</dc:title>"
            "<dc:creator>Autore Demo</dc:creator>"
            "<dc:language>it</dc:language>"
            '<dc:identifier id="uid">urn:uuid:00000000-0000-0000-0000-000000000098</dc:identifier>'
            "</metadata>"
            "<manifest>"
            '<item id="s0" href="s0.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="s1" href="s1.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="s2" href="s2.xhtml" media-type="application/xhtml+xml"/>'
            "</manifest>"
            "<spine>"
            '<itemref idref="s0"/>'
            '<itemref idref="s1"/>'
            '<itemref idref="s2"/>'
            "</spine>"
            "</package>",
        )
        zf.writestr(
            "OEBPS/s0.xhtml",
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Presentazione</title></head>'
            "<body><h1>Presentazione</h1><p>" + (para * 3) + "</p></body></html>",
        )
        zf.writestr(
            "OEBPS/s1.xhtml",
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Premessa</title></head>'
            "<body><h1>Premessa</h1><p>" + (para * 3) + "</p></body></html>",
        )
        zf.writestr(
            "OEBPS/s2.xhtml",
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Capitolo Primo</title></head>'
            f"<body><h1>Capitolo Primo</h1>{long_body}</body></html>",
        )
    return target


class StructureEditorTest(unittest.TestCase):
    def _stage_epub(self, store, epub_path, lang="it"):
        raw = epub_path.read_bytes()
        sha256 = hashlib.sha256(raw).hexdigest()
        prof = studio_profile(lang)
        ident = hashlib.sha256(f"{sha256}:{prof['fingerprint']}".encode()).hexdigest()
        job_dir = store.directory(ident)
        job_dir.mkdir(parents=True, exist_ok=True)
        (job_dir / "source.epub").write_bytes(raw)
        store.insert(ident, {
            "sourceName": epub_path.name,
            "extension": ".epub",
            "sourceSha256": sha256,
            "language": lang,
            "profile": prof,
            "titleOverride": None,
            "authorOverride": None,
            "title": epub_path.stem,
            "author": "",
        }, status="uploaded")
        res = dispatch(store, {"op": "analysis", "jobId": ident})
        return ident, res["metadata"]["analysisSha256"], res["analysis"]

    def test_merge_split_preview_and_manifest_parity_on_epub(self):
        with tempfile.TemporaryDirectory() as tmp:
            epub_path = _build_synthetic_italian_epub(Path(tmp) / "quaderni.epub")
            store = Store(Path(tmp) / "store")
            ident, an_sha, _ = self._stage_epub(store, epub_path, "it")
            sec_text = dispatch(store, {"op": "section-text", "jobId": ident, "section": 3})
            self.assertGreater(sec_text["words"], 1000)
            self.assertTrue(sec_text["splitBoundaries"])
            split_off = sec_text["splitBoundaries"][0]["offset"]

            custom_structure = [
                {"title": "Introduzione e Premessa", "sources": [{"section": 1}, {"section": 2}]},
                {"title": "Capitolo Primo — Parte I", "sources": [{"section": 3, "start": 0, "end": split_off}]},
                {"title": "Capitolo Primo — Parte II", "sources": [{"section": 3, "start": split_off, "end": sec_text["characters"]}]},
            ]
            job = dispatch(store, {
                "op": "start",
                "jobId": ident,
                "analysisSha256": an_sha,
                "chapterSelection": {"exclude": [], "titles": {}, "profile": "recommended", "structure": custom_structure},
            }, activate=lambda _: None)
            self.assertEqual(job["status"], "queued")
            sel_dir = store.directory(job["jobId"])

            with self.assertRaises(StudioError):
                dispatch(store, {
                    "op": "start", "jobId": ident, "analysisSha256": an_sha,
                    "chapterSelection": {"structure": [
                        {"title": "Bad", "sources": [{"section": 3, "start": split_off, "end": sec_text["characters"]}]},
                        {"title": "Overlap", "sources": [{"section": 3, "start": 0, "end": split_off}]},
                    ]},
                })

            def fake_synth(s, j_id, d, manifest, preview):
                return []

            def fake_verify(s, j_id, d, manifest):
                rec = {"sourceComplete": True, "chapterStructureChecked": True, "waveformsChecked": True,
                       "asrContentScreen": "needs_review", "unresolved": [], "seconds": 0.1}
                (d / "verification.json").write_text(json.dumps(rec), encoding="utf-8")
                return rec

            with patch("studio98.pipeline.scan_audio"):
                execute(store, job, synth=fake_synth, verify=fake_verify,
                        counter=lambda _: lambda t: len(t), identify=lambda _: {"revision": REVISION})

            manifest = json.loads((sel_dir / "manifest.json").read_text(encoding="utf-8"))
            ed_chapters = []
            for row in manifest["chunks"]:
                self.assertLessEqual(len(row["text"]), manifest["config"]["chars"])
                if not ed_chapters or ed_chapters[-1] != (row["chapter"], row["title"]):
                    ed_chapters.append((row["chapter"], row["title"]))
            self.assertEqual(ed_chapters, [
                (1, "Introduzione e Premessa"),
                (2, "Capitolo Primo — Parte I"),
                (3, "Capitolo Primo — Parte II"),
            ])


if __name__ == "__main__":
    unittest.main()
