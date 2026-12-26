"""Model downloads keep partial bytes and publish only verified files."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from installer import provision


class DownloadTest(unittest.TestCase):
    def test_partial_restores_pinned_snapshot(self):
        class Partial(BytesIO):
            status = 206
            headers = {"Content-Range": "bytes 5-11/12"}

        content = b"sample model"
        item = {"path": "weight.bin", "bytes": len(content), "sha256": sha256(content).hexdigest()}
        with TemporaryDirectory() as work:
            target = Path(work) / item["path"]
            partial = target.with_suffix(".bin.part")
            partial.write_bytes(content[:5])
            with patch.object(provision, "urlopen", return_value=Partial(content[5:])) as request:
                provision.fetch("https://example.test/weight.bin", target, item, lambda _: None)
            self.assertEqual(request.call_args.args[0].get_header("Range"), "bytes=5-")
            self.assertEqual(target.read_bytes(), content)
            self.assertFalse(partial.exists())

    def test_interrupted_response_retries_using_the_written_offset(self):
        class Broken(BytesIO):
            status = 200
            headers = {}

            def read(self, size):
                if self.tell() == 5:
                    raise ConnectionResetError("test connection interrupted")
                return super().read(size)

        class Remaining(BytesIO):
            status = 206
            headers = {"Content-Range": "bytes 5-11/12"}

        content = b"sample model"
        item = {"path": "weight.bin", "bytes": len(content), "sha256": sha256(content).hexdigest()}
        with TemporaryDirectory() as work:
            target = Path(work) / item["path"]
            with patch.object(provision, "urlopen", side_effect=[Broken(content), Remaining(content[5:])]) as request, \
                    patch.object(provision, "BLOCK", 5), patch.object(provision.time, "sleep"):
                provision.fetch("https://example.test/weight.bin", target, item, lambda _: None)
            self.assertIsNone(request.call_args_list[0].args[0].get_header("Range"))
            self.assertEqual(request.call_args_list[1].args[0].get_header("Range"), "bytes=5-")
            self.assertEqual(target.read_bytes(), content)

    def test_compatible_hub_cache_keeps_original_and_copies_only_verified_bytes(self):
        content = b"sample model"
        item = {"path": "nested/weight.bin", "bytes": len(content), "sha256": sha256(content).hexdigest()}
        model = {"repo": "example/frozen", "revision": "fixed"}
        with TemporaryDirectory() as work:
            cache = Path(work) / "hub"
            source = cache / "models--example--frozen/snapshots/fixed" / item["path"]
            source.parent.mkdir(parents=True)
            source.write_bytes(b"bad")
            target = Path(work) / "app/models/weight.bin"
            with patch.dict("os.environ", {"HF_HUB_CACHE": str(cache)}):
                self.assertFalse(provision.cached_file(model, item, target))
                self.assertFalse(target.exists())
                source.write_bytes(content)
                self.assertTrue(provision.cached_file(model, item, target))
            self.assertEqual(target.read_bytes(), content)
            target.write_bytes(b"new")
            self.assertEqual(source.read_bytes(), content)


if __name__ == "__main__":
    unittest.main()
