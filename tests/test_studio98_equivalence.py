"""Unit tests for equivalence-aware ASR comparison."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from studio98.equivalence import equivalence_edit_counts


class EquivalenceTest(unittest.TestCase):
    def test_digits_and_abbreviations_match_spoken_expansion(self):
        ref = "vol. 4, n. 12, p. 45"
        hyp = "volume quattro numero dodici pagina quarantacinque"
        counts, _ = equivalence_edit_counts(ref, hyp, "it")
        self.assertEqual(counts["deletions"], 0)
        self.assertEqual(counts["substitutions"], 0)
        self.assertEqual(counts["insertions"], 0)

    def test_accents_and_elisions_do_not_cause_false_errors(self):
        ref = "La nave gettò l'àncora e s'apre a levante."
        hyp = "La nave getto l ancora e si apre a levante"
        counts, _ = equivalence_edit_counts(ref, hyp, "it")
        self.assertEqual(counts["deletions"], 0)
        self.assertEqual(counts["substitutions"], 0)

    def test_genuine_single_word_omission_is_still_detected(self):
        ref = "Il manoscritto non era ancora stato pubblicato."
        hyp = "Il manoscritto non era stato pubblicato"
        counts, _ = equivalence_edit_counts(ref, hyp, "it")
        self.assertEqual(counts["deletions"], 1)

    def test_meaningful_numerical_and_repetition_changes_are_never_concealed(self):
        # 15 vs 16 must be detected as a substitution
        c_num, _ = equivalence_edit_counts("Nel 1985 percorse 15 km.", "Nel 1985 percorse sedici chilometri", "it")
        self.assertEqual(c_num["substitutions"], 1)

        # vol. 4 vs volume 5 must be detected
        c_vol, _ = equivalence_edit_counts("vol. 4, p. 12", "volume cinque pagina dodici", "it")
        self.assertEqual(c_vol["substitutions"], 1)

        # Short repetition must be detected
        c_rep, _ = equivalence_edit_counts("La nave gettò l'ancora.", "La nave getto l ancora l ancora", "it")
        self.assertGreaterEqual(c_rep["insertions"], 2)


if __name__ == "__main__":
    unittest.main()
