"""Authenticated MacBook loopback API for Audiobook Studio 98."""
from email import policy
from email.message import EmailMessage
from email.parser import HeaderParser
import hmac
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
from threading import BoundedSemaphore
import time
from urllib.parse import parse_qs, quote, unquote, urlsplit

from studio98.version import release_descriptor

ENGINE = release_descriptor()["engine"]

API_VERSION = 1
DEFAULT_MAX_UPLOAD = 64 * 1024 * 1024
MULTIPART_ENVELOPE = 64 * 1024
SESSION_COOKIE = "as98_session"
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
SHA256 = re.compile(r"[a-f0-9]{64}\Z")
TYPES = {".epub", ".pdf", ".txt"}
MEDIA_TYPES = {"book": "audio/mp4", "preview": "audio/wav"}

# The same-origin launch exchange leaves the secret out of the request path,
# referrer and served application HTML.
BOOT = b"window.__AUDIOBOOK_STUDIO_API_BASE__ = window.location.origin;\n"
LAUNCH_SCRIPT = b"""(async () => {
  const token = window.location.hash.slice(1);
  window.history.replaceState(null, '', '/launch');
  if (!token) return;
  const response = await fetch('/api/v1/session', {
    method: 'POST', credentials: 'same-origin', headers: { Authorization: 'Bearer ' + token }
  });
  document.getElementById('status').textContent =
    response.ok ? 'Opening Audiobook Studio 98...' : 'The local launch token was rejected.';
  if (response.ok) window.location.replace('/');
})().catch(() => {
  document.getElementById('status').textContent = 'Could not reach the local Studio 98 backend.';
});
"""
LAUNCH_HTML = b"""<!doctype html>
<html lang="en"><meta charset="utf-8"><title>Audiobook Studio 98</title>
<p id="status">Open the local launch URL printed by the Studio 98 server.</p>
<script src="/__studio98_launch.js"></script>
</html>
"""


class APIError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code


ERROR_STATUS = {
    "not_found": 404, "job_not_found": 404, "artifact_unavailable": 409, "conflict": 409,
    "invalid_state": 409, "not_verified": 409, "integrity_failed": 409, "invalid_argument": 400,
    "invalid_request": 400, "bad_request": 400, "invalid_upload": 400, "unsupported_type": 415,
    "too_large": 413, "busy": 409, "unavailable": 503, "connection_lost": 503,
    "transport_unavailable": 503, "host_not_ready": 409, "legacy_backend": 409,
    "hardware_unviable": 422, "ssh_auth_failed": 401,
    "host_unavailable": 503, "ambiguous_job_host": 409,
    "analysis_pending": 409, "analysis_conflict": 409,
}


def service_error(error):
    from studio98.text import redact_diagnostic
    code = getattr(error, "code", None)
    if isinstance(code, str):
        return APIError(ERROR_STATUS.get(code, 422), code, redact_diagnostic(error))
    if isinstance(error, (ConnectionError, TimeoutError)) or error.__class__.__name__ == "TransportError":
        return APIError(503, "transport_unavailable", "The Studio server is unavailable. Check that the server Mac is awake and Remote Login is enabled.")
    if isinstance(error, FileNotFoundError):
        return APIError(404, "not_found", "The requested job or verified file is unavailable.")
    if isinstance(error, ValueError):
        return APIError(400, "invalid_argument", redact_diagnostic(error))
    return APIError(500, "internal_error", "The local API could not process this request.")


def job_snapshot(value):
    job = value.get("job", value)
    if not isinstance(job, dict):
        raise APIError(500, "invalid_receipt", "The service returned invalid job data.")
    return job


def completed_result(job):
    """Expose completion only from the broker's verified delivery receipt."""
    if job.get("status", job.get("state")) != "completed_verified":
        return None
    delivery = job.get("delivery")
    if not isinstance(delivery, dict) or delivery.get("verified") is not True:
        return None
    digest = delivery.get("sha256")
    output = delivery.get("outputPath", delivery.get("path"))
    if (not isinstance(digest, str) or not SHA256.fullmatch(digest) or not isinstance(output, str)
            or not Path(output).is_absolute() or Path(output).suffix.lower() != ".m4b" or not Path(output).is_file()):
        return None
    result = job.get("result")
    result = dict(result) if isinstance(result, dict) else {}
    for key in ("jobId", "title", "author", "language", "narrator", "profileId", "durationSeconds", "chapters", "completedAt", "verification"):
        if key in job and key not in result:
            result[key] = job[key]
    return {**result, "outputPath": output, "sha256": digest, "verified": True, "status": "completed_verified"}


def public_job(value):
    job = job_snapshot(value)
    status = job.get("status", job.get("state"))
    if status != "completed_verified":
        return value
    result = completed_result(job)
    if result is not None:
        clean = {**job, "result": result}
    else:
        clean = {key: val for key, val in job.items() if key not in {"result", "delivery", "outputPath"}}
        clean["status"] = "delivery_pending"
        if "state" in clean:
            clean["state"] = "delivery_pending"
    return {**value, "job": clean} if "job" in value else clean


