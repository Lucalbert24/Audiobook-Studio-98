"""Unit tests for the candidate hierarchical Stage 1 screen."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from studio98.recognize import hierarchical_stage1_suspect


class HierarchicalStage1Test(unittest.TestCase):
    def test_clean_normalized_and_defects(self):
        ok, reason, _ = hierarchical_stage1_suspect({"text": "Nel 1985 percorse 15 km."}, "Nel millenovecentottantacinque percorse quindici chilometri", 4.5, "it")
        self.assertFalse(ok)
        self.assertEqual(reason, "clean")

        miss, reason_m, _ = hierarchical_stage1_suspect({"text": "Il manoscritto non era ancora stato pubblicato."}, "Il manoscritto non era stato pubblicato", 3.5, "it")
        self.assertTrue(miss)
        self.assertEqual(reason_m, "deletion_or_repetition")

        hal, reason_h, _ = hierarchical_stage1_suspect({"text": "..."}, "parlato inventato", 2.5, "it")
        self.assertTrue(hal)
        self.assertEqual(reason_h, "nonspeech_hallucination")


if __name__ == "__main__":
    unittest.main()
