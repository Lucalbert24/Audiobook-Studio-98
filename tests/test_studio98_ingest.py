"""CPU-only ingestion and chapter-accounting contract tests."""
from collections import defaultdict
import hashlib
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from studio98.ingest import _tool, ingest


def _epub(path: Path, *, bad_nav=False, traversal=False, missing_spine=False, bad_ncx=False):
    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("META-INF/container.xml", """
            <container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
            <rootfiles><rootfile full-path="Book/content.opf"/></rootfiles></container>
        """)
        bad_ref = '<itemref idref="unknown"/>' if missing_spine else ""
        archive.writestr("Book/content.opf", f"""
          <package xmlns="http://www.idpf.org/2007/opf">
            <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
              <dc:title>La piccola prova</dc:title><dc:creator>Ada Example</dc:creator>
              <dc:language>it-IT</dc:language>
            </metadata>
            <manifest>
              <item id="c" href="copyright.xhtml" media-type="application/xhtml+xml"/>
              <item id="a" href="text/inizio.xhtml" media-type="application/xhtml+xml"/>
              <item id="b" href="text/continuazione.xhtml" media-type="application/xhtml+xml"/>
              <item id="last" href="appendice.xhtml" media-type="application/xhtml+xml"/>
              <item id="nav" href="Nav/contents.xhtml" media-type="application/xhtml+xml" properties="nav"/>
              <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
            </manifest>
            <spine toc="ncx">
              <itemref idref="c"/><itemref idref="a"/>{bad_ref}<itemref idref="a"/>
              <itemref idref="b"/><itemref idref="nav"/><itemref idref="last" linear="no"/>
            </spine>
          </package>""")
        archive.writestr("Book/copyright.xhtml", "<body epub:type='copyright-page'><h1>Copyright</h1>"
                          "<p>© 2015 Ada Example</p><p>All rights reserved.</p></body>")
        archive.writestr("Book/text/inizio.xhtml", """
            <body><header class="pg-boilerplate" id="pg-header"><p>Distribution introduction.</p></header>
            <section epub:type="copyright-page"><p>© 2020 Inline publisher notice.</p></section>
            <h1 id="intro">Introduzione</h1>
            <p>L’introduzione spiega perché la narratrice studia la marea.</p>
            <h1 id="uno">Capitolo I</h1><p>Questa è la prima parte dell’avventura.</p>
            <section id="due"><h1>Capitolo II</h1><p>Sentì il gatto miagolare.</p>
            <aside epub:type="footnote"><p>Nota: il gatto si chiamava Ènea.</p></aside>
            <script>script words must not be narrated</script></section></body>
        """)
        archive.writestr("Book/text/continuazione.xhtml", "<body><p>Era la continuazione della storia.</p><p>2020</p></body>")
        archive.writestr("Book/appendice.xhtml", "<body><h1>Appendice</h1>"
                          "<p>La prova contiene quattro righe sostanziali.</p>"
                          "<footer id='pg-footer' class='pg-boilerplate'><p>Distribution license.</p></footer></body>")
        if bad_nav:
            archive.writestr("Book/Nav/contents.xhtml", b"\x96bad encoding")
        else:
            # Tolerate an omitted list close in the EPUB3 navigation document.
            archive.writestr("Book/Nav/contents.xhtml", """
                <html><body><nav epub:type="toc"><ol>
                <li><a href="../text/inizio.xhtml#due">Capitolo II</a>
                <ol><li><a href="../text/inizio.xhtml#gone">Bad anchor</a></li></ol></li>
                <li><a href="../text/inizio.xhtml#intro">Introduzione</a></li>
                <li><a href="../text/inizio.xhtml#uno">Capitolo I</a></li>
                <li><a href="../text/inizio.xhtml#uno">Capitolo I</a></li>
                </ol></nav></body></html>
            """)
        archive.writestr("Book/toc.ncx", "<bad-ncx" if bad_ncx else """<ncx><navMap>
            <navPoint><navLabel><text>Introduzione</text></navLabel><content src="text/inizio.xhtml#intro"/></navPoint>
            <navPoint><navLabel><text>Capitolo I</text></navLabel><content src="text/inizio.xhtml#uno"/></navPoint>
            <navPoint><navLabel><text>Capitolo II</text></navLabel><content src="text/inizio.xhtml#due"/></navPoint>
            </navMap></ncx>""")
        if traversal:
            archive.writestr("Book/../../unexpected.txt", "Invalid archive entry")


