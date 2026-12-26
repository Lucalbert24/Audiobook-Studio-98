"""Generalization benchmark and unit tests for Adaptive Chapter Intelligence (Phase 22)."""
from pathlib import Path
import tempfile
import unittest
import zipfile

from studio98.chapter_intelligence import (
    SELECTION_PROFILES,
    apply_intelligent_merging,
    classify_and_score_chapters,
)
from studio98.ingest import ingest


def _make_epub(path, title, lang, items):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
            "</container>",
        )
        manifest_xml = "\n".join(
            f'<item id="i{idx}" href="{href}" media-type="application/xhtml+xml"/>'
            for idx, (href, _) in enumerate(items, 1)
        )
        spine_xml = "\n".join(f'<itemref idref="i{idx}"/>' for idx in range(1, len(items) + 1))
        zf.writestr(
            "OEBPS/content.opf",
            f'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f"<dc:title>{title}</dc:title><dc:creator>Author</dc:creator><dc:language>{lang}</dc:language>"
            f"</metadata><manifest>{manifest_xml}</manifest><spine>{spine_xml}</spine></package>",
        )
        for href, body in items:
            zf.writestr(f"OEBPS/{href}", f'<html xmlns="http://www.w3.org/1999/xhtml"><body>{body}</body></html>')


