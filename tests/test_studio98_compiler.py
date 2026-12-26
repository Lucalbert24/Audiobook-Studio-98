"""Unit tests for the source-preserving Narration Text Compiler."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from studio98.compiler import compile_for_narration, int_to_words, roman_to_int


class CompilerTest(unittest.TestCase):
    def test_four_representations_and_bibliographic_expansion(self):
        raw = "G. Vidal,   op. cit., pp. 3-10; trad. it. Cronache del Mediterraneo."
        res = compile_for_narration(raw, "it")
        self.assertEqual(res["original_source"], raw)
        self.assertIn("op. cit.", res["canonical_text"])
        self.assertIn("opera citata", res["spoken_representation"])
        self.assertIn("pagine da 3 a 10", res["spoken_representation"])
        self.assertIn("traduzione italiana:", res["spoken_representation"])
        self.assertEqual(res["voxtral_input"], res["spoken_representation"])
        self.assertGreaterEqual(len(res["mappings"]), 3)

    def test_context_aware_roman_numerals_and_units(self):
        it_res = compile_for_narration("Nel secolo XX percorse 15 km.", "it")
        self.assertIn("secolo ventesimo", it_res["spoken_representation"])
        self.assertIn("15 chilometri", it_res["spoken_representation"])

        # Standalone 'I' in English must NOT be converted as Roman numeral 1
        en_res = compile_for_narration("I walked 5 km in Chapter IV.", "en")
        self.assertTrue(en_res["spoken_representation"].startswith("I walked"))
        self.assertIn("5 kilometers", en_res["spoken_representation"])
        self.assertIn("Chapter four", en_res["spoken_representation"])

    def test_non_speech_never_reaches_voxtral(self):
        sep = compile_for_narration(". . .", "it")
        self.assertIsNone(sep["voxtral_input"])
        self.assertEqual(sep["non_speech"]["action"], "silence")

        sym = compile_for_narration("=", "it")
        self.assertEqual(sym["voxtral_input"], "uguale.")

    def test_homograph_ambiguity_flagging(self):
        res = compile_for_narration("I principi della fisica sono ancora validi.", "it")
        words = {a["word"] for a in res["ambiguities"]}
        self.assertEqual(words, {"principi", "ancora"})

    def test_number_and_roman_helpers(self):
        self.assertEqual(roman_to_int("XIV"), 14)
        self.assertEqual(int_to_words(1985, "it"), "millenovecentottantacinque")
        self.assertEqual(int_to_words(42, "en"), "forty-two")


if __name__ == "__main__":
    unittest.main()
