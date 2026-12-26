"""Tests for controller UI preferences persistence, Voice Library API, and HTTP Range audio seeking."""
from __future__ import annotations

from http.client import HTTPConnection
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest

from studio98.api import create_server
from studio98.preferences import load_ui_preferences, preferences_path, save_ui_preferences
from studio98.runtime import ROOT


class _MinimalService:
    def __init__(self, home: Path):
        self.home = home

    def rpc(self, request, body=None):
        return {"ok": True}


class Beta1PreferencesAndVoiceLibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "studio_home"
        self.service = _MinimalService(self.home)
        self.server = create_server(self.service, host="127.0.0.1", port=0, ui_root=ROOT / "ui")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        self.auth = {"Authorization": f"Bearer {self.server.token}"}

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None, extra_headers: dict | None = None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            headers = dict(self.auth)
            if extra_headers:
                headers.update(extra_headers)
            payload = None
            if body is not None:
                payload = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
                headers["Content-Length"] = str(len(payload))
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, dict(resp.getheaders()), raw
        finally:
            conn.close()

    def test_ui_preferences_persist_across_reloads_and_validate_locale(self):
        status0, _, raw0 = self._req("GET", "/api/v1/ui-preferences")
        self.assertEqual(status0, 200)
        initial = json.loads(raw0)
        self.assertIsNone(initial["interfaceLocale"])
        self.assertFalse(initial["languageSelected"])

        status1, _, raw1 = self._req("POST", "/api/v1/ui-preferences", {"interfaceLocale": "it", "languageSelected": True})
        self.assertEqual(status1, 200)
        saved = json.loads(raw1)
        self.assertEqual(saved["interfaceLocale"], "it")
        self.assertTrue(saved["languageSelected"])

        pfile = preferences_path(self.home)
        self.assertTrue(pfile.is_file())
        self.assertEqual(os.stat(pfile).st_mode & 0o777, 0o600)
        self.assertEqual(load_ui_preferences(self.home)["interfaceLocale"], "it")

        # Invalid locale is rejected cleanly with diagnostic code
        status_bad, _, raw_bad = self._req("POST", "/api/v1/ui-preferences", {"interfaceLocale": "fr"})
        self.assertEqual(status_bad, 400)
        self.assertEqual(json.loads(raw_bad)["error"]["code"], "invalid_preferences")
        self.assertEqual(save_ui_preferences({"interfaceLocale": "en"}, self.home)["interfaceLocale"], "en")

    def test_voice_library_manifest_and_http_range_audio_seeking_without_installed_models(self):
        # Note: self.home has zero installed models or runtimes!
        status_mf, _, raw_mf = self._req("GET", "/api/v1/voice-library")
        self.assertEqual(status_mf, 200)
        mf = json.loads(raw_mf)
        self.assertEqual(len(mf["narrators"]), 8)
        self.assertEqual(mf["engine"]["quantization"], "6-bit")

        for entry in mf["narrators"]:
            lang = entry["language"]
            nid = entry["id"]
            st_full, hdr_full, body_full = self._req(
                "GET", f"/api/v1/voice-library/audio?language={lang}&narrator={nid}"
            )
            self.assertEqual(st_full, 200)
            self.assertEqual(hdr_full.get("Content-Type"), "audio/mp4")
            self.assertEqual(hdr_full.get("Accept-Ranges"), "bytes")
            self.assertEqual(len(body_full), entry["media"]["bytes"])

            # Verify HTTP 206 Partial Content for WebKit/WKWebView seek bar scrubbing
            st_part, hdr_part, body_part = self._req(
                "GET",
                f"/api/v1/voice-library/audio?language={lang}&narrator={nid}",
                extra_headers={"Range": "bytes=100-1099"},
            )
            self.assertEqual(st_part, 206)
            self.assertEqual(len(body_part), 1000)
            self.assertEqual(body_part, body_full[100:1100])
            self.assertIn(f"bytes 100-1099/{entry['media']['bytes']}", hdr_part.get("Content-Range", ""))


if __name__ == "__main__":
    unittest.main()
