"""Loopback HTTP contract coverage without a remote worker or inference."""
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import sys
import tempfile
from threading import Thread
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from studio98.api import SESSION_COOKIE, create_server

TOKEN = "local_test_token_" + "X" * 40
JSON = "application/json"


class DemoService:
    def __init__(self, base):
        self.base = base
        self.calls = []
        self.ready = False
        self.review = False
        self.artifact = base / "Delivered.m4b"
        self.artifact.write_bytes(b"0123456789")
        self.final_digest = hashlib.sha256(self.artifact.read_bytes()).hexdigest()

    def status(self):
        if self.review and self.ready:
            return {"jobId": "book-1", "status": "needs_review", "error": {"message": "A real concern remains."}}
        if not self.ready:
            return {"jobId": "book-1", "status": "remote_ready", "durationSeconds": 41,
                    "artifact": {"sha256": "b" * 64, "path": "/remote/book.m4b"}}
        return {"jobId": "book-1", "status": "completed_verified", "durationSeconds": 41,
                "delivery": {"verified": True, "path": str(self.artifact), "sha256": self.final_digest}}

    def rpc(self, request, body=None):
        self.calls.append((request, body))
        op = request["op"]
        if op == "health":
            return {"host": "studio-server", "gpuStatus": "unknown", "connected": False}
        if op == "profiles":
            return {"profiles": [{"id": "voxtral-en", "language": "en"}, {"id": "voxtral-it", "language": "it"}]}
        if op == "accept-review":
            return {"jobId": request["jobId"], "status": "queued"}
        if op == "upload":
            return {"jobId": "book-1", "status": "queued" if request["start"] else "uploaded"}
        if op == "start":
            return {"jobId": request["jobId"], "status": "queued"}
        if op == "get":
            if request["jobId"] != "book-1":
                return {"error": {"code": "not_found", "message": "Unknown job."}}
            return self.status()
        if op == "events":
            self.ready = True
            return {"events": [
                {"id": 4, "type": "log", "line": "An earlier event."},
                {"id": 5, "type": "progress", "stageKey": "deliver", "stageLabel": "Assembled remotely",
                 "progress": 96, "etaSeconds": None},
                {"id": 6, "type": "complete", "result": {"outputPath": "/remote/book.m4b"}},
            ]}
        if op == "analysis":
            return {"sections": [], "excluded": []}
        if op == "list":
            return {"jobs": [self.status(), {"jobId": "unverified", "status": "completed_verified"}]}
        if op == "lookup":
            return {"source": "chapter", "time": request["time"]}
        if op in {"cancel", "resume", "preview", "cleanup", "storage"}:
            return {"jobId": request.get("jobId"), "status": "queued"}
        raise RuntimeError("Unknown demo operation.")

    def delivery(self, ident):
        self.ready = True
        return self.status()

    def open_artifact(self, ident, artifact):
        if artifact == "book" and not self.ready:
            error = ValueError("Artifact has not been verified locally.")
            error.code = "artifact_unavailable"
            raise error
        return self.artifact


def multipart(filename, file, fields):
    boundary = "studio98-test-envelope"
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
             "Content-Type: application/octet-stream\r\n\r\n".encode() + file + b"\r\n"]
    parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
              for name, value in fields]
    return b"".join(parts) + f"--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


class ApiTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        ui = base / "ui"
        (ui / "src").mkdir(parents=True)
        (ui / "index.html").write_text("<html><head></head><body>Studio</body></html>")
        (ui / "src" / "app.js").write_text("export const ready = true;")
        (ui / "internal.txt").write_text("must not be served")
        self.service = DemoService(base)
        self.server = create_server(self.service, port=0, token=TOKEN, ui_root=ui,
                                    max_upload=1024, poll_interval=.01)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.worker = Thread(target=self.server.serve_forever, kwargs={"poll_interval": .025}, daemon=True)
        self.worker.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(timeout=1)

    def request(self, method, path, body=None, headers=None, *, auth=True):
        headers = dict(headers or {})
        if auth:
            headers.setdefault("Authorization", f"Bearer {TOKEN}")
        client = HTTPConnection("127.0.0.1", self.server.server_port, timeout=2)
        try:
            client.request(method, path, body, headers)
            reply = client.getresponse()
            return reply.status, dict(reply.getheaders()), reply.read()
        finally:
            client.close()

    def session(self):
        status, headers, _ = self.request("POST", "/api/v1/session")
        self.assertEqual(status, 200)
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        self.assertTrue(cookie.startswith(f"{SESSION_COOKIE}="))
        self.assertNotIn(TOKEN, cookie)
        return cookie

    def test_api_denies_unauthenticated_access_and_untrusted_origins(self):
        self.assertEqual(self.request("GET", "/api/health", auth=False)[0], 401)
        self.assertEqual(self.request("GET", "/api/health", headers={"Host": "studio.invalid"})[0], 403)
        self.assertEqual(self.request("GET", "/api/health", headers={"Origin": "http://127.0.0.1:7777"})[0], 403)
        self.assertEqual(self.request("GET", "/api/jobs/book-1/events",
                                      headers={"Sec-Fetch-Site": "same-site"})[0], 403)
        self.assertEqual(self.service.calls, [])

    def test_session_and_same_origin_frontend(self):
        cookie = self.session()
        status, _, entry = self.request("GET", "/", headers={"Cookie": cookie}, auth=False)
        self.assertEqual(status, 200)
        self.assertIn(b'/__studio98_boot.js', entry)
        self.assertNotIn(TOKEN.encode(), entry)
        self.assertEqual(self.request("GET", "/src/app.js", headers={"Cookie": cookie}, auth=False)[0], 200)
        self.assertEqual(self.request("GET", "/internal.txt", headers={"Cookie": cookie}, auth=False)[0], 404)
        self.assertEqual(self.request("GET", "/src/%2e%2e/internal.txt", headers={"Cookie": cookie}, auth=False)[0], 404)
        self.assertEqual(self.request("POST", "/api/v1/jobs/book-1/cancel",
                                      headers={"Cookie": cookie}, auth=False)[0], 403)
        self.assertEqual(self.request("POST", "/api/v1/jobs/book-1/cancel",
                                      headers={"Cookie": cookie, "Origin": self.origin}, auth=False)[0], 200)

    def test_existing_adapter_posts_one_file_job_with_voxtral_only(self):
        book, media = multipart("Città di vetro.epub", b"PK\x03\x04\x00\x90\xef\x00\xff", [
            ("language", "it"), ("engine", "kokoro-mlx"), ("profileId", "it-kokoro-balanced"),
            ("title", "Untitled Book"), ("author", "Unknown Author"),
        ])
        code, _, payload = self.request("POST", "/api/jobs", book, {"Content-Type": media})
        self.assertEqual(code, 202)
        self.assertEqual(json.loads(payload)["profileId"], "voxtral-it")
        request, source = self.service.calls[-1]
        self.assertEqual(request, {"op": "upload", "name": "Città di vetro.epub", "language": "it", "title": "",
                                   "author": "", "size": len(source), "start": True})
        self.assertEqual(source, b"PK\x03\x04\x00\x90\xef\x00\xff")

    def test_current_gemini_adapter_profile_and_verified_library(self):
        contents, media = multipart("Book.txt", b"Text.", [
            ("title", "Book"), ("author", ""), ("language", "en"), ("profile", "voxtral-en"),
        ])
        code, _, body = self.request("POST", "/api/jobs", contents, {"Content-Type": media})
        self.assertEqual((code, json.loads(body)["profileId"]), (202, "voxtral-en"))
        contents, media = multipart("provided_file.epub", b"PK\x03\x04payload", [
            ("title", "provided file"), ("author", "Unknown Author"), ("language", "en"),
        ])
        code, _, _ = self.request("POST", "/api/v1/jobs", contents, {"Content-Type": media})
        self.assertEqual(code, 202)
        self.assertEqual((self.service.calls[-1][0]["title"], self.service.calls[-1][0]["author"]), ("", ""))
        _, _, body = self.request("GET", "/api/library")
        self.assertEqual(json.loads(body)["items"], [])
        self.service.ready = True
        _, _, body = self.request("GET", "/api/library")
        self.assertEqual([book["jobId"] for book in json.loads(body)["items"]], ["book-1"])
        code, headers, body = self.request("GET", "/api/library/book-1/download")
        self.assertEqual((code, body), (200, b"0123456789"))
        self.assertIn("attachment", headers["Content-Disposition"])

    def test_review_approval_requires_explicit_current_evidence(self):
        route = "/api/v1/jobs/book-1/accept-review"
        headers = {"Content-Type": JSON}
        self.assertEqual(self.request("POST", route, b'{"accept":false}', headers)[0], 400)
        evidence = "a" * 64
        body = json.dumps({"accept": True, "evidenceSha256": evidence}).encode()
        code, _, receipt = self.request("POST", route, body, headers)
        self.assertEqual((code, json.loads(receipt)["status"]), (202, "queued"))
        self.assertEqual(self.service.calls[-1][0]["evidenceSha256"], evidence)
        self.assertEqual(self.request("GET", "/api/v1/jobs/book-1/review-audio?chunk=oops")[0], 400)

    def test_versioned_upload_and_job_start_are_distinct(self):
        code, _, result = self.request("POST", "/api/v1/uploads?name=Test.txt&language=en", b"Real book.",
                                       {"Content-Type": "application/octet-stream"})
        self.assertEqual(code, 201)
        self.assertEqual(json.loads(result)["status"], "uploaded")
        self.assertFalse(self.service.calls[-1][0]["start"])
        code, _, _ = self.request("POST", "/api/v1/jobs", b'{"uploadId":"book-1"}', {"Content-Type": JSON})
        self.assertEqual(code, 202)
        self.assertEqual(self.service.calls[-1][0], {"op": "start", "jobId": "book-1"})
        checksum = "a" * 64
        body = json.dumps({"uploadId": "book-1", "analysisSha256": checksum}).encode()
        self.assertEqual(self.request("POST", "/api/v1/jobs", body, {"Content-Type": JSON})[0], 202)
        self.assertEqual(self.service.calls[-1][0],
                         {"op": "start", "jobId": "book-1", "analysisSha256": checksum})
        self.assertEqual(self.request("GET", "/api/v1/jobs/book-1/cover", auth=False)[0], 401)

    def test_rejects_malformed_oversized_and_unsupported_uploads(self):
        binary = {"Content-Type": "application/octet-stream"}
        self.assertEqual(self.request("POST", "/api/v1/uploads?name=Book.txt&language=it", b"x" * 1025, binary)[0], 413)
        self.assertEqual(self.request("POST", "/api/v1/uploads?name=..%2FBook.txt&language=it", b"x", binary)[0], 415)
        self.assertEqual(self.request("POST", "/api/v1/uploads?name=Book.pdf&language=it", b"x", binary)[0], 415)
        self.assertEqual(self.request("POST", "/api/v1/uploads?name=Book.txt&language=it&language=en", b"x", binary)[0], 400)
        self.assertEqual(self.request("POST", "/api/v1/uploads?name=Book.txt&language=it&engine=kokoro-mlx",
                                      b"x", binary)[0], 422)
        self.assertEqual(self.service.calls, [])

    def test_eventsource_replays_cursor_and_waits_for_local_delivery(self):
        cookie = self.session()
        code, headers, body = self.request("GET", "/api/jobs/book-1/events",
                                           headers={"Cookie": cookie, "Last-Event-ID": "4"}, auth=False)
        self.assertEqual(code, 200)
        self.assertIn("text/event-stream", headers["Content-Type"])
        events = [json.loads(line[6:]) for line in body.splitlines() if line.startswith(b"data: ")]
        self.assertEqual([event["type"] for event in events], ["progress", "complete"])
        self.assertIsNone(events[0]["etaSeconds"])
        self.assertEqual(events[1]["result"]["outputPath"], str(self.service.artifact))
        self.assertEqual(events[1]["result"]["sha256"], self.service.final_digest)
        self.assertNotIn(b"/remote/book.m4b", body)
        self.assertIn(({"op": "events", "jobId": "book-1", "after": 4}, None), self.service.calls)

    def test_review_event_is_not_completion(self):
        self.service.review = True
        status, _, body = self.request("GET", "/api/v1/jobs/book-1/events")
        self.assertEqual(status, 200)
        self.assertIn(b"needs_review", body)
        self.assertNotIn(b'"type":"complete"', body)

    def test_job_history_does_not_promote_unproven_completions(self):
        code, _, result = self.request("GET", "/api/v1/jobs")
        self.assertEqual(code, 200)
        jobs = json.loads(result)["jobs"]
        self.assertEqual(jobs[0]["status"], "remote_ready")
        self.assertEqual(jobs[1]["status"], "delivery_pending")

    def test_artifact_gate_and_byte_ranges(self):
        self.assertEqual(self.request("GET", "/api/v1/jobs/book-1/artifact")[0], 409)
        self.assertEqual(self.request("POST", "/api/v1/jobs/book-1/delivery")[0], 200)
        status, headers, body = self.request("GET", "/api/v1/jobs/book-1/artifact", headers={"Range": "bytes=2-5"})
        self.assertEqual((status, headers["Content-Range"], body), (206, "bytes 2-5/10", b"2345"))

    def test_completed_receipt_without_local_file_hides_completion(self):
        self.service.ready = True
        self.service.artifact.unlink()
        status, _, body = self.request("GET", "/api/v1/jobs/book-1")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "delivery_pending")

    def test_lookup_and_structured_missing_job(self):
        status, _, body = self.request("GET", "/api/v1/jobs/book-1/lookup?time=01%3A15")
        self.assertEqual((status, json.loads(body)["time"]), (200, 75.0))
        status, _, body = self.request("GET", "/api/v1/jobs/book-1/lookup?time=01%3A75")
        self.assertEqual((status, json.loads(body)["error"]["code"]), (400, "invalid_timestamp"))
        status, _, body = self.request("GET", "/api/jobs/missing")
        self.assertEqual((status, json.loads(body)["error"]["code"]), (404, "not_found"))


if __name__ == "__main__":
    unittest.main()
