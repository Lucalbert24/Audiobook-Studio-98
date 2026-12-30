"""Permanent regression suite for Independent Beta 3 Acceptance Gates (N, Q, I, A)."""
import math
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from studio98 import full_concurrent_pipeline as fc
from studio98.book import make_plan
from studio98.normalizer_v2 import compile_for_narration_v2 as compile_v2
from studio98.quality import screening, suspicion
from studio98.recognize import comparisons
from studio98.text import sha


def _row_for(source, lang):
    c = compile_v2(source, lang)
    return {"text": c["canonical_text"], "spoken_text": c["spoken_representation"], "normalizer": c["normalizer"]}


def _write_tone_wav(path: Path, hz: float):
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        w.writeframes(
            b"".join(struct.pack("<h", int(14000 * math.sin(2 * math.pi * hz * i / 24000))) for i in range(24000))
        )


class Beta3AcceptanceRemediationTest(unittest.TestCase):
    def test_gate_n_atomic_normalization(self):
        cases = [
            ("it", "Il prezzo è 12,5 €.", "Il prezzo è dodici euro e cinquanta centesimi."),
            ("it", "Pagò € 12,5.", "Pagò dodici euro e cinquanta centesimi."),
            ("en", "The car cost $12.5.", "The car cost twelve dollars and fifty cents."),
            ("en", "A fee of $0.5 applies.", "A fee of fifty cents applies."),
            ("it", "In Matteo 5:17 leggiamo.", "In Matteo 5:17 leggiamo."),
            ("en", "The equation is 10-3=7.", "The equation is ten minus three equals seven."),
            ("it", "Chiamò lo 02 12345678.", "Chiamò lo zero due uno due tre quattro cinque sei sette otto."),
            ("en", "We flew on flight 007.", "We flew on flight zero zero seven."),
            ("en", "The deadline is 2026-12-29.", "The deadline is December twenty-ninth, two thousand twenty-six."),
            ("it", "La parte di testo resta.", "La parte di testo resta."),
            ("en", "The part I chose was difficult.", "The part I chose was difficult."),
        ]
        for lang, src, expected in cases:
            self.assertEqual(compile_v2(src, lang)["spoken_representation"], expected, f"Failed: {src}")

    def test_gate_q_unified_semantic_screening(self):
        cases = [
            ("it", "Pagò € 12,50.", "Pagò € 13,50.", True),
            ("it", "Non è necessario restare.", "È necessario restare.", True),
            ("it", "Il saldo è -5 euro.", "Il saldo è 5 euro.", True),
            ("en", "He paid $12.50.", "He paid $13.50.", True),
            ("it", "La porta è aperta.", "La porta e aperta.", True),
            ("en", "He paid twelve dollars and fifty cents.", "He paid $12.50.", False),
        ]
        for lang, src, hyp, expected in cases:
            row = _row_for(src, lang)
            m = comparisons(row, hyp)
            m["hypothesis"] = hyp
            flagged = suspicion(m, [], source_text=src, default_language=lang)
            issues, uncertainty, _ = screening([{**row, "chapter": 1, "flags": []}], {1: m}, {1: m}, lang)
            self.assertEqual(flagged, expected, f"suspicion mismatch on {src} vs {hyp}")
            self.assertEqual(bool(issues or uncertainty), expected, f"screening mismatch on {src} vs {hyp}")

    def test_gate_i_default_planner_uses_v2(self):
        cfg = {"language": "it", "segment": "adaptive", "target": 100, "max_input": 200, "chars": 1000}
        row = make_plan([("test", "Chapter", "La parte di testo resta.")], cfg, len)[0]
        self.assertEqual(row.get("spoken_text", row["text"]), "La parte di testo resta.")

    def test_gate_a_quality_receipt_identity_duplicates_and_toctou(self):
        ffmpeg = shutil.which("ffmpeg")
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            wav = d / "raw.wav"
            _write_tone_wav(wav, 330.0)
            row = _row_for("Egli annotò sul quaderno la data del dodici marzo.", "it")
            ev = fc.RawChunkEvent(1, wav, sha(wav), row)

            # A01: defective raw audio rejected
            with self.assertRaises(ValueError):
                fc.build_assembly_proof([ev], d / "a1", "none", "it", lambda *_: "Egli annotò sul quaderno.")

            # A02: defective processed audio rejected
            def fake_dsp(r, rs, dest, pp):
                Path(dest).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(wav, dest)

            with self.assertRaises(ValueError):
                fc.build_assembly_proof(
                    [ev], d / "a2", "permissive_master", "it",
                    lambda p, l: "Egli annotò sul quaderno la data del dodici marzo." if Path(p) == wav else "Egli annotò.",
                    dsp_fn=fake_dsp,
                )

            # A03: changed reference cannot reuse receipt
            fc.build_assembly_proof([ev], d / "a3", "none", "it", lambda *_: "Egli annotò sul quaderno la data del dodici marzo.")
            new_ev = fc.RawChunkEvent(1, wav, sha(wav), _row_for("Un testo completamente diverso.", "it"))
            calls = []
            with self.assertRaises(ValueError):
                fc.build_assembly_proof([new_ev], d / "a3", "none", "it", lambda *a: calls.append(a) or "")
            self.assertEqual(len(calls), 1)

            # A04: duplicate chunk IDs rejected
            with self.assertRaises(ValueError):
                fc.build_assembly_proof([ev, ev], d / "a4", "none", "it", lambda *_: "Egli annotò sul quaderno la data del dodici marzo.")

            # A05: TOCTOU replacement after proof verification cannot alter encoded M4B
            if ffmpeg:
                import numpy as np
                repl = d / "repl.wav"
                _write_tone_wav(repl, 440.0)
                ev5 = fc.RawChunkEvent(1, wav, sha(wav), _row_for("test", "en"))
                proof = fc.build_assembly_proof([ev5], d / "a5", "none", "en", lambda *_: "test")
                real_run = subprocess.run

                def replace_before_open(*args, **kwargs):
                    shutil.copyfile(repl, wav)
                    return real_run(*args, **kwargs)

                with patch.object(fc.subprocess, "run", side_effect=replace_before_open):
                    fc.assemble_m4b_from_proof(proof, d / "race.m4b", Path(ffmpeg))
                raw_pcm = subprocess.check_output(
                    [ffmpeg, "-v", "error", "-i", str(d / "race.m4b"), "-f", "f32le", "-ac", "1", "-ar", "24000", "-"]
                )
                x = np.frombuffer(raw_pcm, dtype="<f4")
                hz = float(np.fft.rfftfreq(len(x), 1 / 24000)[int(np.argmax(abs(np.fft.rfft(x))))])
                self.assertLess(abs(hz - 330.0), 3.0)


if __name__ == "__main__":
    unittest.main()
