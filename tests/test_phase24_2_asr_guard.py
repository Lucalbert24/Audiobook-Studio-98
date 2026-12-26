"""Regression tests for Phase 24.2: ASR adaptive memory guard propagation & phase lifecycle."""
from __future__ import annotations

from contextlib import contextmanager
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from studio98.book import RATE, save_audio
from studio98.manifest import initialize
from studio98.pipeline import windows
from studio98 import recognize
from studio98.text import atomic_json, load_json


def _make_wav_job(base: Path, *, adaptive: bool, low_memory: bool | None = None, n_chunks: int = 3, base_hz: float = 200.0):
    job_dir = base / "job"
    job_dir.mkdir(parents=True, exist_ok=True)
    src = job_dir / "source.txt"
    src.write_text("Test text.", encoding="utf-8")
    rows = [
        {
            "id": i,
            "chapter": 1,
            "title": "Cap 1",
            "source": "s1",
            "start": (i - 1) * 15,
            "end": i * 15,
            "raw": f"Frase numero {i}. ",
            "text": f"Frase numero {i}.",
            "text_units": 15,
            "boundary": 5,
        }
        for i in range(1, n_chunks + 1)
    ]
    cfg = {
        "backend": "voxtral",
        "language": "it",
        "voice": "it_male",
        "batch": 1,
        "seed": 2026,
        "cache_bytes": (32 if adaptive else 384) * 1024**2,
        "low_memory": adaptive if low_memory is None else low_memory,
        "adaptive_memory": adaptive,
    }
    manifest = initialize(
        job_dir,
        src,
        ("Test", "Author", [("s1", "Cap 1", "Test")], None),
        cfg,
        rows,
        model={"repo": "test", "revision": "rev1"},
    )
    t = np.linspace(0, 0.4, int(RATE * 0.4), dtype=np.float32)
    for idx, row in enumerate(rows):
        audio = (0.12 * np.sin(2 * np.pi * (base_hz + idx * 40) * t)).astype(np.float32)
        save_audio(job_dir, row, manifest["id"], audio, 5, "studio")
    return job_dir, manifest


class _FakeGuard:
    def __init__(self, adaptive: bool):
        self.adaptive = adaptive
        self.phases: list[str] = []
        self.calls = 0

    def __call__(self, force=False):
        self.calls += 1

    def enter_phase(self, name: str):
        self.phases.append(name)


