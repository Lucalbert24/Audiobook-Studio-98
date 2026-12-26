"""Production recognizer deadlines and interrupted matched-window receipts."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from studio98.text import atomic_json, load_json, sha
from studio98.recognize import run


class ResumeScoreTest(unittest.TestCase):
    def exercise(self, peer):
        with TemporaryDirectory() as work:
            folder = Path(work)
            (folder / "windows").mkdir()
            windows = []
            for n in range(1, 4):
                audio = folder / "windows" / f"{n}.wav"
                audio.write_bytes(bytes([n]))
                windows.append({"chapter": n, "file": audio.name, "sha256": sha(audio),
                                "text": "Good morning.", "seconds": 1})
            atomic_json(folder / "windows.json", {"language": "en", "manifest": "job", "windows": windows})
            recognized = []
            deadlines = []
            interrupted = True

            @contextmanager
            def lease(deadline):
                deadlines.append(deadline)
                yield lambda: None, []

            def recognize(path, **kw):
                n = int(Path(path).stem)
                if interrupted and n == 3:
                    raise RuntimeError("interrupted")
                recognized.append(n)
                return SimpleNamespace(text="Good morning.") if peer else {"text": "Good morning.", "segments": []}

            modules = {"mlx_audio.stt": SimpleNamespace(load=lambda _: SimpleNamespace(generate=recognize)),
                       "mlx_whisper": SimpleNamespace(transcribe=recognize)}
            module = "matched-peer" if peer else "matched-whisper"
            with patch.dict("sys.modules", modules), patch("studio98.recognize.mlx_lease", lease), \
                    patch("studio98.recognize.snapshot", return_value=Path("pinned")), \
                    patch("studio98.recognize.time.monotonic", return_value=100_000), \
                    patch("studio98.recognize.recognizer_identity", return_value={"version": "test"}):
                with self.assertRaisesRegex(RuntimeError, "interrupted"):
                    run([folder], peer=peer, production=True)
                (folder / (module + "-segments") / "00002.json").write_text("truncated")
                interrupted = False
                run([folder], peer=peer, production=True)
                self.assertEqual(recognized, [1, 2, 2, 3])
                self.assertEqual(deadlines, [None, None])
                receipt = folder / (module + ".json")
                self.assertEqual(len(load_json(receipt)["segments"]), 3)
                receipt.unlink()
                run([folder], peer=peer)
                self.assertEqual(deadlines, [None, None])  # Receipt-only passes must not reserve Metal.
                receipt.unlink()
                (folder / (module + "-segments") / "00003.json").unlink()
                run([folder], peer=peer)
                self.assertEqual(deadlines[-1], 101800)

    def test_primary_resume(self):
        self.exercise(False)

    def test_peer_resume_for_recovery_candidate(self):
        self.exercise(True)
