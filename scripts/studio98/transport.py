"""Bounded Studio 98 RPC over verified SSH and checked Desktop delivery."""

from contextlib import contextmanager, closing
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import stat
import subprocess
from threading import Event, Thread
from time import monotonic
from types import SimpleNamespace

HEADER_LIMIT = 1024 * 1024
UPLOAD_LIMIT = 256 * 1024**2
ARTIFACT_LIMIT = 8 * 1024**3
CHUNK = 1024 * 1024


class TransportError(RuntimeError):
    """SSH or local transport failed to complete the RPC protocol."""


class RemoteError(TransportError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def ssh_argv(host, repo, entrypoint, state=None, *, ssh_config=None):
    if not isinstance(host, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,254}", host):
        raise ValueError("Use a valid SSH host alias")
    paths = [os.fspath(value) for value in (repo, entrypoint) + ((state,) if state else ())]
    if any(not isinstance(value, str) or not value or any(ord(char) < 32 for char in value) for value in paths):
        raise ValueError("Remote repository, Python and state paths must be nonempty text")
    repo, entrypoint, *state_parts = paths
    flags = ["--state", state_parts[0]] if state_parts else []
    remote = "cd -- " + shlex.quote(repo) + " && exec " + shlex.join([entrypoint, "rpc", *flags])
    options = ["-F", os.fspath(ssh_config)] if ssh_config else []
    return ["/usr/bin/ssh", *options, "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "ClearAllForwardings=yes", "-o", "ConnectTimeout=10",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=2", "--", host, remote]


def _encode(request):
    if not isinstance(request, dict) or not isinstance(request.get("op"), str):
        raise ValueError("RPC request must contain an operation")
    raw = json.dumps(request, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8") + b"\n"
    if len(raw) > HEADER_LIMIT:
        raise ValueError("RPC request exceeds the header limit")
    return raw


def _response(value):
    if not isinstance(value, dict):
        raise TransportError("RPC response must be a JSON object")
    if "error" in value:
        error = value["error"]
        if not isinstance(error, dict) or not all(isinstance(error.get(k), str) for k in ("code", "message")):
            raise TransportError("RPC error response is malformed")
        raise RemoteError(error["code"], error["message"])
    return value


def _read_response(stream):
    raw = stream.readline(HEADER_LIMIT + 1)
    if not raw or len(raw) > HEADER_LIMIT or not raw.endswith(b"\n"):
        raise TransportError("RPC response header is missing, incomplete or oversized")
    try:
        return _response(json.loads(raw.decode("utf-8")))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise TransportError("RPC response header is not valid UTF-8 JSON") from exc


def _upload(request, body):
    if request["op"] != "upload":
        if body is not None:
            raise ValueError("Only upload accepts a binary request body")
        return None, 0
    size = request.get("size")
    if type(size) is not int or not 1 <= size <= UPLOAD_LIMIT:
        raise ValueError("Upload byte count is missing or exceeds the upload limit")
    if isinstance(body, (bytes, bytearray, memoryview)):
        if len(body) != size:
            raise ValueError("Upload byte count does not match the binary body")
        return io.BytesIO(body), size
    if not hasattr(body, "read"):
        raise ValueError("Upload requires a readable binary body")
    return body, size


class _Upload:
    def __init__(self, stream, size):
        self.stream = stream
        self.remaining = size

    def read(self, amount=CHUNK):
        if self.remaining == 0:
            return b""
        count = min(self.remaining, amount if amount >= 0 else CHUNK, CHUNK)
        if count == 0:
            return b""
        chunk = self.stream.read(count)
        if not isinstance(chunk, bytes) or not chunk or len(chunk) > count:
            raise TransportError("Upload body ended early or produced invalid bytes")
        self.remaining -= len(chunk)
        return chunk


def _filename(value):
    if (not isinstance(value, str) or not value or value.startswith(".") or "/" in value or "\\" in value
            or any(ord(char) < 32 or ord(char) == 127 or 0xD800 <= ord(char) <= 0xDFFF for char in value)
            or value.strip() != value or len(value.encode("utf-8")) > 255):
        raise TransportError("Artifact filename must be a safe single path component")
    return value


def _download_header(header):
    header = _response(header)
    size = header.get("size")
    checksum = header.get("sha256")
    if type(size) is not int or not 1 <= size <= ARTIFACT_LIMIT:
        raise TransportError("Artifact size is missing or exceeds the download limit")
    if not isinstance(checksum, str) or not re.fullmatch(r"[a-f0-9]{64}", checksum):
        raise TransportError("Artifact checksum is missing or malformed")
    return size, checksum, _filename(header.get("filename"))


class _Download:
    def __init__(self, stream, size, on_progress=None):
        self.stream = stream
        self.remaining = size
        self.on_progress = on_progress
        self.cancelled = False

    def read(self, amount=CHUNK):
        if self.cancelled:
            raise TransportError("Download was cancelled")
        count = min(self.remaining, amount if amount >= 0 else CHUNK, CHUNK)
        if count == 0:
            return b""
        chunk = self.stream.read(count)
        if not isinstance(chunk, bytes) or not chunk or len(chunk) > count:
            raise TransportError("Artifact stream ended early or produced invalid bytes")
        self.remaining -= len(chunk)
        if self.on_progress:
            self.on_progress()
        return chunk

    def cancel(self):
        """Close a read-only download early, such as a verified repeated delivery."""
        self.cancelled = True

    def finish(self):
        if self.remaining:
            raise TransportError("Download was closed before all declared bytes were read")
        if self.stream.read(1):
            raise TransportError("Artifact stream exceeds its declared byte count")


class SSHTransport:
    def __init__(self, host, repo, entrypoint="./installer/studio", state=None,
                 *, rpc_timeout=120, transfer_timeout=1800, ssh_config=None):
        self.argv = ssh_argv(host, repo, entrypoint, state, ssh_config=ssh_config)
        self.host = host
        self.repo = str(repo)
        self.entrypoint = str(entrypoint)
        self.state = str(state) if state is not None else None
        self.ssh_config = str(ssh_config) if ssh_config is not None else None
        self.rpc_timeout = rpc_timeout
        self.transfer_timeout = transfer_timeout

    @contextmanager
    def _session(self, timeout):
        try:
            process = subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE)
        except OSError as exc:
            raise TransportError("Unable to start OpenSSH") from exc
        stderr_chunks = []

        err_pipe = getattr(process, "stderr", None)

        def drain_stderr():
            try:
                if err_pipe is not None:
                    data = err_pipe.read(16384)
                    if data:
                        stderr_chunks.append(data.decode("utf-8", errors="replace").strip())
            except OSError:
                pass

        stderr_reader = Thread(target=drain_stderr, daemon=True)
        stderr_reader.start()
        expired = Event()

        def expire():
            if process.poll() is None:
                expired.set()
                try:
                    process.kill()
                except ProcessLookupError:
                    pass

        finished = Event()
        last_progress = monotonic()

        def touch():
            nonlocal last_progress
            last_progress = monotonic()

        def monitor():
            while not finished.is_set():
                remaining = timeout - (monotonic() - last_progress)
                if remaining <= 0:
                    expire()
                    return
                finished.wait(remaining)

        watchdog = Thread(target=monitor, daemon=True)
        watchdog.start()
        connection = SimpleNamespace(stdin=process.stdin, stdout=process.stdout, cancelled=False, touch=touch)
        try:
            yield connection
            if not connection.cancelled:
                result = process.wait()
                stderr_reader.join(timeout=1.0)
                detail = f": {stderr_chunks[-1][:240]}" if stderr_chunks and stderr_chunks[-1] else ""
                if expired.is_set():
                    raise TransportError(f"SSH request to {self.host} stalled without transport progress{detail}")
                if result:
                    raise TransportError(f"SSH request to {self.host} exited with status {result}{detail}")
        except (ConnectionError, TransportError) as exc:
            stderr_reader.join(timeout=0.5)
            detail = f" ({stderr_chunks[-1][:240]})" if stderr_chunks and stderr_chunks[-1] else ""
            if expired.is_set():
                raise TransportError(f"SSH request to {self.host} stalled without transport progress{detail}") from exc
            if isinstance(exc, ConnectionError):
                raise TransportError(f"SSH connection to {self.host} failed{detail}") from exc
            if detail and detail not in str(exc):
                raise TransportError(f"{exc}{detail}") from exc
            raise
        finally:
            finished.set()
            watchdog.join()
            if process.poll() is None:
                process.kill()
            process.wait()
            stderr_reader.join(timeout=0.5)
            for pipe in (process.stdin, process.stdout, err_pipe):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass

    @staticmethod
    def _send(stream, header, upload, touch):
        stream.write(header)
        touch()
        if upload:
            while chunk := upload.read(CHUNK):
                stream.write(chunk)
                touch()
        stream.close()

    def rpc(self, request, body=None):
        header = _encode(request)
        source, size = _upload(request, body)
        timeout = self.transfer_timeout if size else self.rpc_timeout
        with self._session(timeout) as connection:
            self._send(connection.stdin, header, _Upload(source, size) if source is not None else None, connection.touch)
            value = _read_response(connection.stdout)
            if connection.stdout.read(1):
                raise TransportError("Unexpected data after JSON response")
        return value

    @contextmanager
    def download(self, request):
        header = _encode(request)
        if request["op"] != "download":
            raise ValueError("Expected the download operation")
        with self._session(self.transfer_timeout) as connection:
            self._send(connection.stdin, header, None, connection.touch)
            value = _read_response(connection.stdout)
            connection.touch()
            stream = _Download(connection.stdout, _download_header(value)[0], connection.touch)
            yield value, stream
            if stream.cancelled:
                connection.cancelled = True
            else:
                stream.finish()


class LocalTransport:
    """Inject a dispatch(request, body) function with the same response contract."""

    def __init__(self, dispatch):
        self.dispatch = dispatch

    def rpc(self, request, body=None):
        _encode(request)
        source, size = _upload(request, body)
        stream = _Upload(source, size) if source is not None else None
        response = _response(self.dispatch(request, stream))
        if stream is not None and stream.remaining:
            raise TransportError("Local endpoint returned before consuming its declared upload")
        return response

    @contextmanager
    def download(self, request):
        _encode(request)
        if request["op"] != "download":
            raise ValueError("Expected the download operation")
        response = self.dispatch(request, None)
        if isinstance(response, dict):
            _response(response)
            raise TransportError("Local download response omitted its binary stream")
        if not isinstance(response, (list, tuple)) or len(response) != 2:
            raise TransportError("Malformed local download response")
        header, raw = response
        if isinstance(raw, (bytes, bytearray, memoryview)):
            raw = io.BytesIO(raw)
        if not hasattr(raw, "read") or not hasattr(raw, "close"):
            raise TransportError("Local download requires a readable binary stream")
        with closing(raw):
            stream = _Download(raw, _download_header(header)[0])
            yield header, stream
            if not stream.cancelled:
                stream.finish()


class LocalSubprocessTransport:
    """Execute Studio 98 RPC in an isolated local worker process when local runtime is ready,
    falling back to read-only local job store queries when local inference runtime is unprovisioned."""

    def __init__(self, root, state, *, home=None, fallback=None, rpc_timeout=180, transfer_timeout=1800):
        self.root = Path(root)
        self.state = Path(state)
        self.home = Path(home) if home is not None else None
        self.fallback = fallback
        self.rpc_timeout = rpc_timeout
        self.transfer_timeout = transfer_timeout

    def _effective_home(self) -> Path:
        if self.home is not None:
            return self.home
        env = os.environ.get("STUDIO98_HOME", "").strip()
        if env:
            return Path(env)
        return Path.home() / "Library/Application Support/Studio98 Public"

    def is_runtime_ready(self) -> bool:
        h = self._effective_home()
        return (
            (h / "runtime/local.ready").is_file()
            and os.access(h / "runtime/tts/bin/python", os.X_OK)
            and os.access(h / "runtime/native/bin/ffmpeg", os.X_OK)
        )

    def _argv_and_env(self):
        entrypoint = self.root / "installer/studio"
        env = dict(os.environ)
        env["STUDIO98_HOME"] = str(self._effective_home())
        return [str(entrypoint), "rpc", "--state", str(self.state)], env

    @contextmanager
    def _session(self, timeout):
        argv, env = self._argv_and_env()
        try:
            process = subprocess.Popen(
                argv,
                cwd=str(self.root),
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except OSError as exc:
            raise TransportError("Unable to start local Studio worker") from exc
        stderr_chunks = []

        err_pipe = getattr(process, "stderr", None)

        def drain_stderr():
            try:
                if err_pipe is not None:
                    data = err_pipe.read(16384)
                    if data:
                        stderr_chunks.append(data.decode("utf-8", errors="replace").strip())
            except OSError:
                pass

        stderr_reader = Thread(target=drain_stderr, daemon=True)
        stderr_reader.start()
        expired = Event()
        finished = Event()
        last_progress = monotonic()

        def touch():
            nonlocal last_progress
            last_progress = monotonic()

        def monitor():
            while not finished.is_set():
                remaining = timeout - (monotonic() - last_progress)
                if remaining <= 0:
                    if process.poll() is None:
                        expired.set()
                        try:
                            process.kill()
                        except ProcessLookupError:
                            pass
                    return
                finished.wait(remaining)

        watchdog = Thread(target=monitor, daemon=True)
        watchdog.start()
        connection = SimpleNamespace(stdin=process.stdin, stdout=process.stdout, cancelled=False, touch=touch)
        try:
            yield connection
            if not connection.cancelled:
                result = process.wait()
                stderr_reader.join(timeout=1.0)
                detail = f": {stderr_chunks[-1][:240]}" if stderr_chunks and stderr_chunks[-1] else ""
                if expired.is_set():
                    raise TransportError(f"Local Studio worker stalled{detail}")
                if result:
                    raise TransportError(f"Local Studio worker exited with status {result}{detail}")
        finally:
            finished.set()
            watchdog.join()
            if process.poll() is None:
                process.kill()
            process.wait()
            stderr_reader.join(timeout=0.5)
            for pipe in (process.stdin, process.stdout, err_pipe):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass

    def rpc(self, request, body=None):
        op = request.get("op") if isinstance(request, dict) else None
        if not self.is_runtime_ready():
            if self.fallback is not None and op in {"list", "storage", "get", "events", "profiles", "narrators"}:
                return self.fallback.rpc(request, body)
            raise TransportError("Local inference runtime is not installed yet. Prepare This Mac to run local narration.")
        header = _encode(request)
        source, size = _upload(request, body)
        timeout = self.transfer_timeout if size else self.rpc_timeout
        with self._session(timeout) as connection:
            SSHTransport._send(connection.stdin, header, _Upload(source, size) if source is not None else None, connection.touch)
            value = _read_response(connection.stdout)
            if connection.stdout.read(1):
                raise TransportError("Unexpected data after local JSON response")
        return value

    @contextmanager
    def download(self, request):
        if not self.is_runtime_ready():
            if self.fallback is not None:
                with self.fallback.download(request) as pair:
                    yield pair
                return
            raise TransportError("Local inference runtime is not installed.")
        header = _encode(request)
        if request["op"] != "download":
            raise ValueError("Expected the download operation")
        with self._session(self.transfer_timeout) as connection:
            SSHTransport._send(connection.stdin, header, None, connection.touch)
            value = _read_response(connection.stdout)
            connection.touch()
            stream = _Download(connection.stdout, _download_header(value)[0], connection.touch)
            yield value, stream
            if stream.cancelled:
                connection.cancelled = True
            else:
                stream.finish()


def _existing(directory, filename, size, checksum):
    try:
        handle = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise FileExistsError(f"Desktop collision at {filename}") from exc
    first = os.fstat(handle)
    if not stat.S_ISREG(first.st_mode) or first.st_size != size:
        os.close(handle)
        raise FileExistsError(f"Desktop collision at {filename}")
    with os.fdopen(handle, "rb") as stream:
        digest = sha256()
        remaining = size
        while remaining:
            chunk = stream.read(min(CHUNK, remaining))
            if not chunk:
                raise FileExistsError(f"Desktop collision at {filename}")
            digest.update(chunk)
            remaining -= len(chunk)
        if stream.read(1):
            raise FileExistsError(f"Desktop collision at {filename}")
        end = os.fstat(stream.fileno())
    try:
        current = os.stat(filename, dir_fd=directory, follow_symlinks=False)
    except OSError as exc:
        raise FileExistsError(f"Desktop destination changed during verification: {filename}") from exc
    if (digest.hexdigest() != checksum or first.st_size != end.st_size or first.st_ctime_ns != end.st_ctime_ns
            or (end.st_dev, end.st_ino, end.st_ctime_ns) != (current.st_dev, current.st_ino, current.st_ctime_ns)):
        raise FileExistsError(f"Desktop collision at {filename}")
    return True


def deliver(transport, request, desktop=None, filename=None, progress=None):
    """Validate and atomically deliver an M4B to a trusted local Desktop directory."""
    desktop = Path.home() / "Desktop" if desktop is None else Path(desktop)
    directory = os.open(desktop, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    partial = None
    try:
        with transport.download(request) as (header, stream):
            size, checksum, suggested = _download_header(header)
            if progress:
                progress(0, size)
            name = suggested if filename is None else _filename(filename)
            if not name.casefold().endswith(".m4b"):
                raise TransportError("Desktop delivery requires an M4B filename")
            if _existing(directory, name, size, checksum):
                cancel = getattr(stream, "cancel", None)
                if cancel is not None:
                    cancel()
                return desktop / name
            scratch = f".studio98-{secrets.token_hex(16)}.part"
            handle = os.open(scratch, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=directory)
            partial = scratch
            digest = sha256()
            remaining = size
            with os.fdopen(handle, "wb") as file:
                while remaining:
                    count = min(CHUNK, remaining)
                    chunk = stream.read(count)
                    if not isinstance(chunk, bytes) or not chunk or len(chunk) > count:
                        raise TransportError("Artifact stream ended early or produced invalid bytes")
                    digest.update(chunk)
                    file.write(chunk)
                    remaining -= len(chunk)
                    if progress:
                        progress(size - remaining, size)
                if stream.read(1):
                    raise TransportError("Artifact stream exceeds its declared byte count")
                if digest.hexdigest() != checksum:
                    raise TransportError("Artifact SHA-256 verification failed")
                file.flush()
                os.fsync(file.fileno())
        # Publish only after the remote process also completed successfully.
        try:
            os.link(partial, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
        except FileExistsError:
            if not _existing(directory, name, size, checksum):
                raise
        return desktop / name
    finally:
        try:
            if partial is not None:
                os.unlink(partial, dir_fd=directory)
        finally:
            os.close(directory)