class TestPhase242AsrGuard(unittest.TestCase):
    def test_windows_propagates_adaptive_and_execution_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            job_dir, manifest = _make_wav_job(Path(tmp), adaptive=True, n_chunks=2)
            ver_dir = job_dir / "verification"
            windows(job_dir, manifest, ver_dir, originals=True)
            data = load_json(ver_dir / "windows.json")
            self.assertEqual(data["executionProfile"], "low-memory-4bit")
            self.assertTrue(data["config"]["adaptive_memory"])
            self.assertTrue(data["config"]["low_memory"])

    def test_windows_preserves_standard_mac_mini_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            job_dir, manifest = _make_wav_job(Path(tmp), adaptive=False, n_chunks=2)
            ver_dir = job_dir / "verification"
            windows(job_dir, manifest, ver_dir, originals=True)
            data = load_json(ver_dir / "windows.json")
            self.assertEqual(data["executionProfile"], "standard")
            self.assertFalse(data["config"]["adaptive_memory"])
            self.assertFalse(data["config"]["low_memory"])

    def test_resolve_adaptive_falls_back_to_parent_job_manifest_for_legacy_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            job_dir, manifest = _make_wav_job(Path(tmp), adaptive=True, n_chunks=2)
            ver_dir = job_dir / "verification"
            windows(job_dir, manifest, ver_dir, originals=True)
            # Strip config/executionProfile to simulate pre-Phase-24.2 windows.json
            legacy = load_json(ver_dir / "windows.json")
            legacy.pop("config", None)
            legacy.pop("executionProfile", None)
            atomic_json(ver_dir / "windows.json", legacy)
            self.assertTrue(recognize.resolve_adaptive_memory(ver_dir, legacy))

    def test_recognize_uses_adaptive_lease_and_runs_loading_phase_only_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            job_dir, manifest = _make_wav_job(Path(tmp), adaptive=True, n_chunks=3)
            ver_dir = job_dir / "verification"
            windows(job_dir, manifest, ver_dir, originals=True)

            captured = []

            @contextmanager
            def fake_lease(deadline=None, *, adaptive=False):
                g = _FakeGuard(adaptive)
                captured.append((adaptive, g))
                yield g, []

            fake_whisper = mock.MagicMock()
            fake_whisper.transcribe.side_effect = [
                {"text": "Frase numero 1.", "segments": []},
                {"text": "Frase numero 2.", "segments": []},
                {"text": "Frase numero 3.", "segments": []},
            ]

            with (
                mock.patch.object(recognize, "snapshot", return_value=Path("/models/whisper/rev1")),
                mock.patch.object(recognize, "recognizer_identity", return_value={"package": "mlx-whisper", "version": "0.4", "mlx": "0.32.5"}),
                mock.patch.object(recognize, "mlx_lease", side_effect=fake_lease),
                mock.patch.dict(sys.modules, {"mlx_whisper": fake_whisper}),
            ):
                recognize.run([ver_dir], peer=False, production=True)

            self.assertEqual(len(captured), 1)
            adaptive_used, guard = captured[0]
            self.assertTrue(adaptive_used)
            # Loading -> stabilizing -> inference ONCE across all 3 windows!
            self.assertEqual(guard.phases, ["loading", "stabilizing", "inference"])
            self.assertEqual(guard.calls, 3)

    def test_recognize_rejects_mixing_incompatible_adaptive_and_standard_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            j_adapt, m_adapt = _make_wav_job(root / "a", adaptive=True, n_chunks=1, base_hz=200.0)
            j_std, m_std = _make_wav_job(root / "b", adaptive=False, n_chunks=1, base_hz=440.0)
            v_adapt = j_adapt / "verification"
            v_std = j_std / "verification"
            windows(j_adapt, m_adapt, v_adapt, originals=True)
            windows(j_std, m_std, v_std, originals=True)

            @contextmanager
            def fake_lease(deadline=None, *, adaptive=False):
                yield _FakeGuard(adaptive), []

            fake_whisper = mock.MagicMock()
            fake_whisper.transcribe.return_value = {"text": "Frase numero 1.", "segments": []}

            with (
                mock.patch.object(recognize, "snapshot", return_value=Path("/models/whisper/rev1")),
                mock.patch.object(recognize, "recognizer_identity", return_value={"package": "mlx-whisper", "version": "0.4", "mlx": "0.32.5"}),
                mock.patch.object(recognize, "mlx_lease", side_effect=fake_lease),
                mock.patch.dict(sys.modules, {"mlx_whisper": fake_whisper}),
            ):
                with self.assertRaises(ValueError) as ctx:
                    recognize.run([v_adapt, v_std], peer=False, production=True)
            self.assertIn("incompatible", str(ctx.exception).lower())

    def test_peer_qwen_sequential_uses_adaptive_guard_and_single_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            job_dir, manifest = _make_wav_job(Path(tmp), adaptive=True, n_chunks=2)
            ver_dir = job_dir / "verification"
            windows(job_dir, manifest, ver_dir, originals=True)

            captured = []

            @contextmanager
            def fake_lease(deadline=None, *, adaptive=False):
                g = _FakeGuard(adaptive)
                captured.append((adaptive, g))
                yield g, []

            fake_engine = mock.MagicMock()
            fake_engine.generate.side_effect = [
                mock.Mock(text="Frase numero 1."),
                mock.Mock(text="Frase numero 2."),
            ]
            fake_stt = mock.MagicMock()
            fake_stt.load.return_value = fake_engine

            with (
                mock.patch.object(recognize, "snapshot", return_value=Path("/models/peer/rev1")),
                mock.patch.object(recognize, "recognizer_identity", return_value={"package": "mlx-audio", "version": "0.6.10", "mlx": "0.32.5"}),
                mock.patch.object(recognize, "mlx_lease", side_effect=fake_lease),
                mock.patch.dict(sys.modules, {"mlx_audio.stt": fake_stt}),
            ):
                recognize.run([ver_dir], peer=True, production=True)

            self.assertEqual(len(captured), 1)
            adaptive_used, guard = captured[0]
            self.assertTrue(adaptive_used)
            self.assertEqual(guard.phases, ["loading", "stabilizing", "inference"])
            fake_stt.load.assert_called_once()

    def test_mac_mini_standard_guard_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            job_dir, manifest = _make_wav_job(Path(tmp), adaptive=False, n_chunks=2)
            ver_dir = job_dir / "verification"
            windows(job_dir, manifest, ver_dir, originals=True)

            captured = []

            @contextmanager
            def fake_lease(deadline=None, *, adaptive=False):
                g = _FakeGuard(adaptive)
                captured.append((adaptive, g))
                yield g, []

            fake_whisper = mock.MagicMock()
            fake_whisper.transcribe.side_effect = [
                {"text": "Frase numero 1.", "segments": []},
                {"text": "Frase numero 2.", "segments": []},
            ]

            with (
                mock.patch.object(recognize, "snapshot", return_value=Path("/models/whisper/rev1")),
                mock.patch.object(recognize, "recognizer_identity", return_value={"package": "mlx-whisper", "version": "0.4", "mlx": "0.32.5"}),
                mock.patch.object(recognize, "mlx_lease", side_effect=fake_lease),
                mock.patch.dict(sys.modules, {"mlx_whisper": fake_whisper}),
            ):
                recognize.run([ver_dir], peer=False, production=True)

            self.assertEqual(len(captured), 1)
            adaptive_used, guard = captured[0]
            self.assertFalse(adaptive_used)
            self.assertEqual(guard.phases, [])


if __name__ == "__main__":
    unittest.main()