def _make_pdf(path, page_lines):
    """Minimal real PDF with outline, Info metadata, and repeat page margins."""
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R /Outlines 5 0 R >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        4: b"<< /Title (A Synthetic Tide) /Author (Ada Example) >>",
        5: b"<< /Type /Outlines /First 6 0 R /Last 6 0 R /Count 1 >>",
        6: b"<< /Title (Chapter I) /Parent 5 0 R /Dest [7 0 R /Fit] >>",
    }
    references = []
    for index, lines in enumerate(page_lines):
        page, stream = 7 + index * 2, 8 + index * 2
        references.append(f"{page} 0 R")
        objects[page] = f"""<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]
            /Contents {stream} 0 R /Resources << /Font << /F1 3 0 R >> >> >>""".encode()
        text = b"".join(
            f"BT /F1 14 Tf 50 {position} Td ({line}) Tj ET\n".encode()
            for position, line in lines
        )
        objects[stream] = b"<< /Length %d >>\nstream\n" % len(text) + text + b"endstream"
    objects[2] = f"<< /Type /Pages /Count {len(references)} /Kids [{' '.join(references)}] >>".encode()
    data = b"%PDF-1.4\n"
    offsets = []
    for position in range(1, max(objects) + 1):
        offsets.append(len(data))
        data += b"%d 0 obj\n" % position + objects[position] + b"\nendobj\n"
    xref = len(data)
    data += b"xref\n0 %d\n0000000000 65535 f \n" % (len(offsets) + 1)
    data += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    data += b"trailer << /Size %d /Root 1 0 R /Info 4 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(offsets) + 1, xref,
    )
    path.write_bytes(data)


