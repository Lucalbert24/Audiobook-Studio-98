"""Regression and invariant tests for Linguistic Normalization V2 (Experiment A)."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from studio98.book import make_plan
from studio98.normalizer_v2 import NORMALIZER_V2_VERSION, compile_for_narration_v2, strict_roman_to_int
from studio98.recognize import comparisons


class NormalizerV2Test(unittest.TestCase):
    def test_reported_defect_and_roman_false_positives_fixed(self):
        must_preserve_it = [
            "La parte di testo resta.",
            "Il libro di Marco è sul tavolo.",
            "La parte ci sembra giusta.",
            "Il capitolo vi mostra la via.",
            "Nel libro il protagonista parte.",
            "Il re li chiamò a corte.",
            "Il secolo mi pare lungo.",
            "La versione 2.04 del software è stabile.",
            "Il modello di rete 5G copre tutta la valle.",
        ]
        for s in must_preserve_it:
            res = compile_for_narration_v2(s, "it")
            self.assertEqual(res["spoken_representation"], s, f"Corrupted IT prose: {s}")
            self.assertEqual(res["original_source"], s)
            self.assertEqual(res["normalizer"]["version"], NORMALIZER_V2_VERSION)
            self.assertEqual(len(res["normalizer"]["fingerprint"]), 16)

        must_preserve_en = [
            "The part I read yesterday.",
            "The king did nothing wrong.",
            "In book I saw a light.",
            "The queen mix was ready.",
            "Ed. Smith arrived early.",
            "The 5G network covers the valley.",
        ]
        for s in must_preserve_en:
            res = compile_for_narration_v2(s, "en")
            self.assertEqual(res["spoken_representation"], s, f"Corrupted EN prose: {s}")

    def test_strict_roman_numeral_validation(self):
        self.assertEqual(strict_roman_to_int("IV"), 4)
        self.assertEqual(strict_roman_to_int("XIX"), 19)
        self.assertEqual(strict_roman_to_int("MMXXV"), 2025)
        for bad in ("di", "il", "ci", "vi", "did", "mix", "IL", "IC", "IIII", "VV", "DD", ""):
            self.assertIsNone(strict_roman_to_int(bad), f"Accepted invalid Roman: {bad}")

    def test_italian_and_english_expansions(self):
        r1 = compile_for_narration_v2("Cap. IV, Parte II, Sec. XIX e La Dott.ssa Rossi.", "it")
        self.assertEqual(
            r1["spoken_representation"],
            "Capitolo quarto, Parte seconda, Secolo diciannovesimo e La Dottoressa Rossi.",
        )
        r2 = compile_for_narration_v2("Misura 1 m, pesa 2,5 kg e costa €12,50 il 12/03/2025.", "it")
        self.assertEqual(
            r2["spoken_representation"],
            "Misura un metro, pesa due virgola cinque chilogrammi e costa dodici euro e cinquanta centesimi il dodici marzo duemilaventicinque.",
        )
        r3 = compile_for_narration_v2("Chapter IV, Henry VIII, Jan. 5, 1984 at 3:30 PM for $12.50.", "en")
        self.assertEqual(
            r3["spoken_representation"],
            "Chapter four, Henry the eighth, January fifth, nineteen eighty-four at three thirty PM for twelve dollars and fifty cents.",
        )

    def test_chunk_length_budget_never_exceeded(self):
        # Construct a heavily numeric chunk right near max_input so V2 expansion would exceed it
        text = "999999999 888888888 777777777."
        cfg = {
            "language": "it",
            "segment": "adaptive",
            "target": 40,
            "max_input": 60,
            "chars": 120,
            "normalizer_version": "v2",
        }
        rows = make_plan([("src.txt", "Cap 1", text)], cfg, count=len)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertTrue(row.get("normalization_budget_fallback"))
        self.assertNotIn("spoken_text", row)
        self.assertEqual(row["raw"], text)

    def test_asr_alignment_and_independent_source_guard(self):
        compiled = compile_for_narration_v2("Vedi Cap. IV, p. 42, 1 km.", "it")
        row = {
            "text": compiled["canonical_text"],
            "spoken_text": compiled["spoken_representation"],
            "normalizer": compiled["normalizer"],
        }
        # Exact spoken match -> 0 errors
        c_ok = comparisons(row, "Vedi Capitolo quarto, pagina quarantadue, un chilometro.")
        self.assertEqual(c_ok["deletions"], 0)
        self.assertEqual(c_ok["substitutions"], 0)
        self.assertFalse(c_ok["source_guard"]["omission_suspected"])

        # Genuine omission -> caught by BOTH spoken alignment and source_guard
        c_miss = comparisons(row, "Vedi Capitolo quarto, un chilometro.")
        self.assertGreater(c_miss["deletions"], 0)
        self.assertTrue(c_miss["source_guard"]["omission_suspected"])

        # Legacy row without normalizer -> untouched Beta 2 behavior
        c_legacy = comparisons({"text": "La parte di testo resta."}, "La parte di testo resta.")
        self.assertNotIn("source_guard", c_legacy)
        self.assertEqual(c_legacy["deletions"], 0)
        self.assertEqual(c_legacy["substitutions"], 0)

    def test_italian_unit_elision_and_symmetric_decimal_euro(self):
        # Number followed by Italian elided article l' must NEVER expand 'l' as 'litri'
        r1 = compile_for_narration_v2("Tra il 1920 e il 1945 l'archivio raccolse oltre 1.500 volumi.", "it")
        self.assertNotIn("litri", r1["spoken_representation"])
        self.assertIn("millenovecentoquarantacinque l'archivio", r1["spoken_representation"])

        # Whisper decimal currency word '12,50 euro' must align symmetrically with '€ 12,50' without semantic false positive
        src = "Nel capitolo IV il biglietto costa € 12,50 e la temperatura scende a -5 °C."
        compiled = compile_for_narration_v2(src, "it")
        row = {
            "text": compiled["canonical_text"],
            "spoken_text": compiled["spoken_representation"],
            "normalizer": compiled["normalizer"],
        }
        hyp = "Nel capitolo quarto il biglietto costa 12,50 euro e la temperatura scende a meno 5 gradi Celsius."
        comp = comparisons(row, hyp)
        self.assertFalse(comp["source_guard"]["numeric_or_sign_mismatch"])
        self.assertFalse(comp["source_guard"]["semantic_critical"])


if __name__ == "__main__":
    unittest.main()