def _text(value, label, maximum=512):
    if (not isinstance(value, str) or len(value) > maximum or
            any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise APIError(400, "invalid_upload", f"Invalid {label}.")
    return value.strip()


def upload_request(fields, content, *, legacy, start, max_upload, form_metadata_defaults=False):
    name = _text(fields.get("name"), "filename", 255)
    extension = Path(name).suffix.lower()
    if not name or Path(name).name != name or "\\" in name or extension not in TYPES:
        raise APIError(415, "unsupported_type", "Upload an EPUB, PDF or TXT filename.")
    if not isinstance(content, bytes) or not content:
        raise APIError(400, "invalid_upload", "The book upload is empty.")
    if len(content) > max_upload:
        raise APIError(413, "too_large", "The book exceeds the upload limit.")
    if extension == ".pdf" and b"%PDF-" not in content[:1024]:
        raise APIError(415, "unsupported_type", "The file has no PDF header.")
    if extension == ".epub" and not content.startswith(b"PK\x03\x04"):
        raise APIError(415, "unsupported_type", "The EPUB has no ZIP header.")
    if extension == ".txt" and (b"\x00" in content and not content.startswith((b"\xff\xfe", b"\xfe\xff"))):
        raise APIError(415, "unsupported_type", "The TXT upload appears to be binary.")
    language = _text(fields.get("language"), "language", 8).lower()
    if language not in {"en", "it"}:
        raise APIError(400, "invalid_language", "Choose language en or it.")
    if not legacy and (fields.get("engine") not in {None, "", ENGINE} or
                       any(fields.get(key) not in {None, "", f"voxtral-{language}"} for key in ("profileId", "profile"))):
        raise APIError(422, "unsupported_profile", "Use the active Voxtral profile for the selected language.")
    title = _text(fields.get("title", ""), "title")
    author = _text(fields.get("author", ""), "author")
    # These are the current Gemini placeholders, so the ingestion metadata
    # supplies the actual value when the user has left the input untouched.
    if legacy or form_metadata_defaults:
        suggested_title = re.sub(r"[_-]+", " ", Path(name).stem).strip()
        title = "" if title in {"Untitled Book", suggested_title} else title
        author = "" if author == "Unknown Author" else author
    narrator = _text(fields.get("narrator") or fields.get("voice") or "", "narrator", 48) or None
    if narrator is not None:
        from studio98.narrators import resolve_narrator
        try:
            resolve_narrator(language, narrator)
        except ValueError as error:
            raise APIError(422, "unsupported_narrator", str(error)) from error
    host_id = _text(fields.get("hostId") or "", "hostId", 256) or None
    payload = {"op": "upload", "name": name, "language": language, "title": title, "author": author,
               "size": len(content), "start": start}
    if narrator is not None:
        payload["narrator"] = narrator
    if host_id is not None:
        payload["hostId"] = host_id
    return payload


def multipart_book(content_type, body):
    if len(content_type) > 256 or not content_type.isascii() or any(ord(char) < 32 for char in content_type):
        raise APIError(400, "invalid_upload", "Invalid multipart content type.")
    message = EmailMessage(policy=policy.default)
    message["Content-Type"] = content_type
    boundary = message.get_boundary()
    if (message.get_content_type() != "multipart/form-data" or not boundary
            or not re.fullmatch(r"[a-zA-Z0-9'()+_,./:=? -]{1,70}", boundary) or boundary.endswith(" ")):
        raise APIError(400, "invalid_upload", "Malformed multipart upload.")
    marker = b"--" + boundary.encode("ascii")
    separator = b"\r\n" + marker
    if not body.startswith(marker + b"\r\n"):
        raise APIError(400, "invalid_upload", "Multipart upload is missing its opening boundary.")
    fields = {}
    content = None
    cursor = len(marker) + 2
    parser = HeaderParser(policy=policy.default)
    for _ in range(10):
        header_end = body.find(b"\r\n\r\n", cursor, cursor + 4096)
        end = body.find(separator, header_end + 4)
        if header_end < 0 or end < 0:
            raise APIError(400, "invalid_upload", "Multipart upload has invalid part boundaries.")
        try:
            part = parser.parsestr(body[cursor:header_end + 4].decode("utf-8"))
        except UnicodeDecodeError as error:
            raise APIError(400, "invalid_upload", "Multipart headers must be UTF-8.") from error
        key = part.get_param("name", header="content-disposition")
        if (part.defects or part.is_multipart() or part.get_content_disposition() != "form-data"
                or part.get("Content-Transfer-Encoding") is not None):
            raise APIError(400, "invalid_upload", "Unsupported multipart field.")
        payload_start = header_end + 4
        if key == "file" and content is None and part.get_filename() is not None:
            fields["name"] = part.get_filename()
            content = body[payload_start:end]
        elif (key in {"language", "narrator", "voice", "hostId", "title", "author", "engine", "profileId", "profile"}
              and key not in fields
              and part.get_filename() is None and end - payload_start <= 2048):
            try:
                fields[key] = body[payload_start:end].decode("utf-8")
            except UnicodeDecodeError as error:
                raise APIError(400, "invalid_upload", "Upload metadata must be UTF-8.") from error
        else:
            raise APIError(400, "invalid_upload", "Duplicate or unknown multipart field.")
        cursor = end + len(separator)
        if body[cursor:cursor + 2] == b"--":
            if body[cursor + 2:] not in (b"", b"\r\n"):
                raise APIError(400, "invalid_upload", "Multipart upload has unexpected trailing data.")
            return fields, content
        if body[cursor:cursor + 2] != b"\r\n":
            raise APIError(400, "invalid_upload", "Multipart upload has an invalid boundary separator.")
        cursor += 2
    raise APIError(400, "invalid_upload", "Multipart upload contains too many fields.")


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


class StudioHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, service, *, host="127.0.0.1", port=4198, token=None, ui_root=None,
                 max_upload=DEFAULT_MAX_UPLOAD, poll_interval=1.0):
        if host != "127.0.0.1":
            raise ValueError("The Studio 98 API binds only to 127.0.0.1.")
        if type(max_upload) is not int or max_upload <= 0 or poll_interval <= 0:
            raise ValueError("Upload limit and polling interval must be positive.")
        self.token = token or secrets.token_urlsafe(32)
        if not isinstance(self.token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", self.token):
            raise ValueError("Use a URL-safe bearer token of at least 32 characters.")
        self.session = secrets.token_urlsafe(32)
        self.service = service
        self.ui_root = Path(ui_root).resolve(strict=True) if ui_root else None
        self.max_upload = max_upload
        self.poll_interval = poll_interval
        self.uploads = BoundedSemaphore(2)
        self.streams = BoundedSemaphore(8)
        super().__init__((host, port), StudioHandler)
        port = self.server_address[1]
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.launch_url = f"http://127.0.0.1:{port}/launch#{self.token}"


class StudioHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 20

    def log_message(self, *_):
        # URLs, credentials and uploaded book metadata stay out of request logs.
        pass

    def handle_expect_100(self):
        self.respond_error(APIError(417, "expectation_failed", "Send the request body with Content-Length."))
        return False

    def do_GET(self):
        self.handle_api("GET")

    def do_POST(self):
        self.handle_api("POST")

    def do_DELETE(self):
        self.handle_api("DELETE")

    def do_OPTIONS(self):
        self.handle_api("OPTIONS")

    def headers_for(self, status, media, *, length=None, extra=()):
        from studio98.version import build_identifier

        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("X-Studio98-Build", build_identifier())
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        if length is not None:
            self.send_header("Content-Length", str(length))
        if self.close_connection:
            self.send_header("Connection", "close")
        for key, value in extra:
            self.send_header(key, value)
        self.end_headers()

    def respond(self, status, content, media="application/json; charset=utf-8", extra=()):
        payload = json_bytes(content) if media.startswith("application/json") else content
        self.headers_for(status, media, length=len(payload), extra=extra)
        self.wfile.write(payload)

    def respond_error(self, error):
        self.close_connection = True
        self.respond(error.status, {"error": {"code": error.code, "message": str(error)}})

    def validate_request(self, method):
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or hosts[0] not in self.server.hosts:
            raise APIError(403, "invalid_host", "The request must address this loopback origin.")
        origins = self.headers.get_all("Origin") or []
        if (len(origins) > 1 or origins and origins[0] != f"http://{hosts[0]}" or
                self.headers.get("Sec-Fetch-Site") in {"same-site", "cross-site"}):
            raise APIError(403, "invalid_origin", "Cross-origin requests are forbidden.")
        if method == "OPTIONS":
            raise APIError(405, "method_not_allowed", "The API accepts same-origin GET and POST.")
        if self.headers.get_all("Transfer-Encoding"):
            raise APIError(400, "invalid_framing", "Use one Content-Length header.")
        parsed = urlsplit(self.path)
        if (parsed.scheme or parsed.netloc or parsed.fragment or not parsed.path.startswith("/") or
                parsed.path.startswith("//") or len(parsed.query) > 4096):
            raise APIError(400, "invalid_path", "Invalid local request path.")
        path = parsed.path.rstrip("/")
        can_read_body = method == "POST" and (path in {
            "/api/jobs", "/api/uploads", "/api/v1/jobs", "/api/v1/uploads",
            "/api/v1/hosts", "/api/v1/hosts/select",
            "/api/v1/hosts/local/qualify", "/api/v1/hosts/local/provision",
            "/api/v1/hosts/local/samples", "/api/v1/hosts/local/low-memory-profile",
            "/api/v1/hosts/remote/prepare", "/api/v1/hosts/remote/connect",
            "/api/v1/ui-preferences",
        } or re.fullmatch(r"/api/v1/hosts/[^/]+/(?:test|provision|cancel-provision|voice-dsp)", path)
          or re.fullmatch(r"/api/v1/jobs/[A-Za-z0-9][A-Za-z0-9_-]{0,127}/(?:accept-review|narrator|start)", path))
        if not can_read_body and (self.headers.get_all("Content-Length") or []) not in ([], ["0"]):
            raise APIError(400, "invalid_framing", "This route does not accept a request body.")
        return parsed, bool(origins)

    def authenticate(self):
        auth = self.headers.get_all("Authorization") or []
        if len(auth) == 1 and auth[0].startswith("Bearer "):
            candidate = auth[0][7:]
            if candidate.isascii() and hmac.compare_digest(candidate, self.server.token):
                return "bearer"
        if auth:
            raise APIError(401, "unauthorized", "Invalid local API credential.")
        try:
            cookies = SimpleCookie(self.headers.get("Cookie", ""))
            candidate = cookies.get(SESSION_COOKIE)
            if candidate and candidate.value.isascii() and hmac.compare_digest(candidate.value, self.server.session):
                return "cookie"
        except CookieError:
            pass
        raise APIError(401, "unauthorized", "Open the local launch URL or provide a bearer credential.")

    def handle_api(self, method):
        try:
            path, same_origin = self.validate_request(method)
            if method == "GET" and path.path in {"/launch", "/__studio98_launch.js"}:
                if path.path == "/launch":
                    self.respond(200, LAUNCH_HTML, "text/html; charset=utf-8")
                else:
                    self.respond(200, LAUNCH_SCRIPT, "text/javascript; charset=utf-8")
                return
            credential = self.authenticate()
            if method in {"POST", "DELETE"} and credential == "cookie" and not same_origin:
                raise APIError(403, "origin_required", "Cookie-authenticated mutations require a same-origin Origin header.")
            if method == "POST" and path.path == "/api/v1/session":
                if credential != "bearer":
                    raise APIError(401, "unauthorized", "Use the bearer credential to start a browser session.")
                cookie = f"{SESSION_COOKIE}={self.server.session}; Path=/; HttpOnly; SameSite=Strict"
                self.respond(200, {"apiVersion": API_VERSION}, extra=(("Set-Cookie", cookie),))
                return
            if path.path == "/api" or path.path.startswith("/api/"):
                try:
                    query = parse_qs(path.query, keep_blank_values=True, max_num_fields=12, errors="strict")
                except ValueError as error:
                    raise APIError(400, "invalid_query", "Malformed query parameters.") from error
                if any(len(values) != 1 for values in query.values()):
                    raise APIError(400, "invalid_query", "Duplicate query parameters.")
                self.route(method, path.path, {key: values[0] for key, values in query.items()})
            elif method == "GET":
                self.ui(path.path)
            else:
                raise APIError(404, "not_found", "Unknown route.")
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except APIError as error:
            self.respond_error(error)
        except (OSError, RuntimeError, ValueError) as error:
            self.respond_error(service_error(error))

    def rpc(self, request, body=None):
        try:
            result = self.server.service.rpc(request, body)
        except Exception as error:
            raise service_error(error) from error
        if not isinstance(result, dict):
            raise APIError(500, "invalid_receipt", "The service returned invalid data.")
        if isinstance(failure := result.get("error"), dict) and not any(
            name in result for name in ("jobId", "job", "status", "state")
        ):
            code = failure.get("code", "backend_rejected")
            raise APIError(ERROR_STATUS.get(code, 422), code, failure.get("message", "The service rejected this request."))
        return result

    def read_body(self, maximum):
        lengths = self.headers.get_all("Content-Length") or []
        if not lengths:
            raise APIError(411, "length_required", "Content-Length is required.")
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,12}", lengths[0]):
            raise APIError(400, "invalid_framing", "Invalid Content-Length.")
        length = int(lengths[0])
        if length > maximum:
            raise APIError(413, "too_large", "The request body exceeds the allowed size.")
        body = self.rfile.read(length)
        if len(body) != length:
            raise APIError(400, "invalid_framing", "The request body ended early.")
        return body

    def read_json(self, limit=8192):
        if self.headers.get_content_type() != "application/json":
            raise APIError(415, "unsupported_type", "Send application/json.")
        try:
            value = json.loads(self.read_body(limit))
        except (ValueError, UnicodeDecodeError) as error:
            raise APIError(400, "invalid_json", "Malformed JSON request.") from error
        if not isinstance(value, dict):
            raise APIError(400, "invalid_json", "Expected a JSON object.")
        return value

    def create_job(self, legacy, start, query):
        media = self.headers.get_content_type()
        if media == "application/json" and start and not legacy:
            value = self.read_json(256 * 1024)
            ident = value.get("uploadId")
            if set(value) - {"uploadId", "analysisSha256", "chapterSelection", "hostId", "narrator"} or not isinstance(ident, str) or not ID.fullmatch(ident):
                raise APIError(400, "invalid_job", "Provide a valid uploadId.")
            start_request = {"op": "start", "jobId": ident}
            if "hostId" in value and value["hostId"] is not None:
                if not isinstance(value["hostId"], str) or not value["hostId"].strip():
                    raise APIError(400, "bad_request", "Provide a valid hostId.")
                start_request["hostId"] = value["hostId"].strip()
            if "narrator" in value and value["narrator"] is not None:
                if not isinstance(value["narrator"], str) or not value["narrator"].strip():
                    raise APIError(400, "bad_request", "Provide a valid narrator.")
                start_request["narrator"] = value["narrator"].strip()
            if "analysisSha256" in value:
                checksum = value["analysisSha256"]
                if not isinstance(checksum, str) or not SHA256.fullmatch(checksum):
                    raise APIError(400, "bad_request", "Provide a valid analysisSha256.")
                start_request["analysisSha256"] = checksum
            if "chapterSelection" in value:
                start_request["chapterSelection"] = value["chapterSelection"]
            self.respond(202, self.rpc(start_request))
            return
        if not self.server.uploads.acquire(blocking=False):
            raise APIError(503, "upload_busy", "Too many uploads are active.")
        try:
            if media == "multipart/form-data":
                body = self.read_body(self.server.max_upload + MULTIPART_ENVELOPE)
                fields, content = multipart_book(self.headers["Content-Type"], body)
            elif media == "application/octet-stream" and not legacy:
                fields, content = query, self.read_body(self.server.max_upload)
            else:
                raise APIError(415, "unsupported_type", "Send a multipart book or versioned binary upload.")
            request = upload_request(fields, content, legacy=legacy, start=start, max_upload=self.server.max_upload,
                                     form_metadata_defaults=media == "multipart/form-data")
            result = self.rpc(request, content)
        finally:
            self.server.uploads.release()
        self.respond(202 if start else 201, {**result, "engine": ENGINE,
                     "profileId": f"voxtral-{request['language']}"})

    def route(self, method, path, query):
        parts = path.strip("/").split("/")
        if parts[0] != "api":
            raise APIError(404, "not_found", "Unknown API route.")
        legacy = len(parts) < 2 or parts[1] != "v1"
        route = parts[1:] if legacy else parts[2:]
        endpoints = {"health": "health", "remote": "health", "profiles": "profiles", "languages": "profiles",
                     "narrators": "narrators", "hosts": "hosts", "jobs": "list", "storage": "storage"}
        if method == "POST" and route == ["hosts", "select"]:
            payload = self.read_json()
            host_id = payload.get("hostId")
            if not isinstance(host_id, str) or not host_id.strip():
                raise APIError(400, "bad_request", "Specify a processing hostId.")
            self.respond(200, self.rpc({"op": "select-host", "hostId": host_id.strip()}))
            return
        if method == "GET" and route == ["hosts", "local", "inspect"]:
            self.respond(200, self.rpc({"op": "inspect-local"}))
            return
        if method == "GET" and route == ["hosts", "remote", "discover"]:
            self.respond(200, self.rpc({"op": "discover-ssh"}))
            return
        if method == "POST" and route == ["hosts", "remote", "prepare"]:
            payload = self.read_json()
            self.respond(200, self.rpc({"op": "prepare-remote", **payload}))
            return
        if method == "POST" and route == ["hosts", "remote", "connect"]:
            payload = self.read_json()
            self.respond(200, self.rpc({"op": "connect-remote", **payload}))
            return
        if method == "POST" and route == ["hosts"]:
            payload = self.read_json()
            self.respond(200, self.rpc({"op": "upsert-host", **payload}))
            return
        if method == "POST" and route == ["hosts", "local", "qualify"]:
            has_body = (self.headers.get_all("Content-Length") or []) not in ([], ["0"])
            payload = self.read_json() if has_body else {}
            self.respond(200, self.rpc({"op": "qualify-local", **payload}))
            return
        if method == "POST" and route == ["hosts", "local", "samples"]:
            self.respond(202, self.rpc({"op": "generate-samples"}))
            return
        if method == "POST" and route == ["hosts", "local", "low-memory-profile"]:
            has_body = (self.headers.get_all("Content-Length") or []) not in ([], ["0"])
            payload = self.read_json() if has_body else {}
            self.respond(202, self.rpc({"op": "enable-low-memory-4bit", **payload}))
            return
        if method == "POST" and route == ["hosts", "local", "provision"]:
            has_body = (self.headers.get_all("Content-Length") or []) not in ([], ["0"])
            payload = self.read_json() if has_body else {}
            self.respond(202, self.rpc({"op": "provision-host", "hostId": "local", **payload}))
            return
        if method == "POST" and len(route) == 3 and route[0] == "hosts" and route[2] == "provision":
            has_body = (self.headers.get_all("Content-Length") or []) not in ([], ["0"])
            payload = self.read_json() if has_body else {}
            self.respond(202, self.rpc({"op": "provision-host", "hostId": unquote(route[1]), **payload}))
            return
        if method == "POST" and len(route) == 3 and route[0] == "hosts" and route[2] == "cancel-provision":
            self.respond(200, self.rpc({"op": "cancel-provision", "hostId": unquote(route[1])}))
            return
        if method == "POST" and len(route) == 3 and route[0] == "hosts" and route[2] == "voice-dsp":
            payload = self.read_json()
            self.respond(200, self.rpc({
                "op": "install-voice-dsp",
                "hostId": unquote(route[1]),
                "acceptLicenses": payload.get("acceptLicenses") is True,
            }))
            return
        if method == "POST" and len(route) == 3 and route[0] == "hosts" and route[2] == "test":
            self.respond(200, self.rpc({"op": "test-host", "hostId": unquote(route[1])}))
            return
        if method == "DELETE" and len(route) == 2 and route[0] == "hosts":
            self.respond(200, self.rpc({"op": "remove-host", "hostId": unquote(route[1])}))
            return
        if method == "GET" and route == ["ui-preferences"]:
            from studio98.preferences import load_ui_preferences
            svc_home = getattr(self.server.service, "home", None)
            self.respond(200, load_ui_preferences(svc_home))
            return
        if method == "POST" and route == ["ui-preferences"]:
            from studio98.preferences import save_ui_preferences
            payload = self.read_json()
            svc_home = getattr(self.server.service, "home", None)
            try:
                saved = save_ui_preferences(payload, svc_home)
            except ValueError as error:
                raise APIError(400, "invalid_preferences", str(error)) from error
            self.respond(200, saved)
            return
        if method == "GET" and route == ["voice-library"]:
            from studio98.narrators import voice_library_manifest
            self.respond(200, voice_library_manifest())
            return
        if method == "GET" and route == ["voice-library", "audio"]:
            from studio98.narrators import voice_library_audio_path
            lang = (query.get("language") or "it").lower()
            if lang not in {"en", "it"}:
                raise APIError(400, "invalid_language", "Choose language en or it.")
            try:
                path = voice_library_audio_path(lang, query.get("narrator") or None)
            except ValueError as error:
                raise APIError(400, "unsupported_narrator", str(error)) from error
            if not path.is_file():
                raise APIError(404, "not_found", "Voice Library demonstration audio is unavailable.")
            self.stream_static_media(path, "audio/mp4")
            return
        if method == "GET" and route == ["preview"]:
            from studio98.narrators import preview_path
            lang = (query.get("language") or "it").lower()
            if lang not in {"en", "it"}:
                raise APIError(400, "invalid_language", "Choose language en or it.")
            try:
                path = preview_path(lang, query.get("narrator") or None)
            except ValueError as error:
                raise APIError(400, "unsupported_narrator", str(error)) from error
            if not path.is_file():
                raise APIError(404, "not_found", "Narrator preview audio is unavailable.")
            self.stream_static_media(path, "audio/wav")
            return
        if method == "GET" and len(route) == 1 and route[0] in endpoints:
            if route[0] == "languages":
                self.respond(200, {"languages": ["en", "it"], "apiVersion": API_VERSION})
            elif route[0] == "narrators":
                lang = (query.get("language") or "").lower() or None
                if lang and lang not in {"en", "it"}:
                    raise APIError(400, "invalid_language", "Choose language en or it.")
                self.respond(200, {**self.rpc({"op": "narrators", "language": lang}), "apiVersion": API_VERSION})
            else:
                value = self.rpc({"op": endpoints[route[0]]})
                if route[0] == "jobs" and isinstance(value.get("jobs"), list):
                    value = {**value, "jobs": [public_job(job) for job in value["jobs"]]}
                self.respond(200, value)
            return
        if method == "GET" and route == ["library"]:
            jobs = self.rpc({"op": "list"}).get("jobs", [])
            items = [result for job in jobs if (result := completed_result(job_snapshot(job))) is not None]
            self.respond(200, {"items": items})
            return
        if (method == "GET" and len(route) == 3 and route[0] == "library"
                and route[2] == "download" and ID.fullmatch(route[1])):
            self.download(route[1], "book", attachment=True, host_id=query.get("hostId"))
            return
        if method == "POST" and route in (["jobs"], ["uploads"]):
            self.create_job(legacy, route[0] == "jobs", query)
            return
        if len(route) not in {2, 3} or route[0] != "jobs" or not ID.fullmatch(route[1]):
            raise APIError(404, "not_found", "Unknown API route.")
        job = route[1]
        action = route[2] if len(route) == 3 else None
        host_id = query.get("hostId")
        if host_id is not None:
            if not isinstance(host_id, str) or not host_id.strip():
                raise APIError(400, "bad_request", "Provide a valid hostId.")
            host_id = host_id.strip()
        request = {"jobId": job, **({"hostId": host_id} if host_id else {})}
        if method == "GET" and action is None:
            self.respond(200, public_job(self.rpc({"op": "get", **request})))
        elif method == "GET" and action == "events":
            self.stream_events(job, query, host_id=host_id)
        elif method == "GET" and action == "logs":
            after = self.cursor(query.get("after", "0"))
            events = self.rpc({"op": "events", **request, "after": after}).get("events", [])
            self.respond(200, {"logs": [event for event in events if event.get("type") == "log"],
                               "nextAfter": max((event["id"] for event in events), default=after)})
        elif method == "GET" and action in {"analysis", "metadata", "lookup", "section-text"}:
            if action == "lookup":
                value = query.get("time")
                if not value or len(value) > 32 or not re.fullmatch(r"(?:[0-9]+:){0,2}[0-9]+(?:\.[0-9]+)?", value):
                    raise APIError(400, "invalid_timestamp", "Provide seconds or a colon-delimited timestamp.")
                parts = value.split(":")
                fields = [float(part) for part in parts]
                if any(field >= 60 for field in fields[1:]):
                    raise APIError(400, "invalid_timestamp", "Use minutes and seconds below 60 in a timestamp.")
                request["time"] = sum(field * 60**index for index, field in enumerate(reversed(fields)))
            elif "section" in query:
                request["section"] = query["section"]
            elif "field" in query:
                request["field"] = query["field"]
                request["offset"] = self.cursor(query.get("offset", "0"))
            self.respond(200, self.rpc({"op": "analysis" if action == "metadata" else action, **request}))
        elif method == "GET" and action == "cover" and not legacy:
            self.download(job, "cover", host_id=host_id)
        elif method == "GET" and action in {"artifact", "preview"}:
            self.download(job, "book" if action == "artifact" else "preview", host_id=host_id)
        elif method == "POST" and action in {"cancel", "resume", "preview", "cleanup", "reconnect"}:
            op = "get" if action == "reconnect" else action
            self.respond(200, public_job(self.rpc({"op": op, **request})))
        elif method == "POST" and action == "narrator" and not legacy:
            payload = self.read_json()
            narrator = payload.get("narrator")
            if not isinstance(narrator, str) or not narrator.strip():
                raise APIError(400, "bad_request", "Specify a narrator preset.")
            body_host = payload.get("hostId")
            if body_host is not None:
                if not isinstance(body_host, str) or not body_host.strip():
                    raise APIError(400, "bad_request", "Provide a valid hostId.")
                request["hostId"] = body_host.strip()
            self.respond(200, public_job(self.rpc({"op": "set-narrator", **request, "narrator": narrator.strip(),
                                                   "start": bool(payload.get("start", False))})))
        elif method == "GET" and action == "review-audio" and not legacy:
            chunk = query.get("chunk", "")
            if not re.fullmatch(r"[1-9][0-9]{0,8}", chunk):
                raise APIError(400, "bad_request", "Specify a flagged chunk number.")
            ev_sha = query.get("evidenceSha256")
            if ev_sha is not None and not SHA256.fullmatch(ev_sha):
                raise APIError(400, "bad_request", "Invalid review evidence checksum.")
            self.download(job, f"review-{chunk}", host_id=host_id, expected_evidence_sha=ev_sha)
        elif method == "POST" and action == "accept-review" and not legacy:
            acceptance = self.read_json()
            digest = acceptance.get("evidenceSha256")
            allowed_keys = {"accept", "evidenceSha256", "hostId"}
            if (set(acceptance) - allowed_keys or "accept" not in acceptance or "evidenceSha256" not in acceptance
                    or acceptance["accept"] is not True or not isinstance(digest, str) or not SHA256.fullmatch(digest)):
                raise APIError(400, "bad_request", "Explicit review acceptance and the evidence checksum are required.")
            if "hostId" in acceptance and acceptance["hostId"] is not None:
                if not isinstance(acceptance["hostId"], str) or not acceptance["hostId"].strip():
                    raise APIError(400, "bad_request", "Provide a valid hostId.")
                request["hostId"] = acceptance["hostId"].strip()
            result = self.rpc({"op": "accept-review", **request, "accept": True, "evidenceSha256": digest})
            self.respond(202, public_job(result))
        elif method == "POST" and action == "delivery":
            try:
                if host_id is not None:
                    value = self.server.service.delivery(job, host_id=host_id)
                else:
                    value = self.server.service.delivery(job)
            except Exception as error:
                raise service_error(error) from error
            self.respond(200, public_job(value))
        else:
            raise APIError(404, "not_found", "Unknown API route.")

    @staticmethod
    def cursor(value):
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,15}", value):
            raise APIError(400, "invalid_cursor", "Use a nonnegative event cursor.")
        return int(value)

    def sse(self, event, ident=None):
        if ident is not None:
            self.wfile.write(f"id: {ident}\n".encode("ascii"))
        self.wfile.write(b"data: " + json_bytes(event) + b"\n\n")
        self.wfile.flush()

    @staticmethod
    def terminal_event(value):
        job = job_snapshot(value)
        if result := completed_result(job):
            return {"type": "complete", "result": result}
        status = job.get("status", job.get("state"))
        if status == "preview_ready":
            ident = job.get("jobId")
            return {"type": "preview_ready", "status": status, "artifactUrl": (
                f"/api/v1/jobs/{ident}/preview" if isinstance(ident, str) and ID.fullmatch(ident) else None)}
        if status in {"failed", "cancelled", "review_required", "needs_review"}:
            error = job.get("error")
            detail = error.get("message") if isinstance(error, dict) else None
            return {"type": "error", "status": status, "diagnostics": error, **({"verification": job.get("verification")}
                    if status == "needs_review" else {}), "message": detail or {
                "failed": "The conversion failed.", "cancelled": "The conversion was cancelled.",
                "review_required": "The conversion requires review before it can be delivered.",
                "needs_review": "The conversion requires review before it can be delivered.",
            }[status]}
        return None

    def stream_events(self, job, query, host_id=None):
        after = self.cursor(self.headers.get("Last-Event-ID", query.get("after", "0")))
        if not self.server.streams.acquire(blocking=False):
            raise APIError(503, "event_stream_busy", "Too many progress streams are active.")
        host_extra = {"hostId": host_id} if host_id else {}
        try:
            state = self.rpc({"op": "get", "jobId": job, **host_extra})
            self.close_connection = True
            self.headers_for(200, "text/event-stream; charset=utf-8")
            self.wfile.write(b"retry: 2000\n\n")
            self.wfile.flush()
            heartbeat = time.monotonic()
            disconnected = False
            last_delivery_bytes = None
            while True:
                snapshot = job_snapshot(state).get("progress")
                if isinstance(snapshot, dict) and (count := snapshot.get("deliveryBytes")) is not None and count != last_delivery_bytes:
                    self.sse(snapshot)
                    last_delivery_bytes = count
                terminal = self.terminal_event(state)
                try:
                    batch = self.rpc({"op": "events", "jobId": job, "after": after, **host_extra})
                    for event in batch.get("events", []):
                        ident = event.get("id")
                        if type(ident) is not int or ident <= after:
                            continue
                        after = ident
                        if event.get("type") in {"progress", "log"}:
                            self.sse(event, ident)
                    if terminal:
                        self.sse(terminal)
                        return
                    disconnected = False
                except APIError as error:
                    if terminal:
                        self.sse(terminal)
                        return
                    if error.status not in {502, 503, 504}:
                        self.sse({"type": "error", "message": str(error)})
                        return
                    if not disconnected:
                        self.sse({"type": "log", "line": "[WARN] Studio connection interrupted. Waiting to reconnect."})
                        disconnected = True
                if time.monotonic() - heartbeat >= 10:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    heartbeat = time.monotonic()
                time.sleep(self.server.poll_interval)
                try:
                    state = self.rpc({"op": "get", "jobId": job, **host_extra})
                except APIError as error:
                    if error.status not in {502, 503, 504}:
                        self.sse({"type": "error", "message": str(error)})
                        return
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        finally:
            self.server.streams.release()

    def stream_static_media(self, path: Path, content_type: str):
        with path.open("rb") as file:
            size = os.fstat(file.fileno()).st_size
            if size <= 0:
                raise APIError(409, "artifact_unavailable", "The media asset is empty.")
            start, end = 0, size - 1
            status = 200
            extra = [("Accept-Ranges", "bytes")]
            if range_value := self.headers.get("Range"):
                match = re.fullmatch(r"bytes=([0-9]{0,14})-([0-9]{0,14})", range_value)
                if match is None or not any(match.groups()):
                    raise APIError(416, "invalid_range", "Provide one byte range.")
                if match[1]:
                    start = int(match[1])
                    end = min(end, int(match[2])) if match[2] else end
                else:
                    start = max(0, size - int(match[2]))
                if start > end or start >= size:
                    raise APIError(416, "invalid_range", "Requested byte range is outside the media asset.")
                status = 206
                extra.append(("Content-Range", f"bytes {start}-{end}/{size}"))
            remaining = end - start + 1
            self.headers_for(status, content_type, length=remaining, extra=extra)
            file.seek(start)
            while remaining:
                block = file.read(min(remaining, 1 << 20))
                if not block:
                    self.close_connection = True
                    return
                self.wfile.write(block)
                remaining -= len(block)

    def download(self, job, artifact, attachment=False, host_id=None, expected_evidence_sha=None):
        try:
            kwargs = {}
            if host_id is not None:
                kwargs["host_id"] = host_id
            if expected_evidence_sha is not None:
                kwargs["expected_evidence_sha"] = expected_evidence_sha
            path = Path(self.server.service.open_artifact(job, artifact, **kwargs))
        except Exception as error:
            raise service_error(error) from error
        with path.open("rb") as file:
            size = os.fstat(file.fileno()).st_size
            start, end = 0, size - 1
            status = 200
            extra = [("Accept-Ranges", "bytes")]
            if artifact.startswith("review-"):
                extra.append(("Cache-Control", "no-store"))
            if attachment:
                extra.append(("Content-Disposition", "attachment; filename*=UTF-8''" + quote(path.name)))
            if range_value := self.headers.get("Range"):
                match = re.fullmatch(r"bytes=([0-9]{0,14})-([0-9]{0,14})", range_value)
                if match is None or not any(match.groups()):
                    raise APIError(416, "invalid_range", "Provide one byte range.")
                if match[1]:
                    start = int(match[1])
                    end = min(end, int(match[2])) if match[2] else end
                else:
                    start = max(0, size - int(match[2]))
                if start > end:
                    raise APIError(416, "invalid_range", "Requested byte range is outside the artifact.")
                status = 206
                extra.append(("Content-Range", f"bytes {start}-{end}/{size}"))
            if size <= 0:
                raise APIError(409, "artifact_unavailable", "The verified artifact is empty.")
            content_type = mimetypes.guess_type(path.name)[0] or MEDIA_TYPES.get(artifact, MEDIA_TYPES["preview"] if artifact.startswith("review-") else "application/octet-stream")
            remaining = end - start + 1
            self.headers_for(status, content_type, length=remaining, extra=extra)
            file.seek(start)
            while remaining:
                block = file.read(min(remaining, 1 << 20))
                if not block:
                    self.close_connection = True
                    return
                self.wfile.write(block)
                remaining -= len(block)

    def ui(self, request_path):
        root = self.server.ui_root
        if root is None:
            raise APIError(404, "ui_unavailable", "No frontend directory is configured.")
        if request_path == "/__studio98_boot.js":
            from studio98.version import RELEASE_VERSION, build_identifier

            meta = json.dumps({"version": RELEASE_VERSION, "buildId": build_identifier()})
            boot_js = f"window.__STUDIO98_CONTROLLER_BUILD__={meta};\n".encode("utf-8") + BOOT
            self.respond(200, boot_js, "text/javascript; charset=utf-8")
            return
        try:
            path = unquote(request_path, errors="strict")
        except UnicodeDecodeError as error:
            raise APIError(404, "not_found", "Invalid frontend asset path.") from error
        index = path in {"/", "/index.html"}
        relative = "index.html" if index else path.lstrip("/")
        if (not index and not relative.startswith("src/")) or "\\" in relative or any(
            part.startswith(".") or not part for part in relative.split("/")
        ):
            raise APIError(404, "not_found", "Unknown frontend asset.")
        file = (root / relative).resolve()
        if not file.is_relative_to(root) or not file.is_file():
            raise APIError(404, "not_found", "Unknown frontend asset.")
        if index:
            from studio98.version import build_identifier

            bid = quote(build_identifier(), safe=".-_")
            text = file.read_text(encoding="utf-8")
            if "</head>" not in text:
                raise APIError(500, "ui_incompatible", "The frontend entry point is missing its head element.")
            text = text.replace('href="./src/styles/win98-vaporwave.css"', f'href="./src/styles/win98-vaporwave.css?v={bid}"')
            text = text.replace('src="./src/main.js"', f'src="./src/main.js?v={bid}"')
            body = text.replace("</head>", f'<script src="/__studio98_boot.js?v={bid}"></script>\n</head>', 1).encode("utf-8")
            self.respond(200, body, "text/html; charset=utf-8")
        else:
            ext = file.suffix.lower()
            if ext in {".m4a", ".mp4"}:
                self.stream_static_media(file, "audio/mp4")
            elif ext == ".wav":
                self.stream_static_media(file, "audio/wav")
            else:
                media = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
                self.respond(200, file.read_bytes(), media)


def create_server(service, **options):
    """Bind the loopback API. Call serve_forever on the returned server."""
    return StudioHTTPServer(service, **options)