def _prose(n_words, seed="Parola"):
    return " ".join(f"{seed} numero {i} nel testo narrativo." for i in range(1, max(1, n_words // 6) + 1))


class AdaptiveChapterIntelligenceTest(unittest.TestCase):
    def test_eight_genre_generalization_benchmark_vs_previous_selector(self):
        books = [
            # 1. Novel (romanzo)
            ("novel", "it", [
                ("frontispiece.xhtml", "<h1>Frontespizio</h1><p>Romanzo. © 2026 Tutti i diritti riservati.</p>"),
                ("prologo.xhtml", f"<h1>Prologo</h1><p>{_prose(90)}</p>"),
                ("ch1.xhtml", f"<h1>Capitolo 1</h1><p>{_prose(300)}</p>"),
                ("ch2.xhtml", f"<h1>Capitolo 2</h1><p>{_prose(320)}</p>"),
                ("epilogo.xhtml", f"<h1>Epilogo</h1><p>{_prose(110)}</p>"),
            ], [False, True, True, True, True]),
            # 2. Short story collection (raccolta di racconti)
            ("stories", "en", [
                ("about_author.xhtml", f"<h1>About the author</h1><p>{_prose(80, 'Bio')}</p>"),
                ("s1.xhtml", f"<h1>The Glass Harbour</h1><p>{_prose(180)}</p>"),
                ("s2.xhtml", f"<h1>Winter Train</h1><p>{_prose(95)}</p>"),
                ("s3.xhtml", f"<h1>Paper Lantern</h1><p>{_prose(210)}</p>"),
            ], [False, True, True, True]),
            # 3. Poetry collection (raccolta poetica) with short poems & separator
            ("poetry", "it", [
                ("toc.xhtml", "<h1>Indice</h1><p><a href='p1.xhtml'>Poesia I</a></p>"),
                ("p1.xhtml", "<h1>Alba sul molo</h1><p>Vento leggero<br/>sull'acqua chiara<br/>scorre il silenzio<br/>fino alla riva</p>"),
                ("p2.xhtml", "<h1>Notturno</h1><p>Ombre lunghe<br/>tra i pini antichi<br/>canta la notte<br/>sotto la luna</p>"),
            ], [False, True, True]),
            # 4. Essay (saggio)
            ("essay", "it", [
                ("intro.xhtml", f"<h1>Introduzione</h1><p>{_prose(140)}</p>"),
                ("ch1.xhtml", f"<h1>Capitolo 1: Metodo</h1><p>{_prose(280)}</p>"),
                ("biblio.xhtml", "<h1>Bibliografia</h1><p>Eco, vol. 2, pp. 14-22, 1975; Rossi, vol. 1, pp. 3-9, 1988; Bianchi, pp. 40-55, 2001.</p>"),
                ("note.xhtml", f"<h1>Note</h1><p>{_prose(90, 'Nota')}</p>"),
            ], [True, True, False, False]),
            # 5. Autobiography (autobiografia)
            ("autobiography", "it", [
                ("cronologia.xhtml", f"<h1>Cronologia</h1><p>{_prose(90, 'Anno')}</p>"),
                ("ch1.xhtml", f"<h1>Capitolo 1: Infanzia</h1><p>{_prose(260)}</p>"),
                ("ch2.xhtml", f"<h1>Capitolo 2: Viaggi</h1><p>{_prose(270)}</p>"),
            ], [False, True, True]),
            # 6. Very short intentional chapters (no rigid minimum word threshold!)
            ("micro_chapters", "en", [
                ("ch1.xhtml", "<h1>1</h1><p>She opened the door and saw the sea.</p>"),
                ("ch2.xhtml", "<h1>2</h1><p>The letter was already gone from the table.</p>"),
                ("ch3.xhtml", "<h1>3</h1><p>Rain fell on the empty square until dawn.</p>"),
            ], [True, True, True]),
            # 7. EPUB with defective TOC (chapters without nav entries)
            ("defective_toc", "it", [
                ("toc.xhtml", "<h1>Sommario</h1><p>Sommario</p>"),
                ("c1.xhtml", f"<h1>Parte Prima</h1><p>{_prose(220)}</p>"),
                ("c2.xhtml", f"<h1>Parte Seconda</h1><p>{_prose(230)}</p>"),
            ], [False, True, True]),
            # 8. Irregular structure with typographic separator fragment merged losslessly
            ("irregular_merge", "it", [
                ("c1.xhtml", f"<h1>Capitolo 1</h1><p>{_prose(200)}</p>"),
                ("sep.xhtml", "<p>. . .</p>"),
                ("c2.xhtml", f"<h1>Capitolo 2</h1><p>{_prose(210)}</p>"),
            ], [True, True]),  # sep.xhtml is merged into c1, leaving 2 chapters both included!
        ]

        total_sections = 0
        correct_decisions = 0
        narrative_loss = 0
        rc6_unwanted = 0
        rc5_unwanted = 0

        with tempfile.TemporaryDirectory() as tmp:
            for name, lang, items, expected_recommended in books:
                epub = Path(tmp) / f"{name}.epub"
                _make_epub(epub, name, lang, items)
                an = ingest(epub)["analysis"]
                chapters = an["chapters"]
                excluded = set(an["selection_profiles"]["recommended"]["exclude"])
                self.assertEqual(len(chapters), len(expected_recommended), f"Unexpected count in {name}")
                for idx, (ch, exp) in enumerate(zip(chapters, expected_recommended), 1):
                    total_sections += 1
                    pred = idx not in excluded
                    if pred == exp:
                        correct_decisions += 1
                    if exp and not pred:
                        narrative_loss += 1
                    if not exp and pred:
                        rc6_unwanted += 1
                    if not exp:
                        rc5_unwanted += 1  # Previous selector included all sections!

        accuracy = correct_decisions / total_sections
        self.assertGreaterEqual(accuracy, 0.95, f"Accuracy={accuracy:.2%}")
        self.assertEqual(narrative_loss, 0, "Zero narrative content loss required")
        self.assertLess(rc6_unwanted, rc5_unwanted)
        self.assertEqual(rc6_unwanted, 0, "Zero unwanted inclusions in benchmark")

    def test_intelligent_merging_preserves_offsets_and_short_poetry(self):
        sections = [
            ("s1", "Capitolo 1", "Testo narrativo iniziale abbastanza lungo da essere capitolo."),
            ("s2", "Separatore", ". . ."),
            ("s3", "Poesia breve", "Vento\nchiaro\nsul mare"),
        ]
        chapters = [
            {"section_id": "s1", "title": "Capitolo 1", "boundary_reason": "heading", "depth": 1,
             "confidence": 0.8, "word_count": 9, "characters": len(sections[0][2]),
             "source_spans": [{"source": "a.xhtml", "start": 0, "end": 10, "section_start": 0, "section_end": len(sections[0][2]), "word_count": 9, "status": "included", "section_id": "s1"}]},
            {"section_id": "s2", "title": "Separatore", "boundary_reason": "fallback", "depth": 1,
             "confidence": 0.55, "word_count": 0, "characters": 5,
             "source_spans": [{"source": "b.xhtml", "start": 0, "end": 5, "section_start": 0, "section_end": 5, "word_count": 0, "status": "included", "section_id": "s2"}]},
            {"section_id": "s3", "title": "Poesia breve", "boundary_reason": "epub-nav", "depth": 1,
             "confidence": 0.99, "word_count": 5, "characters": len(sections[2][2]),
             "source_spans": [{"source": "c.xhtml", "start": 0, "end": 19, "section_start": 0, "section_end": len(sections[2][2]), "word_count": 5, "status": "included", "section_id": "s3"}]},
        ]
        classify_and_score_chapters(sections, chapters, language="it")
        m_sec, m_ch = apply_intelligent_merging(sections, chapters, language="it")
        self.assertEqual(len(m_sec), 2)
        self.assertIn(". . .", m_sec[0][2])
        self.assertEqual(m_ch[0]["merged_from"][0]["section_id"], "s2")
        self.assertEqual(m_ch[1]["section_id"], "s3")  # Short poem preserved!


if __name__ == "__main__":
    unittest.main()
