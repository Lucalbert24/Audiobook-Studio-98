"""Conservative book extraction with a complete ledger over extracted Unicode.

Spine/fragment reconciliation preserves the original chapter boundaries,
with secondary NCX evidence and a single DOM-order source pass. The block
vocabulary and PDF tool discovery follow the Phase 16 research harness.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import hashlib
from html.parser import HTMLParser
from pathlib import Path
import posixpath
import re
import shutil
import stat
import subprocess
import tempfile
from time import monotonic
import unicodedata
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET
import zipfile

from studio98.book import BLOCKS

ANALYSIS_REVISION = 2

_ARCHIVE_LIMIT = 256 * 1024**2
_MEMBER_LIMIT = 24 * 1024**2
_COVER_LIMIT = 12 * 1024**2
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_NARRATABLE = {"application/xhtml+xml", "text/html"}
_ROMAN = r"(?=[MDCLXVI]+\b)M{0,4}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})"
_ORDINAL_WORDS = (r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
                  r"first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
                  r"primo|secondo|terzo|quarto|quinto|sesto|settimo|ottavo|nono|decimo|"
                  r"undicesimo|dodicesimo")
_EXPLICIT = re.compile(
    r"^(?:capitolo|cap\.?|chapter|parte|part|libro|book)\s+(?:(?:\d{1,4}|" + _ROMAN +
    r")(?=$|[\s.:;–—-])|(?:" + _ORDINAL_WORDS + r")(?=$|\s*[.:–—-]))", re.I
)
_NUMBERED_HEADING = re.compile(r"^(?:" + _ROMAN + r"|[1-9]\d{0,3})(?:[.):–—-](?:\s+\S.*)?)?$", re.I)
_WORD = re.compile(r"[^\W_]+(?:[’'‐‑-][^\W_]+)*")
_CHAPTER_LABEL = re.compile(r"^(?:capitolo|cap\.?|chapter)\s+", re.I)
_PROSE_SECTION = re.compile(
    r"^(?:introduction|introduzione|foreword|prefazione|preface|premessa|prologo|prologue|"
    r"afterword|postfazione|epilogue|epilogo|appendi[xc][ei]?|appendices|bibliography|"
    r"bibliografia|index|indice analitico|footnotes|endnotes|note|acknowledg(?:e)?ments|"
    r"ringraziamenti|about the author|biografia|cronologia|chronology|presentazione)(?:$|\s*[:–—])", re.I
)
_TOC = re.compile(r"^(?:table of contents|contents|indice|sommario)\s*[.:]?$", re.I)
_TOC_ROW = re.compile(r"(?:\.{2,}|…+|\s{2,})\s*(?:\d{1,5}|[ivxlcdm]+)\s*$", re.I)
_EDITION = re.compile(
    r"(?:©|copyright\s*(?:©|\(c\)|\d)|all rights reserved|tutti i diritti riservati|"
    r"isbn\s*[:\-]?\s*(?=\d)|first published|prima edizione)", re.I
)
_NAV_TYPES = {"toc", "landmarks", "page-list", "doc-toc", "doc-pagelist", "doc-landmarks"}
_EDITORIAL_TYPES = {"cover", "titlepage", "copyright-page", "colophon"}
_PAGE_NUMBER = re.compile(r"^(?:(?:page|pag(?:ina|\.)?)\s+)?(?:\d{1,5}|[ivxlcdm]{1,8})$", re.I)


def _key(text):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold()))


def _simple(text):
    return " ".join(text.split())


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _issue(issues, code, **data):
    issues.append({"code": code, **data})


@dataclass
class _Node:
    tag: str
    attrs: dict = field(default_factory=dict)
    children: list = field(default_factory=list)


class _HTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        if tag in {"li", "p", "dt", "dd"}:
            # Tolerate an omitted closing tag at the current block level.
            if self.stack[-1].tag == tag:
                self.stack.pop()
        node = _Node(tag, dict(attrs))
        self.stack[-1].children.append(node)
        if tag not in _VOID:
            if len(self.stack) >= 128:
                raise ValueError("EPUB HTML nesting exceeds 128 elements")
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.stack.pop()

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def _walk(node):
    yield node
    for child in node.children:
        if isinstance(child, _Node):
            yield from _walk(child)


def _node_text(node):
    return "".join(child if isinstance(child, str) else _node_text(child) for child in node.children)


def _html(raw):
    encoding = "utf-8-sig"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    else:
        declared = re.search(rb"""(?:encoding\s*=\s*['"]|charset=["']?)([\w.-]+)""", raw[:512], re.I)
        # EPUB content documents are required to use Unicode. Also accept
        # legacy single-byte encodings explicitly declared by older books.
        if declared:
            name = declared[1].decode("ascii").lower()
            encoding = {
                "utf-8": "utf-8-sig", "iso-8859-1": "latin-1", "windows-1252": "cp1252",
            }.get(name, encoding)
    parser = _HTML()
    parser.feed(raw.decode(encoding))
    parser.close()
    return parser.root


def _tokens(node):
    return set(" ".join(node.attrs.get(key) or "" for key in ("epub:type", "role")).lower().split())


def _xml(raw):
    # Parse metadata templates only. Disallow custom entities, including
    # their UTF-16 spelling. ElementTree never loads external resources.
    if re.search(rb"<!ENTITY\b", raw.replace(b"\0", b""), re.I):
        raise ValueError("EPUB XML entities are unsupported")
    return ET.fromstring(raw)


def _name(node):
    return node.tag.rsplit("}", 1)[-1]


def _children(node, tag):
    return [child for child in node if _name(child) == tag]


def _first(node, tag):
    return next(iter(_children(node, tag)), None)


def _reference(source, uri):
    """Resolve an in-container URI without ever touching the host filesystem."""
    try:
        split = urlsplit(uri.strip())
        relative = unquote(split.path, errors="strict")
        if (split.scheme or split.netloc or split.query or relative.startswith("/")
                or "\\" in relative or "\0" in relative
                or any(ord(char) < 32 for char in relative)):
            return None
        member = posixpath.normpath(posixpath.join(posixpath.dirname(source), relative)) if relative else source
        if not member or member in {".", ".."} or member.startswith("../"):
            return None
        return member, unquote(split.fragment, errors="strict")
    except (UnicodeError, ValueError):
        return None


def _archive_members(archive):
    result = {}
    total = 0
    for item in archive.infolist():
        name = item.orig_filename
        parts = name.rstrip("/").split("/")
        if (not name or any(part in {"", ".", ".."} for part in parts) or "\\" in name
                or ":" in parts[0] or any(ord(char) < 32 for char in name)
                or stat.S_ISLNK(item.external_attr >> 16)):
            raise ValueError("Unsafe member path in EPUB archive")
        if item.is_dir():
            continue
        if name in result or item.flag_bits & 1:
            raise ValueError("EPUB includes a duplicate or encrypted member")
        result[name] = item
        total += item.file_size
        if item.file_size > _MEMBER_LIMIT or total > _ARCHIVE_LIMIT or len(result) > 20000:
            raise ValueError("EPUB archive exceeds extraction limits")
    return result


@dataclass
class _Document:
    path: str
    text: str
    linear: bool = True
    page: int | None = None
    anchors: dict = field(default_factory=dict)
    headings: list = field(default_factory=list)
    rejected: list = field(default_factory=list)
    blocks: list = field(default_factory=list)
    link_chars: int = 0
    semantic_tokens: set = field(default_factory=set)
    extraction_method: str = "native_text"

    def reject_all(self, reason):
        self.rejected = [(0, len(self.text), reason)] if self.text else []


def _strip_editorial(document):
    if document.rejected:
        return
    nonempty = [line.strip() for line in document.text.splitlines() if line.strip()]
    if not nonempty:
        return
    count = len(document.text.split())
    # Filename, heading or length alone never excludes an editorial section.
    notices = sum(bool(_EDITION.search(line)) for line in nonempty)
    edition_heading = _key(nonempty[0]) in {"copyright", "colophon", "diritti d autore"}
    if (edition_heading and ((count <= 140 and notices >= 2) or (count <= 400 and notices >= 4))) or (
        count <= 55 and notices >= 3
    ):
        document.reject_all("copyright_notice")
    elif _TOC.fullmatch(nonempty[0]) and len(nonempty) >= 3 and all(
        _TOC_ROW.search(line) for line in nonempty[1:]
    ):
        document.reject_all("printed_table_of_contents")


def _exclude_repeated_title_page(document, title, author):
    """Recognize leading title-page matter only with repeated title and edition evidence."""
    title_key, author_key = _key(title), _key(author)
    if not title_key or not author_key or any(reason not in {"gutenberg_distribution_notice", "page_marker"}
                                               for _, _, reason in document.rejected):
        return
    headings = [(offset, _key(label), level) for offset, label, level in document.headings]
    titles = {offset for offset, label, _ in headings if label == title_key}
    title_fragments = set()
    for (left, first, level), (right, second, following_level) in zip(headings, headings[1:]):
        if level == following_level and f"{first} {second}" == title_key and _key(document.text[left:right]) == first:
            titles.add(left)
            title_fragments.update((left, right))
    titles = sorted(titles)
    if len(titles) < 2:
        return
    start = titles[0]
    for end in titles[1:]:
        prefix = document.text[start:end]
        internal = {label for offset, label, _ in headings if start < offset < end and offset not in title_fragments}
        preceding = document.text[:start]
        for left, right, _ in reversed(document.rejected):
            if right <= start:
                preceding = preceding[:left] + preceding[right:]
        if (preceding.strip() or len(prefix.split()) > 120 or internal - {title_key, author_key, "by", "di"}
                or any(right > start and left < end for left, right, _ in document.rejected)):
            return
        if author_key in _key(prefix) and len(_EDITION.findall(prefix)) >= 2:
            document.rejected.append((start, end, "repeated_title_page"))
            document.rejected.sort()
            return


def _extract_xhtml(root, path, linear, navigation, issues):
    body = next((node for node in _walk(root) if node.tag == "body"), root)
    document = _Document(path, "", linear)
    output = []
    position = 0

    def append(value):
        nonlocal position
        output.append(value)
        position += len(value)

    def visit(node, excluded=False):
        if isinstance(node, str):
            # Source soft-wraps are spaces. Block/line boundaries are explicit.
            append(re.sub(r"\s+", " ", node))
            return
        if node.tag == "head":
            return
        semantic = _tokens(node)
        if not excluded:
            document.semantic_tokens |= semantic
            if node.tag == "a":
                document.link_chars += len(_node_text(node).strip())
        editorial = False
        if node is not body and semantic & _EDITORIAL_TYPES:
            text = _node_text(node)
            editorial = (len(text.split()) <= 120 and bool(_EDITION.search(text))) or (
                bool(semantic & {"cover", "titlepage"}) and len(text.split()) <= 40
            )
        excluded_reason = (
            "non_narrative_markup" if node.tag in {"script", "style", "template"}
            else "gutenberg_distribution_notice" if (
                (node.tag, node.attrs.get("id")) in {("header", "pg-header"), ("footer", "pg-footer")}
                and "pg-boilerplate" in node.attrs.get("class", "").split()
            )
            else "publisher_marked_editorial" if editorial
            else "page_marker" if semantic & {"pagebreak", "doc-pagebreak"}
            else "navigation" if semantic & _NAV_TYPES or node.tag == "nav"
            else None
        )
        start = position
        if node.tag in {"td", "th"}:
            append(" ")
        elif node.tag in BLOCKS:
            append("\n\n")
        elif node.tag == "br":
            append("\n")
        for key in ("id", "name"):
            anchor = node.attrs.get(key)
            if anchor and (key == "id" or node.tag == "a") and not (excluded or excluded_reason):
                if anchor in document.anchors and document.anchors[anchor] != position:
                    _issue(issues, "duplicate_anchor", source=path, fragment=anchor)
                else:
                    document.anchors[anchor] = position
        if node.tag in {"h1", "h2", "h3", "h4", "h5", "h6"} and not (excluded or excluded_reason):
            label = _simple(_node_text(node))
            if label and len(label) <= 180:
                document.headings.append((position, label, int(node.tag[1])))
        for child in node.children:
            visit(child, excluded or bool(excluded_reason))
        if node.tag in {"td", "th"}:
            append(" ")
        elif node.tag in BLOCKS:
            append("\n\n")
        if excluded_reason and not excluded and position > start:
            document.rejected.append((start, position, excluded_reason))
        elif not excluded and position > start:
            block_kind = (
                "table_row" if node.tag == "tr"
                else "quote" if (node.tag == "blockquote" or "quote" in (node.attrs.get("class") or "").lower())
                else "note" if (node.tag == "aside" or bool(semantic & {"doc-footnote", "footnote", "endnote", "note"}))
                else None
            )
            if block_kind:
                document.blocks.append({"start": start, "end": position, "kind": block_kind})
            elif node.tag in {"p", "div"}:
                inner = _simple(_node_text(node))
                if inner and not re.search(r"[^\W_]", inner, re.UNICODE):
                    document.blocks.append({"start": start, "end": position, "kind": "separator"})

    visit(body)
    document.text = "".join(output)
    # A nav manifest property can mark a mixed content document. The
    # individual navigation trees were excluded, any remaining prose survives.
    remaining = document.text
    for start, end, _ in reversed(document.rejected):
        remaining = remaining[:start] + remaining[end:]
    if navigation and not remaining.strip():
        document.reject_all("navigation_document")
    else:
        editorial = _tokens(body)
        for node in body.children:
            if isinstance(node, _Node) and node.tag in {"section", "div"}:
                if all(
                    sibling is node or isinstance(sibling, str) and not sibling.strip()
                    for sibling in body.children
                ):
                    editorial |= _tokens(node)
        if editorial & _EDITORIAL_TYPES and len(remaining.split()) <= 120:
            document.reject_all("publisher_marked_editorial")
    return document


def _navigation_html(root, source, issues):
    navs = [node for node in _walk(root) if node.tag == "nav"]
    selected = [nav for nav in navs if _tokens(nav) & {"toc", "doc-toc"}]
    if not selected and len(navs) == 1 and not _tokens(navs[0]) & _NAV_TYPES:
        selected = navs
    if not selected:
        _issue(issues, "missing_toc_nav", source=source)
        return []

    entries = []

    def visit(node, depth, ancestors):
        if not isinstance(node, _Node):
            return
        if node.tag == "li":
            label_node = next(
                (child for child in node.children if isinstance(child, _Node) and child.tag in {"a", "span"}),
                None,
            )
            if label_node and label_node.tag == "span":
                group = _simple(_node_text(label_node))
                if group:
                    ancestors = [*ancestors, group]
        if node.tag in {"ol", "ul"}:
            depth += 1
        if node.tag == "a":
            href = node.attrs.get("href") or ""
            label = _simple(_node_text(node))
            if href and label:
                entries.append({"kind": "epub-nav", "source": source, "href": href,
                                "title": label, "depth": max(1, depth), "ancestors": ancestors})
        if node.tag == "li" and label_node and label_node.tag == "a":
            label = _simple(_node_text(label_node))
            for child in node.children:
                parents = [*ancestors, label] if (
                    label and isinstance(child, _Node) and child.tag in {"ol", "ul"}
                ) else ancestors
                visit(child, depth, parents)
        else:
            for child in node.children:
                visit(child, depth, ancestors)

    for nav in selected:
        visit(nav, 0, [])
    return entries


def _navigation_ncx(root, source):
    navmap = _first(root, "navMap")
    if navmap is None:
        raise ValueError("Missing NCX navMap")
    result = []

    def visit(parent, depth, ancestors):
        for point in _children(parent, "navPoint"):
            label = _first(point, "navLabel")
            title = _simple("".join(label.itertext())) if label is not None else ""
            content = _first(point, "content")
            if content is not None and content.get("src") and title:
                result.append({"kind": "ncx", "source": source, "href": content.get("src"),
                               "title": title, "depth": depth, "ancestors": ancestors})
            visit(point, depth + 1, [*ancestors, title] if title else ancestors)

    visit(navmap, 1, [])
    return result


def _cover_bytes(raw):
    if len(raw) > _COVER_LIMIT:
        return None
    if raw.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a")):
        return raw
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return raw
    return None


def _epub(path, issues):
    with zipfile.ZipFile(path) as book:
        members = _archive_members(book)

        def read(name):
            if name not in members:
                raise ValueError(f"EPUB archive is missing {name}")
            return book.read(members[name])

        if "mimetype" in members and read("mimetype").strip() != b"application/epub+zip":
            raise ValueError("Incorrect EPUB archive media type")
        container = _xml(read("META-INF/container.xml"))
        package = next(
            (node.get("full-path") for node in container.iter()
             if _name(node) == "rootfile" and node.get("full-path")),
            None,
        )
        target = _reference("", package) if package else None
        if target is None:
            raise ValueError("EPUB container has no valid OPF path")
        package = target[0]
        opf = _xml(read(package))
        metadata = _first(opf, "metadata")
        manifest = _first(opf, "manifest")
        spine = _first(opf, "spine")
        if manifest is None or metadata is None:
            raise ValueError("EPUB package lacks metadata or manifest")

        def values(tag):
            return [_simple("".join(node.itertext())) for node in _children(metadata, tag)]

        title = next((value for value in values("title") if value), path.stem)
        author = ", ".join(filter(None, values("creator")))
        language = next((value for value in values("language") if value), "")
        items = {}
        for node in _children(manifest, "item"):
            item_id = node.get("id")
            href = node.get("href", "").strip()
            target = _reference(package, href) if href else None
            if not item_id or not target or target[1] or item_id in items:
                _issue(issues, "unresolved_manifest_item", id=item_id or "", source=package)
                continue
            items[item_id] = (
                target[0], node.get("media-type", ""), set(node.get("properties", "").split()),
            )
        order, seen, original_spine = [], set(), []
        for node in _children(spine, "itemref") if spine is not None else ():
            item_id = node.get("idref", "")
            linear = node.get("linear", "").casefold() != "no"
            original_spine.append({"id": item_id, "linear": linear})
            if item_id not in items:
                _issue(issues, "unresolved_spine_document", id=item_id)
                continue
            filename, media, _ = items[item_id]
            if filename in seen:
                _issue(issues, "duplicate_spine_reference", id=item_id, source=filename)
                continue
            seen.add(filename)
            if media in _NARRATABLE:
                order.append((item_id, linear, "spine"))
            else:
                _issue(issues, "unsupported_spine_media", source=filename, media_type=media)
        if not order:
            _issue(issues, "missing_spine_order", source=package)
        for item_id, (filename, media, props) in items.items():
            if media in _NARRATABLE and filename not in seen:
                seen.add(filename)
                order.append((item_id, False, "manifest"))

        fallback_cover_id = next(
            (node.get("content") for node in _children(metadata, "meta") if node.get("name") == "cover"),
            None,
        )
        cover_id = next((key for key, item in items.items() if "cover-image" in item[2]), fallback_cover_id)
        cover = None
        if cover_id:
            try:
                cover = _cover_bytes(read(items[cover_id][0]))
            except (KeyError, ValueError):
                pass
            if cover is None:
                _issue(issues, "missing_or_unsupported_cover", id=cover_id)

        nav, documents, reading_order = [], [], []
        ncx_id = spine.get("toc") if spine is not None else None
        for item_id, (filename, media, props) in items.items():
            if media == "application/x-dtbncx+xml" or item_id == ncx_id:
                try:
                    nav.extend(_navigation_ncx(_xml(read(filename)), filename))
                except (ValueError, ET.ParseError, RecursionError):
                    _issue(issues, "malformed_ncx", source=filename)
        for item_id, linear, order_type in order:
            filename, media, props = items[item_id]
            reading_order.append({"source": filename, "id": item_id, "linear": linear, "order": order_type})
            try:
                root = _html(read(filename))
                if "nav" in props:
                    nav.extend(_navigation_html(root, filename, issues))
                document = _extract_xhtml(root, filename, linear, "nav" in props, issues)
            except (ValueError, UnicodeError, RecursionError):
                _issue(issues, "malformed_nav_document" if "nav" in props else "unreadable_document",
                       source=filename)
                continue
            _strip_editorial(document)
            documents.append(document)
        first = next((doc for doc in documents if doc.linear and doc.headings), None)
        if first:
            _exclude_repeated_title_page(first, title, author)
        if not nav:
            _issue(issues, "no_usable_navigation")
        structure = {"package": package, "original_spine": original_spine, "reading_order": reading_order}
        return title, author, language, cover, documents, nav, structure


def _heading_lines(text, *, prose=True):
    return [
        (match.start(), line, 1)
        for match in re.finditer(r"[^\n\f]+", text)
        if (line := match[0].strip()) and len(line) <= 180 and (
            _EXPLICIT.match(line) or _NUMBERED_HEADING.fullmatch(line) or prose and _PROSE_SECTION.match(line)
        )
    ]


def _tool(command):
    candidate = shutil.which(command)
    if candidate is None:
        raise ValueError(f"PDF ingestion requires the local Poppler {command} tool")
    return candidate


def _poppler(command, args, limit=64 * 1024**2, timeout=180):
    # Keep tool output off the process heap until its size has been checked.
    with tempfile.TemporaryFile() as output:
        subprocess.run(
            [_tool(command), *args], stdout=output, stderr=subprocess.DEVNULL,
            check=True, timeout=timeout,
        )
        if output.tell() > limit:
            raise ValueError(f"PDF {command} output exceeds extraction limits")
        output.seek(0)
        return output.read()


def _pdf_outline(source, issues):
    try:
        display = _xml(_poppler("pdftohtml", ["-xml", "-stdout", "-i", "-enc", "UTF-8", source]))
    except (ValueError, ET.ParseError, OSError, subprocess.SubprocessError):
        _issue(issues, "pdf_outline_unavailable")
        return []
    outline = _first(display, "outline")
    entries = []

    def visit(node, depth, ancestors):
        recent = ""
        for element in node:
            if _name(element) == "item":
                title = _simple("".join(element.itertext()))
                page = element.get("page", "")
                if title and page.isascii() and page.isdigit():
                    entries.append({"kind": "pdf-outline", "page": int(page), "title": title,
                                    "depth": depth, "ancestors": ancestors})
                    recent = title
            elif _name(element) == "outline":
                visit(element, depth + 1, [*ancestors, recent] if recent else ancestors)

    if outline is not None:
        visit(outline, 1, [])
    return entries


def _pdf_headings(text):
    """Use physical line position as a witness independent of a numbering pattern."""
    lines = list(re.finditer(r"[^\n]*\S[^\n]*", text))
    headings = []
    for index, match in enumerate(lines):
        line = match[0].strip()
        if len(line) > 100 or not (_EXPLICIT.match(line) or _NUMBERED_HEADING.fullmatch(line)
                                   or _PROSE_SECTION.match(line)):
            continue
        indent = len(match[0]) - len(match[0].lstrip())
        previous = lines[index - 1] if index else None
        following = lines[index + 1] if index + 1 < len(lines) else None
        blank_before = previous is None or text[previous.end():match.start()].count("\n") > 1
        blank_after = following is None or text[match.end():following.start()].count("\n") > 1
        centered = indent >= 8 and (following is None or len(following[0]) - len(following[0].lstrip()) + 6 < indent)
        if (blank_before and blank_after) or (centered and (index == 0 or blank_before)):
            # Lone page numbers can be isolated too. Require a following line for bare numbers.
            if following is None and _NUMBERED_HEADING.fullmatch(line):
                continue
            headings.append((match.start(), line, 1))
    return headings


def _pdf_page(text, page, order_text, issues, layout_text):
    layout_lines = layout_text.splitlines()
    has_columns = sum(bool(re.search(r"\S[ \t]{4,}\S", line.strip())) for line in layout_lines) >= 3
    if has_columns:
        # Reading-order mode preserves column order. Switch only with a
        # witness that exactly the same non-whitespace tokens were recovered.
        if Counter(layout_text.split()) == Counter(order_text.split()):
            text = order_text
            _issue(issues, "pdf_multicolumn_reflow", page=page)
        else:
            _issue(issues, "pdf_reading_order_ambiguous", page=page)
    document = _Document(f"page:{page}", text, page=page)
    document.headings = _pdf_headings(text)
    return document


def _pdf_margins(documents, issues):
    first, last = defaultdict(list), defaultdict(list)
    for document in documents:
        lines = [match for match in re.finditer(r"[^\n]+", document.text) if match[0].strip()]
        if len(lines) < 3 or document.rejected:
            continue
        for match, edges in ((lines[0], first), (lines[-1], last)):
            value = match[0].strip()
            if (len(value) <= 90 and not _EXPLICIT.match(value) and not _PROSE_SECTION.match(value)
                    and not _NUMBERED_HEADING.fullmatch(value)):
                edges[_key(value)].append((document, match))
        bottom = lines[-1]
        value = bottom[0].strip()
        if _PAGE_NUMBER.fullmatch(value) and re.search(r"[0-9]", value):
            document.rejected.append((bottom.start(), bottom.end(), "printed_page_number"))
    for edges in (first, last):
        for occurrences in edges.values():
            if len(occurrences) < 3 or len(occurrences) * 2 < len(documents):
                continue
            for document, match in occurrences:
                if not any(start <= match.start() < end for start, end, _ in document.rejected):
                    document.rejected.append((match.start(), match.end(), "repeated_pdf_margin"))
    removed = sum(len(doc.rejected) for doc in documents)
    if removed:
        _issue(issues, "pdf_editorial_spans_classified", count=removed)


def _recover_image_pages(documents, source, language, issues):
    missing = [document for document in documents if not document.text.strip()]
    if not missing:
        return
    # Render only pages that Poppler could not read. A small grayscale
    # preview distinguishes genuinely blank pages from potential scans.
    uninspected = [document.page for document in missing[24:]]
    tesseract = shutil.which("tesseract")
    languages = set()
    for document in missing[:24]:
        page = str(document.page)
        args = ["-f", page, "-l", page]
        try:
            proxy = _poppler("pdftoppm", [*args, "-scale-to", "180", "-gray", source], 200_000, 20)
        except (ValueError, OSError, subprocess.SubprocessError):
            uninspected.append(document.page)
            continue
        pixels = proxy.split(b"\n", 3)[-1]
        if proxy.startswith(b"P5\n") and pixels and min(pixels) >= 245:
            document.extraction_method = "blank_raster_page"
            _issue(issues, "pdf_blank_page", page=document.page)
            continue
        if not tesseract:
            uninspected.append(document.page)
            continue
        try:
            if not languages:
                listing = subprocess.run(
                    [tesseract, "--list-langs"], check=True, capture_output=True, timeout=5,
                ).stdout.decode("utf-8")
                languages = set(listing.splitlines()[1:])
            tag = language.casefold().split("-", 1)[0]
            choices = {"it": ["ita"], "en": ["eng"]}.get(tag, ["eng", "ita"])
            installed = [choice for choice in choices if choice in languages]
            if not installed:
                uninspected.append(document.page)
                continue
            image = _poppler("pdftoppm", [*args, "-scale-to", "2400", "-png", source], _COVER_LIMIT, 30)
            result = subprocess.run(
                [tesseract, "stdin", "stdout", "-l", "+".join(installed)],
                input=image, capture_output=True, check=True, timeout=45,
            )
            text = result.stdout.decode("utf-8").replace("\f", "")
        except (OSError, UnicodeError, ValueError, subprocess.SubprocessError):
            uninspected.append(document.page)
            continue
        if text.strip():
            document.text = text
            document.headings = _pdf_headings(text)
            document.extraction_method = "ocr"
            _issue(issues, "pdf_ocr_unconfirmed", page=document.page, languages=installed)
        else:
            uninspected.append(document.page)
    if uninspected:
        _issue(issues, "pdf_pages_without_text", pages=uninspected,
               detail="Visually nonblank or uninspected pages remain unreadable")


def _pdf_title_matter(documents, navigation, title, author, issues):
    """Exclude credit-only pages with metadata or duplicate layout witnesses."""
    title_key, author_key = _key(title), _key(author)
    if not title_key:
        return False
    title_words = set(title_key.split())
    outline_titles = {entry["page"] for entry in navigation if _key(entry["title"]) == title_key}
    first = documents[0]
    cover_lines = set()
    for document in documents:
        if document.rejected:
            continue
        lines = [_key(line) for line in document.text.splitlines() if _key(line)]
        if not lines or len(lines) > 4 or any(len(line.split()) > 8 for line in lines):
            continue
        exact_title = title_key in lines
        author_witness = author_key and any(author_key in line for line in lines)
        ocr_title_witness = document is first and document.extraction_method == "ocr" and author_witness and (
            len(title_words) >= 3 and
            any(len(title_words & set(line.split())) >= len(title_words) - 1 for line in lines)
        )
        if (document is first and (exact_title or ocr_title_witness)) or (
            document is not first and exact_title and document.page in outline_titles and
            (lines == [title_key] or author_witness)
        ):
            document.reject_all("pdf_title_page")
            if document is first:
                cover_lines = set(lines)
        elif document.page == 2 and cover_lines and author_witness and set(lines) <= cover_lines:
            document.reject_all("repeated_title_page")
        if document.rejected:
            _issue(issues, "pdf_title_matter_classified", page=document.page, reason=document.rejected[0][2])
    return bool(cover_lines)


def _pdf(path, issues):
    source = str(path.resolve())
    try:
        info = _poppler("pdfinfo", [source], timeout=30).decode("utf-8", "replace")
        display = _poppler("pdftotext", ["-layout", "-enc", "UTF-8", source, "-"]).decode("utf-8")
        order = _poppler("pdftotext", ["-enc", "UTF-8", source, "-"]).decode("utf-8")
    except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
        raise ValueError("PDF text extraction failed") from exc
    metadata = dict((key.strip(), value.strip()) for key, value in re.findall(r"^([^:\n]+):([^\n]*)$", info, re.M))
    title = metadata.get("Title") or path.stem
    author = metadata.get("Author", "")
    language = metadata.get("Language", "")

    def pages(value):
        return value.removesuffix("\f").split("\f")

    images, plain = pages(display), pages(order)
    if len(plain) != len(images):
        _issue(issues, "pdf_page_counts_disagree", layout_pages=len(images), reading_order_pages=len(plain))
    page_count = int(metadata.get("Pages", len(images)))
    if page_count != len(images):
        _issue(issues, "pdf_page_count_mismatch", metadata_pages=page_count, extracted_pages=len(images))
    documents = [
        _pdf_page(value, index, plain[index - 1] if index <= len(plain) else "", issues, value)
        for index, value in enumerate(images, 1)
    ]
    _recover_image_pages(documents, source, language, issues)
    for document in documents:
        _strip_editorial(document)
    navigation = _pdf_outline(source, issues)
    cover = None
    if metadata.get("Title") and _pdf_title_matter(documents, navigation, title, author, issues):
        try:
            cover = _cover_bytes(_poppler(
                "pdftoppm", ["-f", "1", "-l", "1", "-scale-to", "1200", "-png", source],
                _COVER_LIMIT, 30))
        except (ValueError, OSError, subprocess.SubprocessError):
            _issue(issues, "pdf_cover_preview_unavailable")
    _pdf_margins(documents, issues)
    structure = {"reading_order": [{"source": document.path, "page": document.page} for document in documents]}
    return title, author, language, cover, documents, navigation, structure


def _txt(path, issues):
    raw = path.read_bytes()
    try:
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw.decode("utf-16")
        else:
            text = raw.decode("utf-8-sig")
    except UnicodeError as exc:
        raise ValueError("TXT input must use UTF-8 or BOM-marked UTF-16") from exc
    if re.search(r"[\x00-\x08\x0b\x0e-\x1f\x7f]", text):
        raise ValueError("TXT input contains unsupported control characters")
    document = _Document(path.name, text)
    document.headings = _heading_lines(text)
    return path.stem, "", "", None, [document], [], {"reading_order": [{"source": document.path}]}


def _resolved_navigation(nav, documents, issues):
    by_path = {document.path: (index, document) for index, document in enumerate(documents)}
    candidates = defaultdict(list)
    # Highlight discrepancies without letting navigation reorder source content.
    previous = {}
    seen = set()
    for entry in nav:
        if entry["kind"] == "pdf-outline":
            target = f"page:{entry['page']}", ""
        else:
            target = _reference(entry["source"], entry["href"])
        if not target or target[0] not in by_path:
            entry["resolution"] = "missing_document"
            _issue(issues, "unresolved_navigation_target", **entry)
            continue
        filename, anchor = target
        index, document = by_path[filename]
        if anchor and anchor not in document.anchors:
            entry["resolution"] = "missing_anchor"
            _issue(issues, "broken_navigation_anchor", **entry)
            continue
        start = document.anchors[anchor] if anchor else 0
        if entry["kind"] == "pdf-outline":
            matches = [
                line.start() for line in re.finditer(r"[^\n]+", document.text)
                if _key(line[0]) == _key(entry["title"])
                and not any(left <= line.start() < right for left, right, _ in document.rejected)
            ]
            if len(matches) == 1:
                start = matches[0]
            elif entry["depth"] > 1:
                entry["resolution"] = "outline_heading_unconfirmed"
                _issue(issues, "unconfirmed_nested_pdf_outline", **entry)
                continue
        location = index, start
        entry.update(target=filename, offset=start, resolution="resolved")
        kind = entry["kind"]
        if kind in previous and location < previous[kind]:
            _issue(issues, "navigation_out_of_reading_order", kind=kind, target=filename, offset=start)
        previous[kind] = location
        if any(left <= start < right for left, right, _ in document.rejected):
            entry["resolution"] = "excluded_target"
            continue
        identity = kind, location, _key(entry["title"])
        if identity in seen:
            entry["resolution"] = "duplicate"
            _issue(issues, "duplicate_navigation_entry", **entry)
            continue
        seen.add(identity)
        candidates[filename].append((start, entry["title"], kind, entry["depth"]))
    return candidates


def _has_words(text):
    return bool(re.search(r"\w", text))


def _chapter_boundaries(document, markers, issues, is_epub):
    priorities = {"epub-nav": 5, "ncx": 4, "pdf-outline": 5, "heading": 3}
    headings = [
        (offset, title, level) for offset, title, level in document.headings
        if not any(left <= offset < right for left, right, _ in document.rejected)
    ]
    text = document.text
    if is_epub and not document.headings:
        headings = [(offset, title, level) for offset, title, level in _heading_lines(text, prose=False)
                    if not any(left <= offset < right for left, right, _ in document.rejected)]
    distinct = sorted(set(offset for offset, _, _ in headings) | {len(text)})
    ends = dict(zip(distinct, distinct[1:]))
    upper = min((level for _, _, level in headings), default=0)
    candidates = []
    for offset, title, kind, depth in markers:
        # Ancestor/file-level entries and the opening heading often address
        # the same position through different anchors. Normalize only
        # whitespace-equivalent ranges, retaining the source in the ledger.
        if not text[:offset].strip():
            offset = 0
        candidates.append((offset, title, kind, depth))
    for offset, title, level in headings:
        body = text[offset:ends.get(offset, len(text))].lstrip()
        substantive = _has_words(body[len(title.strip()):])
        explicit = _EXPLICIT.match(title)
        numbered = _NUMBERED_HEADING.fullmatch(title)
        structural_heading = (is_epub and bool(document.headings)) or document.page is not None
        unambiguous_heading = is_epub and level == upper and level <= 2 and not markers
        prose_section = bool(_PROSE_SECTION.match(title))
        if (substantive and (explicit or numbered or unambiguous_heading or prose_section)) or (
            structural_heading and (explicit or numbered)
        ):
            candidates.append((offset if text[:offset].strip() else 0, title, "heading", level))

    canonical = {}
    for offset, title, reason, depth in sorted(candidates, key=lambda x: (x[0], -priorities[x[2]], x[3])):
        if offset in canonical:
            known = canonical[offset]
            if _key(title) != _key(known[0]) and reason != "heading" and known[1] != "heading":
                _issue(issues, "competing_navigation_labels", source=document.path, offset=offset,
                       selected=known[0], alternate=title)
            continue
        if canonical:
            previous = next(reversed(canonical))
            bridge = text[previous:offset]
            if not bridge.strip() or (
                reason != "heading" and _key(bridge) == _key(canonical[previous][0])
                and _key(title) == _key(canonical[previous][0])
            ):
                continue
        canonical[offset] = title, reason, depth
        if reason == "heading" and document.page is not None:
            _issue(issues, "pdf_boundary_recovered_from_layout", page=document.page, offset=offset)
    return canonical


def _reconcile(title, language, documents, nav, structure, issues, format_name):
    navigation = _resolved_navigation(nav, documents, issues)
    chapters, ledger, current = [], [], None
    pending = []

    def open_chapter(label, reason, depth):
        chapter = {
            "title": label, "boundary_reason": reason, "depth": depth,
            "confidence": {"epub-nav": 0.99, "ncx": 0.95, "pdf-outline": 0.90,
                           "heading": 0.80, "retained_auxiliary": 0.55, "fallback": 0.55}[reason],
            "parts": [], "source_spans": [], "characters": 0,
        }
        chapters.append(chapter)
        return chapter

    def append(document, left, right, chapter):
        if not chapter["source_spans"]:
            chapter["section_id"] = "section-" + _digest(f"{document.path}#{left}")[:20]
        previous = chapter["source_spans"][-1] if chapter["source_spans"] else None
        if previous and (previous["source"] != document.path or previous["end"] != left):
            chapter["parts"].append("\n\n")
            chapter["characters"] += 2
        value = document.text[left:right]
        start_char = chapter["characters"]
        chapter["parts"].append(value)
        chapter["characters"] += len(value)
        span = {
            "source": document.path, "page": document.page, "start": left, "end": right,
            "section_start": start_char, "section_end": chapter["characters"],
            "word_count": len(_WORD.findall(value)), "status": "included", "section_id": chapter["section_id"],
        }
        chapter["source_spans"].append(span)
        ledger.append(span)

    for document in documents:
        boundaries = _chapter_boundaries(document, navigation.get(document.path, []), issues, format_name == "epub")
        rejected = sorted(document.rejected)
        starts = sorted(set(boundaries) | {0, len(document.text)} |
                        {x for left, right, _ in rejected for x in (left, right)})
        exclusions = iter(rejected)
        active = next(exclusions, None)
        if not document.text:
            _issue(issues, "empty_source_document", source=document.path)
        for left, right in zip(starts, starts[1:]):
            while active and active[1] <= left:
                active = next(exclusions, None)
            value = document.text[left:right]
            if active and active[0] <= left:
                ledger.append({"source": document.path, "page": document.page, "start": left, "end": right,
                               "word_count": len(_WORD.findall(value)), "status": "excluded", "reason": active[2],
                               "confidence": 0.95})
                continue
            if left in boundaries:
                pending = list(boundaries[left])
            if not value.strip() and current is None:
                ledger.append({"source": document.path, "page": document.page, "start": left, "end": right,
                               "word_count": 0, "status": "excluded", "reason": "structural_whitespace",
                               "confidence": 1.0})
                continue
            if value.strip() and (pending or current is None or (
                not document.linear and left == 0 and not pending and
                current["source_spans"][-1]["source"] != document.path
            )):
                default = title if not chapters else (
                    f"Capitolo {len(chapters) + 1}" if language.casefold().startswith("it")
                    else f"Chapter {len(chapters) + 1}"
                )
                label, reason, depth = pending or [
                    default, "retained_auxiliary" if not document.linear else "fallback", 1,
                ]
                duplicate_heading = (
                    left == 0 and current is not None and reason == "heading"
                    and _key(label) == _key(current["title"]) and document.linear
                    and current["source_spans"][-1]["source"] != document.path
                )
                if duplicate_heading:
                    _issue(issues, "retained_repeated_heading_in_continuation", source=document.path)
                else:
                    current = open_chapter(label, reason, depth)
                pending = []
            if current is None:
                raise RuntimeError("Missing chapter for an accepted source span")
            append(document, left, right, current)
        if pending:
            _issue(issues, "empty_chapter_boundary", source=document.path, title=pending[0])
            pending = []

    expected = {document.path: 0 for document in documents}
    for span in ledger:
        if expected[span["source"]] != span["start"]:
            raise RuntimeError("Extraction ledger contains a gap or overlap")
        expected[span["source"]] = span["end"]
    if any(expected[document.path] != len(document.text) for document in documents):
        raise RuntimeError("Extraction ledger does not account for all characters")
    sections = []
    for chapter in chapters:
        raw = "".join(chapter.pop("parts"))
        chapter["sha256"] = _digest(raw)
        chapter["word_count"] = len(_WORD.findall(raw))
        sections.append((chapter["section_id"], chapter["title"], raw))
    if not sections or not any(_has_words(raw) for _, _, raw in sections):
        raise ValueError("The source contains no readable text; image-only PDFs require OCR")
    from studio98.chapter_intelligence import (
        SELECTION_PROFILES, apply_intelligent_merging, classify_and_score_chapters,
    )
    doc_signals = {
        doc.path: {"link_chars": doc.link_chars, "semantic_tokens": sorted(doc.semantic_tokens)}
        for doc in documents
    }
    classify_and_score_chapters(sections, chapters, language=language, document_signals=doc_signals)
    sections, chapters = apply_intelligent_merging(sections, chapters, language=language)
    classify_and_score_chapters(sections, chapters, language=language, document_signals=doc_signals)
    selection_profiles = {
        name: {
            "exclude": [idx for idx, ch in enumerate(chapters, 1) if ch["semantic_class"] not in allowed],
            "included_count": sum(1 for ch in chapters if ch["semantic_class"] in allowed),
            "included_words": sum(ch["word_count"] for ch in chapters if ch["semantic_class"] in allowed),
        }
        for name, allowed in SELECTION_PROFILES.items()
    }
    content_risks = {
        "unresolved_spine_document", "unreadable_document", "unsupported_spine_media",
        "pdf_pages_without_text", "pdf_page_counts_disagree", "pdf_page_count_mismatch",
        "pdf_reading_order_ambiguous", "pdf_ocr_unconfirmed",
    }
    editorial_pages = {document.page for document in documents
                       if document.rejected == [(0, len(document.text), "pdf_title_page")]
                       or document.rejected == [(0, len(document.text), "repeated_title_page")]}
    for issue in issues:
        if issue["code"] == "pdf_ocr_unconfirmed" and issue["page"] in editorial_pages:
            issue["code"] = "pdf_ocr_editorial_only"
    complete = not any(issue["code"] in content_risks for issue in issues)
    analysis = {
        "schema_version": ANALYSIS_REVISION, "format": format_name, "completeness_verified": complete,
        "manual_review_required": not complete, "anomalies": issues, "navigation": nav,
        "chapters": chapters, "selection_profiles": selection_profiles,
        "source_spans": ledger, "offset_unit": "extracted_unicode_codepoints",
        "sources": [
            {"source": document.path, "characters": len(document.text), "page": document.page,
             "sha256": _digest(document.text), "linear": document.linear,
             "extraction_method": document.extraction_method}
            for document in documents
        ],
        "numbered_chapter_count": sum(bool(
            (_CHAPTER_LABEL.match(chapter["title"]) and _EXPLICIT.match(chapter["title"]))
            or _NUMBERED_HEADING.fullmatch(chapter["title"])
        ) for chapter in chapters),
        "included_words": sum(chapter["word_count"] for chapter in chapters),
        "excluded_words": sum(span["word_count"] for span in ledger if span["status"] == "excluded"),
        **structure,
    }
    return sections, analysis


def ingest(path: Path) -> dict:
    """Extract a supported book and report source accounting in reading order."""
    started = monotonic()
    path = Path(path)
    format_name = path.suffix.casefold().removeprefix(".")
    parser = {"epub": _epub, "pdf": _pdf, "txt": _txt}.get(format_name)
    if parser is None or not path.is_file() or path.is_symlink():
        raise ValueError("Expected a regular EPUB, PDF, or TXT file")
    if path.stat().st_size > _ARCHIVE_LIMIT:
        raise ValueError("Book exceeds the source size limit")
    with path.open("rb") as source:
        header = source.read(1024)
        if format_name == "pdf" and b"%PDF-" not in header:
            raise ValueError("Incorrect PDF file signature")
        source.seek(0)
        source_checksum = hashlib.file_digest(source, "sha256").hexdigest()
    issues = []
    try:
        title, author, language, cover, documents, nav, structure = parser(path, issues)
    except (ET.ParseError, zipfile.BadZipFile, NotImplementedError) as exc:
        raise ValueError(f"Malformed {format_name.upper()} source container") from exc
    extracted_at = monotonic()
    sections, analysis = _reconcile(title, language, documents, nav, structure, issues, format_name)
    return {
        "format": format_name, "title": title, "author": author, "language": language,
        "source_sha256": source_checksum, "cover": cover, "sections": sections, "analysis": analysis,
        "extractionSeconds": extracted_at - started, "chapterAnalysisSeconds": monotonic() - extracted_at,
    }
