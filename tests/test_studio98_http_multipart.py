"""Real HTTP multipart upload, narrator, and Chapter Inspector integration tests."""
import http.client
import json
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from studio98 import api, cli, store as store_mod  # noqa: E402


def build_minimal_epub(path: Path) -> bytes:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        zf.writestr("OEBPS/content.opf", '<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Cronache del Porto</dc:title><dc:creator>Studio Novantotto</dc:creator></metadata><manifest><item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/><item id="c2" href="ch2.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c1"/><itemref idref="c2"/></spine></package>')
        zf.writestr("OEBPS/ch1.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>Capitolo 1</h1><p>Prima frase del primo capitolo. Seconda frase del primo capitolo.</p></body></html>')
        zf.writestr("OEBPS/ch2.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>Capitolo 2</h1><p>Prima frase del secondo capitolo. Seconda frase del secondo capitolo.</p></body></html>')
    return path.read_bytes()


def encode_multipart(fields: list[tuple[str, str]], file_tuple: tuple[str, bytes] | None = None, boundary: str = "----Studio98Boundary77") -> tuple[str, bytes]:
    parts = []
    for key, val in fields:
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{val}\r\n".encode("utf-8")
        )
    if file_tuple is not None:
        fname, fbytes = file_tuple
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{fname}\"\r\nContent-Type: application/epub+zip\r\n\r\n".encode("utf-8")
            + fbytes + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return f"multipart/form-data; boundary={boundary}", b"".join(parts)


class _StoreService:
    def __init__(self, store):
        self.store = store

    def rpc(self, request, body=None):
        return cli.dispatch(self.store, request, body, activate=lambda _s: None)


class RealHttpMultipartTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = store_mod.Store(self.root / "data")
        ready = {"ready": True, "state": "ready", "conversionEnabled": True, "selectedQuantization": "6bit", "lowMemoryProfile": False, "dependenciesReady": True, "selectedWeightsReady": True, "missingComponents": []}
        p = mock.patch("studio98.provisioning.assess_host_readiness", return_value=ready)
        p.start()
        self.addCleanup(p.stop)
        self.epub_bytes = build_minimal_epub(self.root / "lezioni.epub")
        ui = self.root / "ui"
        ui.mkdir(parents=True, exist_ok=True)
        (ui / "index.html").write_text("<html></html>")
        self.server = api.create_server(_StoreService(self.store), port=0, token="test-token-studio98-multipart-012345", ui_root=ui)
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
        headers = {"Authorization": "Bearer test-token-studio98-multipart-012345", "Host": f"127.0.0.1:{self.port}"}
        if content_type:
            headers["Content-Type"] = content_type
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        hdrs = dict(resp.getheaders())
        conn.close()
        return resp.status, hdrs, data

    def test_multipart_upload_with_all_narrators_and_strict_validation(self):
        # 1. All 3 Italian + 5 English narrators succeed over real HTTP multipart
        for lang, narr in (("it", "original"), ("it", "gravitas"), ("it", "classic"),
                           ("en", "neutral_male"), ("en", "neutral_female"), ("en", "casual_male"),
                           ("en", "casual_female"), ("en", "cheerful_female")):
            ct, body = encode_multipart(
                [("language", lang), ("narrator", narr), ("title", f"Book {narr}"), ("author", "Studio Novantotto")],
                ("Lezioni americane.epub", self.epub_bytes),
            )
            status, _, raw = self._req("POST", "/api/v1/uploads", body=body, content_type=ct)
            self.assertEqual(status, 201, f"Failed for {lang}/{narr}: {raw}")
            job = json.loads(raw)
            self.assertEqual(job["language"], lang)
            self.assertEqual(job["narrator"], narr)

        # 2. Strict validation still rejects duplicate or unknown fields
        ct_dup, body_dup = encode_multipart(
            [("language", "it"), ("narrator", "original"), ("narrator", "gravitas")],
            ("lezioni.epub", self.epub_bytes),
        )
        status, _, raw = self._req("POST", "/api/v1/uploads", body=body_dup, content_type=ct_dup)
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(raw)["error"]["code"], "invalid_upload")

        ct_unk, body_unk = encode_multipart(
            [("language", "it"), ("unexpectedField", "x")],
            ("lezioni.epub", self.epub_bytes),
        )
        status, _, raw = self._req("POST", "/api/v1/uploads", body=body_unk, content_type=ct_unk)
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(raw)["error"]["code"], "invalid_upload")

        # 3. Cross-language narrator rejected with 422
        ct_bad, body_bad = encode_multipart(
            [("language", "en"), ("narrator", "gravitas")],
            ("lezioni.epub", self.epub_bytes),
        )
        status, _, raw = self._req("POST", "/api/v1/uploads", body=body_bad, content_type=ct_bad)
        self.assertEqual(status, 422)
        self.assertEqual(json.loads(raw)["error"]["code"], "unsupported_narrator")

    def test_narrators_preview_and_full_chapter_inspector_workflow(self):
        # 1. Narrator list and playable WAV preview endpoint
        status, _, raw = self._req("GET", "/api/v1/narrators")
        self.assertEqual(status, 200, raw)
        ids = [n["id"] for n in json.loads(raw)["narrators"]]
        self.assertEqual(ids, ["original", "gravitas", "classic", "neutral_male", "neutral_female", "casual_male", "casual_female", "cheerful_female"])

        status, hdrs, wav = self._req("GET", "/api/v1/preview?language=it&narrator=gravitas")
        self.assertEqual(status, 200, raw)
        self.assertEqual(hdrs["Content-Type"], "audio/wav")
        self.assertTrue(wav.startswith(b"RIFF"))

        # 2. Upload -> Analysis -> Section Text -> Chapter Inspector (rename, exclude, split/merge) -> Start
        ct, body = encode_multipart(
            [("language", "it"), ("narrator", "gravitas"), ("title", "Lezioni Americane")],
            ("Lezioni americane.epub", self.epub_bytes),
        )
        status, _, raw = self._req("POST", "/api/v1/uploads", body=body, content_type=ct)
        self.assertEqual(status, 201)
        job_id = json.loads(raw)["jobId"]

        status, _, raw = self._req("GET", f"/api/v1/jobs/{job_id}/analysis")
        self.assertEqual(status, 200, raw)
        analysis = json.loads(raw)
        self.assertTrue(analysis["analysis"]["completeness_verified"])
        sha_hex = analysis["metadata"]["analysisSha256"]

        status, _, raw = self._req("GET", f"/api/v1/jobs/{job_id}/section-text?section=1")
        self.assertEqual(status, 200, raw)
        self.assertIn("Prima frase", json.loads(raw)["text"])

        # Switch narrator without re-uploading
        status, _, raw = self._req(
            "POST", f"/api/v1/jobs/{job_id}/narrator",
            body=json.dumps({"narrator": "classic"}).encode("utf-8"),
            content_type="application/json",
        )
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)["narrator"], "classic")

        # Start conversion with Chapter Inspector edits
        selection = {
            "uploadId": job_id,
            "analysisSha256": sha_hex,
            "chapterSelection": {"exclude": [2], "titles": {"1": "Lezione Prima"}, "profile": "recommended"},
        }
        status, _, raw = self._req(
            "POST", "/api/v1/jobs",
            body=json.dumps(selection).encode("utf-8"),
            content_type="application/json",
        )
        self.assertEqual(status, 202, raw)
        started = json.loads(raw)
        self.assertEqual(started["status"], "queued")

    def test_broker_flags_legacy_public_backend_and_deterministic_silence_assembles(self):
        from studio98 import broker, book, transport
        import numpy as np

        class FakeSSH(transport.SSHTransport):
            def __init__(self, repo):
                self.host = "macmini"
                self.repo = repo

            def rpc(self, request, body=None):
                return {"version": "1.0.0-rc4", "capabilities": {"jobNarratorPreview": True}}

        b_legacy = broker.Broker(FakeSSH("~/Projects/Audiobook-Studio-98-Public"), self.root / "desktop", self.root / "cache")
        h_legacy = b_legacy.rpc({"op": "health"})
        self.assertTrue(h_legacy["legacyBackend"])
        self.assertFalse(h_legacy["backendCompatible"])

        # Deterministic silence chunk (leading_quiet_s=None, trailing_quiet_s=None) must assemble cleanly
        d = self.root / "silence_book"
        sr = book.RATE
        voice = (0.15 * np.sin(2 * np.pi * 140 * np.arange(sr) / sr)).astype(np.float32)
        silence = np.zeros(sr, dtype=np.float32)
        rows = [
            {"id": 1, "chapter": 1, "title": "Ch 1", "source": "a", "start": 0, "end": 5, "text": "One", "boundary": 9},
            {"id": 2, "chapter": 1, "title": "Ch 1", "source": "a", "start": 5, "end": 10, "text": "", "boundary": 9},
            {"id": 3, "chapter": 1, "title": "Ch 1", "source": "a", "start": 10, "end": 15, "text": "Two", "boundary": 9},
        ]
        manifest = {"id": "b" * 64, "title": "Silence Test", "author": "Tester", "cover_sha256": None,
                    "config": {"language": "it", "paragraph_ms": 190}, "chunks": rows}
        book.save_audio(d, rows[0], manifest["id"], voice, 5, "initial")
        book.save_audio(d, rows[1], manifest["id"], silence, 0, "deterministic_pause")
        book.save_audio(d, rows[2], manifest["id"], voice, 5, "initial")
        res = book.assemble(d, manifest)
        self.assertGreater(res["audio_s"], 2.5)


if __name__ == "__main__":
    unittest.main()