class IngestTest(unittest.TestCase):
    def assert_accounted(self, book):
        columns = defaultdict(int)
        section_text = {key: raw for key, _, raw in book["sections"]}
        source_parts = defaultdict(list)
        for span in book["analysis"]["source_spans"]:
            self.assertEqual(span["start"], columns[span["source"]])
            columns[span["source"]] = span["end"]
            if span["status"] == "included":
                excerpt = section_text[span["section_id"]][span["section_start"]:span["section_end"]]
                self.assertEqual(len(excerpt), span["end"] - span["start"])
                source_parts[span["section_id"]].append(excerpt)
            else:
                self.assertTrue(span["reason"])
        for document in book["analysis"]["sources"]:
            self.assertEqual(columns[document["source"]], document["characters"])
        for key, text in section_text.items():
            self.assertEqual(text.split(), "".join(source_parts[key]).split())

    def test_epub_reconciles_nested_navigation_and_spanning_chapters(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "fable.epub"
            _epub(source)
            book = ingest(source)
        self.assertEqual((book["title"], book["author"], book["language"]),
                         ("La piccola prova", "Ada Example", "it-IT"))
        self.assertEqual([title for _, title, _ in book["sections"]],
                         ["Introduzione", "Capitolo I", "Capitolo II", "Appendice"])
        self.assertIn("continuazione", book["sections"][2][2])
        self.assertIn("2020", book["sections"][2][2])
        self.assertIn("Ènea", book["sections"][2][2])
        self.assertNotIn("script words", "".join(raw for _, _, raw in book["sections"]))
        self.assertNotIn("Inline publisher notice", "".join(raw for _, _, raw in book["sections"]))
        issues = {entry["code"] for entry in book["analysis"]["anomalies"]}
        self.assertLessEqual({"duplicate_spine_reference", "duplicate_navigation_entry",
                              "navigation_out_of_reading_order", "broken_navigation_anchor"}, issues)
        self.assertTrue(book["analysis"]["completeness_verified"])
        self.assert_accounted(book)

    def test_repeated_epub_title_requires_edition_and_author_to_exclude(self):
        from studio98.ingest import _exclude_repeated_title_page, _extract_xhtml, _html
        value = (b"<body><h1>The Harbour</h1><h2>Ada Example</h2>"
                 b"<p>First published 1920. Copyright 1920 by Example.</p>"
                 b"<h1>The Harbour</h1><p>The tide carried the fishing boats away.</p></body>")
        parsed = _extract_xhtml(_html(value), "first.xhtml", True, False, [])
        _exclude_repeated_title_page(parsed, "The Harbour", "Ada Example")
        start, end, reason = parsed.rejected[0]
        self.assertEqual(reason, "repeated_title_page")
        self.assertIn("Copyright", parsed.text[start:end])
        self.assertIn("fishing boats", parsed.text[end:])
        other = _extract_xhtml(_html(value.replace(b"<h2>Ada Example</h2>",
                                                   b"<h2>Introduction</h2>")), "first.xhtml", True, False, [])
        _exclude_repeated_title_page(other, "The Harbour", "Ada Example")
        self.assertEqual(other.rejected, [])
        split = value.replace(b"<h1>The Harbour</h1>", b"<h1>The</h1><h1>Harbour</h1>", 1)
        parsed = _extract_xhtml(_html(split), "first.xhtml", True, False, [])
        _exclude_repeated_title_page(parsed, "The Harbour", "Ada Example")
        self.assertEqual([value[2] for value in parsed.rejected], ["repeated_title_page"])

    def test_gutenberg_distribution_notices_are_excluded_without_losing_prose(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "gutenberg.epub"
            _epub(source)
            book = ingest(source)
        text = " ".join(raw for _, _, raw in book["sections"])
        self.assertNotIn("Distribution", text)
        self.assertIn("quattro righe sostanziali", text)
        excluded = [span for span in book["analysis"]["source_spans"]
                    if span.get("reason") == "gutenberg_distribution_notice"]
        self.assertEqual(len(excluded), 2)
        self.assert_accounted(book)

    def test_bad_nav_falls_back_to_ncx_and_missing_spine_requires_review(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "broken.epub"
            _epub(source, bad_nav=True, missing_spine=True)
            book = ingest(source)
        self.assertTrue(book["analysis"]["manual_review_required"])
        self.assertEqual([title for _, title, _ in book["sections"]],
                         ["Introduzione", "Capitolo I", "Capitolo II", "Appendice"])
        self.assertIn("malformed_nav_document", {x["code"] for x in book["analysis"]["anomalies"]})
        self.assert_accounted(book)

    def test_malformed_nav_and_ncx_preserve_dom_heading_boundaries(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "broken.epub"
            _epub(source, bad_nav=True, bad_ncx=True)
            book = ingest(source)
        self.assertTrue(book["analysis"]["completeness_verified"])
        self.assertEqual([title for _, title, _ in book["sections"]],
                         ["Introduzione", "Capitolo I", "Capitolo II", "Appendice"])
        self.assertIn("malformed_ncx", {x["code"] for x in book["analysis"]["anomalies"]})
        self.assert_accounted(book)

    def test_rejects_archive_traversal(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "broken.epub"
            _epub(source, traversal=True)
            with self.assertRaisesRegex(ValueError, "Unsafe member"):
                ingest(source)

    def test_plain_text_offsets_preserve_punctuation(self):
        content = "Chapter I\n\n“Look,” D’Angelo said.\n\nChapter II\n\nAnch’io!\n"
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "plain.txt"
            source.write_bytes(content.encode("utf-8-sig"))
            book = ingest(source)
            self.assertEqual(book["source_sha256"], hashlib.sha256(source.read_bytes()).hexdigest())
        self.assertEqual("".join(raw for _, _, raw in book["sections"]), content)
        self.assertEqual([title for _, title, _ in book["sections"]], ["Chapter I", "Chapter II"])
        self.assert_accounted(book)

    def test_pdf_metadata_chapter_repair_and_page_spans(self):
        try:
            _tool("pdftotext")
            _tool("pdfinfo")
        except ValueError as exc:
            self.skipTest(str(exc))
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "tide.pdf"
            _make_pdf(source, [
                [(745, "Trial edition"), (700, "Chapter I"),
                 (655, "The tide had dropped by dawn."), (65, "1")],
                [(745, "Trial edition"), (700, "Part of the same chapter."),
                 (655, "The moon rose over the channel."), (65, "2")],
                [(745, "Trial edition"), (700, "Appendix"),
                 (655, "This explanation is intentionally retained."), (65, "3")],
            ])
            book = ingest(source)
        self.assertEqual((book["title"], book["author"]), ("A Synthetic Tide", "Ada Example"))
        self.assertEqual([title for _, title, _ in book["sections"]], ["Chapter I", "Appendix"])
        self.assertIn("The moon", book["sections"][0][2])
        self.assertNotIn("Trial edition", "".join(raw for _, _, raw in book["sections"]))
        pages = [span["page"] for span in book["analysis"]["chapters"][0]["source_spans"]]
        self.assertLessEqual({1, 2}, set(pages))
        self.assert_accounted(book)

    def test_pdf_layout_distinguishes_untitled_chapters_from_editorial_note_entries(self):
        from studio98.ingest import _pdf_page, _reconcile

        pages = [
            "Bibliography\n\nI. A numbered annotation wraps across\nthe text here.\n"
            "II. Another citation wraps across\nthe next line.\n",
            "                     I\nThe first chapter begins.\n",
            "It continues here.\n\n2\n\nThe second chapter begins.\n\n"
            "Appendix\n\nA substantive editorial note remains included.\n",
        ]
        issues = []
        documents = [_pdf_page(page, i, page, issues, page) for i, page in enumerate(pages, 1)]
        sections, analysis = _reconcile("Novel", "en", documents, [], {}, issues, "pdf")
        self.assertEqual([title for _, title, _ in sections], ["Bibliography", "I", "2", "Appendix"])
        self.assertEqual(analysis["numbered_chapter_count"], 2)
        self.assertIn("Another citation", sections[0][2])
        self.assertIn("It continues here", sections[1][2])
        self.assert_accounted({"sections": sections, "analysis": analysis})

    def test_pdf_blank_page_is_not_treated_as_missing_content(self):
        try:
            _tool("pdftotext")
            _tool("pdfinfo")
            _tool("pdftoppm")
        except ValueError as exc:
            self.skipTest(str(exc))
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "blank-page.pdf"
            _make_pdf(source, [
                [(745, "Chapter I"), (705, "The tide had dropped by dawn.")],
                [],
                [(680, "Text on the third page continues the chapter.")],
            ])
            book = ingest(source)
        self.assertTrue(book["analysis"]["completeness_verified"])
        self.assertIn("pdf_blank_page", {row["code"] for row in book["analysis"]["anomalies"]})
        self.assertIn("third page", book["sections"][0][2])
        self.assert_accounted(book)


if __name__ == "__main__":
    unittest.main()
