"""Studio 98 transport framing and filesystem checks without any live SSH."""

from hashlib import sha256
import io
import json
from pathlib import Path
import shlex
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from studio98.transport import LocalTransport, RemoteError, SSHTransport, TransportError, deliver, ssh_argv


PAYLOAD = b"\0\xffaudio\n"
REQUEST = {"op": "download", "jobId": "fixture", "artifact": "preview"}


def metadata(data=PAYLOAD, filename="Libro d’autore.m4b"):
    return {"size": len(data), "sha256": sha256(data).hexdigest(), "filename": filename}


def wire(header, body=b""):
    return json.dumps(header, ensure_ascii=False).encode() + b"\n" + body


class CapturedInput(io.BytesIO):
    def close(self):
        if not self.closed:
            self.data = self.getvalue()
        super().close()


class Process:
    def __init__(self, response, exit_code=0):
        self.stdin = CapturedInput()
        self.stdout = io.BytesIO(response)
        self.returncode = None
        self.exit_code = exit_code

    def poll(self):
        return self.returncode

    def wait(self):
        if self.returncode is None:
            self.returncode = self.exit_code
        return self.returncode

    def kill(self):
        self.returncode = -9


class SSHGrammarTests(unittest.TestCase):
    def test_strict_host_verification_and_quoted_remote_paths(self):
        repo = "/tmp/repo'; echo unexpected #"
        python = "/tmp/space and $substitution/bin/python"
        state = "/tmp/state `literal`"
        argv = ssh_argv("studio-server", repo, python, state)
        self.assertIn("StrictHostKeyChecking=yes", argv)
        self.assertIn("BatchMode=yes", argv)
        self.assertIn("-T", argv)
        self.assertEqual(argv[-2], "studio-server")
        self.assertEqual(shlex.split(argv[-1]), [
            "cd", "--", repo, "&&", "exec", python, "rpc", "--state", state,
        ])
        for host in ("-oProxyCommand=anything", "host;echo", "host\nother"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                ssh_argv(host, repo, python, state)

    def test_binary_upload_follows_header_and_source_only_travels_on_stdin(self):
        process = Process(wire({"ok": True}))
        source = b"abc\n\x00\xff"
        request = {"op": "upload", "name": "untrusted'; echo wrong.epub", "size": len(source)}
        with patch("studio98.transport.subprocess.Popen", return_value=process) as launch:
            result = SSHTransport("studio-server", "/tmp/studio").rpc(request, io.BytesIO(source))
        self.assertEqual(result, {"ok": True})
        header, data = process.stdin.data.split(b"\n", 1)
        self.assertEqual(json.loads(header), request)
        self.assertEqual(data, source)
        self.assertNotIn(request["name"], launch.call_args.args[0][-1])

    def test_transport_returns_structured_remote_error(self):
        process = Process(wire({"error": {"code": "NOT_FOUND", "message": "Missing job"}}), exit_code=1)
        with patch("studio98.transport.subprocess.Popen", return_value=process):
            with self.assertRaises(RemoteError) as failure:
                SSHTransport("studio-server", "/tmp/studio").rpc({"op": "get", "jobId": "missing"})
        self.assertEqual(failure.exception.code, "NOT_FOUND")
        self.assertEqual(failure.exception.message, "Missing job")

    def test_unterminated_oversized_and_trailing_json_responses_fail(self):
        for response in (b'{"ok":true}', wire({"value": "a" * 50}), wire({"ok": True}, b"extra")):
            with self.subTest(response=response):
                with patch("studio98.transport.HEADER_LIMIT", 40):
                    with patch("studio98.transport.subprocess.Popen", return_value=Process(response)):
                        with self.assertRaises(TransportError):
                            SSHTransport("studio-server", "/tmp/studio").rpc({"op": "health"})

    def test_local_upload_checks_bounds_and_detects_early_eof(self):
        def dispatch(request, stream):
            while stream.read(1024):
                pass
            return {"ok": True}

        transport = LocalTransport(dispatch)
        with self.assertRaises(ValueError):
            transport.rpc({"op": "upload", "size": True}, b"x")
        with self.assertRaises(TransportError):
            transport.rpc({"op": "upload", "size": 6}, io.BytesIO(b"x"))


class DesktopDeliveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.desktop = Path(temporary.name)

    def transport(self, header=None, payload=PAYLOAD):
        return LocalTransport(lambda request, body: (metadata() if header is None else header, payload))

    def test_atomic_output_verified_and_repeated_delivery_reuses_inode(self):
        destination = deliver(self.transport(), REQUEST, self.desktop)
        self.assertEqual(destination.read_bytes(), PAYLOAD)
        identity = destination.stat().st_ino

        class Unreadable(io.BytesIO):
            def read(self, *args):
                raise AssertionError("Idempotent delivery retransferred its content")

        same = deliver(self.transport(payload=Unreadable(PAYLOAD)), REQUEST, self.desktop)
        self.assertEqual(same.stat().st_ino, identity)
        self.assertEqual(list(self.desktop.iterdir()), [destination])

    def test_bad_checksum_wrong_size_and_traversal_leave_no_partial_or_final(self):
        wrong_checksum = {**metadata(), "sha256": "0" * 64}
        for header, body in ((wrong_checksum, PAYLOAD), (metadata(), PAYLOAD[:-1]),
                             (metadata(), PAYLOAD + b"x"), (metadata(filename="../wrong.m4b"), PAYLOAD)):
            with self.subTest(header=header, body=body), self.assertRaises(TransportError):
                deliver(self.transport(header, body), REQUEST, self.desktop)
            self.assertEqual(list(self.desktop.iterdir()), [])

    def test_existing_different_file_symlink_and_directory_are_collisions(self):
        for name, create in (
            ("other.m4b", lambda p: p.write_bytes(b"untouched")),
            ("link.m4b", lambda p: p.symlink_to(self.desktop / "other.m4b")),
            ("folder.m4b", lambda p: p.mkdir()),
        ):
            target = self.desktop / name
            create(target)
            with self.subTest(name=name), self.assertRaises(FileExistsError):
                deliver(self.transport(metadata(filename=name)), REQUEST, self.desktop)
        self.assertEqual((self.desktop / "other.m4b").read_bytes(), b"untouched")

    def test_concurrent_collision_is_never_overwritten(self):
        import os

        link = os.link
        name = "racing.m4b"

        def insert_other(partial, target, **kwargs):
            (self.desktop / target).write_bytes(b"other publisher")
            return link(partial, target, **kwargs)

        with patch("studio98.transport.os.link", side_effect=insert_other):
            with self.assertRaises(FileExistsError):
                deliver(self.transport(metadata(filename=name)), REQUEST, self.desktop)
        self.assertEqual((self.desktop / name).read_bytes(), b"other publisher")
        self.assertEqual([path.name for path in self.desktop.iterdir()], [name])

    def test_failed_ssh_after_valid_body_cannot_publish(self):
        process = Process(wire(metadata(), PAYLOAD), exit_code=1)
        with patch("studio98.transport.subprocess.Popen", return_value=process):
            with self.assertRaises(TransportError):
                deliver(SSHTransport("studio-server", "/tmp/studio"), REQUEST, self.desktop)
        self.assertEqual(list(self.desktop.iterdir()), [])

    def test_completed_ssh_delivers_explicit_filename(self):
        process = Process(wire(metadata(), PAYLOAD))
        with patch("studio98.transport.subprocess.Popen", return_value=process):
            destination = deliver(SSHTransport("studio-server", "/tmp/studio"), REQUEST, self.desktop, filename="Safe Name.m4b")
        self.assertEqual(destination, self.desktop / "Safe Name.m4b")
        self.assertEqual(destination.read_bytes(), PAYLOAD)
        self.assertEqual(json.loads(process.stdin.data), REQUEST)


if __name__ == "__main__":
    unittest.main()
