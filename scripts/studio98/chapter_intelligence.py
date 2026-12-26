"""Adaptive semantic chapter classification, multi-signal scoring, and lossless merging."""
import hashlib
import re
from statistics import median


SEMANTIC_CLASSES = (
    "main_work",
    "introduction",
    "prologue_epilogue",
    "subsection",
    "short_intentional",
    "notes_appendix",
    "bibliography",
    "biography_editorial",
    "index_navigation",
    "frontmatter_copyright",
    "typographic_separator",
)

SELECTION_PROFILES = {
    "recommended": frozenset({
        "main_work", "introduction", "prologue_epilogue", "subsection", "short_intentional",
    }),
    "main_work_only": frozenset({
        "main_work", "subsection", "short_intentional",
    }),
    "complete": frozenset({
        "main_work", "introduction", "prologue_epilogue", "subsection",
        "short_intentional", "notes_appendix", "bibliography", "biography_editorial",
    }),
}

_NUMBERED = re.compile(
    r"^(?:capitolo|chapter|parte|part|libro|book|sezione|section|atto|act|canto|lezione|"
    r"[ivxlcdm]+|\d{1,3})(?:$|\s*[:.\-–—])",
    re.I,
)
_INTRO_TITLE = re.compile(
    r"^(?:introduzione|introduction|prefazione|preface|presentazione|premessa|foreword|avvertenza|nota dell['’]autore)(?:$|\s*[:.\-–—])",
    re.I,
)
_PROLOGUE_EPILOGUE_TITLE = re.compile(
    r"^(?:prologo|prologue|epilogo|epilogue|congedo|postfazione|afterword)(?:$|\s*[:.\-–—])",
    re.I,
)
_NOTES_TITLE = re.compile(
    r"^(?:note|notes|appendice|appendix|glossario|glossary|ringraziamenti|acknowledg[e]?ments)(?:$|\s*[:.\-–—])",
    re.I,
)
_BIBLIO_TITLE = re.compile(
    r"^(?:(?:nota\s+)?bibliografi[ac]|bibliography|riferimenti|references|opere citate|fonti)(?:$|\s*[:.\-–—])",
    re.I,
)
_BIO_EDITORIAL_TITLE = re.compile(
    r"^(?:l['’]autore|il libro|biografia|biography|about the author|cronologia|chronology|colophon|nota biografica|vita)(?:$|\s*[:.\-–—])",
    re.I,
)
_INDEX_TITLE = re.compile(
    r"^(?:indice|sommario|table of contents|contents|index)(?:$|\s*[:.\-–—])",
    re.I,
)
_FRONTMATTER_TITLE = re.compile(
    r"^(?:frontespizio|frontispiece|title\s*page|copertina|cover|copyright|dedica|dedication|occhiello)(?:$|\s*[:.\-–—])",
    re.I,
)
_COPYRIGHT_BODY = re.compile(
    r"\b(?:copyright|©|isbn|tutti i diritti riservati|all rights reserved|prima edizione|first edition|stampato)\b",
    re.I,
)
_BIBLIO_BODY = re.compile(
    r"(?:\bpp?\.\s*\d+|\bvol\.\s*\d+|\btrad\.\s*it\.|\b(?:18|19|20)\d{2}\b)",
    re.I,
)
_URL_OR_LEADER = re.compile(r"(?:https?://|www\.|\.{4,})")


def _poetry_score(raw):
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if len(lines) < 3:
        return 0.0
    short_lines = sum(1 for line in lines if len(line) <= 68 and not line.endswith((".", "!", "?")))
    avg_len = sum(len(line) for line in lines) / len(lines)
    if avg_len <= 58 and short_lines / len(lines) >= 0.45:
        return 0.85
    return 0.0


def _source_path_cues(chapter):
    spans = chapter.get("source_spans") or []
    sources = " ".join(str(span.get("source", "")) for span in spans).casefold()
    return sources


def _lexical_density(raw):
    non_ws = re.sub(r"\s+", "", raw)
    if not non_ws:
        return 0.0
    alpha = sum(1 for ch in non_ws if ch.isalpha())
    return alpha / len(non_ws)


def classify_and_score_chapters(sections, chapters, *, language="it", document_signals=None):
    """Assign semantic class, semantic confidence, signals, and profile defaults."""
    if not chapters:
        return chapters
    doc_sig = document_signals or {}
    word_counts = sorted(ch.get("word_count", 0) for ch in chapters)
    nonzero_counts = [w for w in word_counts if w > 0]
    med_words = median(nonzero_counts) if nonzero_counts else 1
    p25_words = nonzero_counts[max(0, len(nonzero_counts) // 4)] if nonzero_counts else 1
    total = len(chapters)

    # First pass: compute raw features and class scores for every chapter.
    enriched = []
    for idx, (sec, ch) in enumerate(zip(sections, chapters)):
        _, title, raw = sec
        words = ch.get("word_count", 0)
        chars = max(1, len(raw.strip()))
        pos = idx / max(1, total - 1)
        depth = ch.get("depth", 1)
        reason = ch.get("boundary_reason", "fallback")
        boundary_conf = float(ch.get("confidence", 0.55))
        src_path = _source_path_cues(ch)
        lex_density = _lexical_density(raw)
        poetry = _poetry_score(raw)
        rel_len = words / max(1.0, med_words)

        link_chars = 0
        sem_tokens = set()
        for span in ch.get("source_spans") or []:
            info = doc_sig.get(span.get("source"))
            if info:
                link_chars += info.get("link_chars", 0)
                sem_tokens |= set(info.get("semantic_tokens", ()))
        link_ratio = min(1.0, (link_chars + sum(len(m.group(0)) for m in _URL_OR_LEADER.finditer(raw))) / chars)

        scores = {cls: 0.0 for cls in SEMANTIC_CLASSES}
        reasons = {}

        if words == 0 or not re.search(r"[^\W_]", raw, re.UNICODE):
            scores["typographic_separator"] += 3.0
            reasons["typographic_separator"] = "Non-lexical typographic separator"

        # 1. Index / navigation
        if _INDEX_TITLE.match(title) or "toc" in src_path or "toc" in sem_tokens or "doc-toc" in sem_tokens:
            scores["index_navigation"] += 3.2
            reasons["index_navigation"] = "Navigational index / table of contents"
        if link_ratio >= 0.30 and rel_len < 0.45:
            scores["index_navigation"] += 1.6
            reasons.setdefault("index_navigation", "High link-to-text navigational density")
        if words <= 5 and _INDEX_TITLE.match(title):
            scores["index_navigation"] += 1.5

        # 2. Frontmatter / copyright
        if (_FRONTMATTER_TITLE.match(title) or any(k in src_path for k in ("frontispiece", "titlepage", "copyright", "cover", "dedica"))
                or bool(sem_tokens & {"titlepage", "cover", "copyright-page", "dedication"})):
            scores["frontmatter_copyright"] += 3.2
            reasons["frontmatter_copyright"] = "Frontmatter / title page / copyright"
        if _COPYRIGHT_BODY.search(raw) and pos <= 0.25 and rel_len < 0.6:
            scores["frontmatter_copyright"] += 1.8
            reasons.setdefault("frontmatter_copyright", "Copyright or edition notice")

        # 3. Biography / editorial matter
        if _BIO_EDITORIAL_TITLE.match(title) or any(k in src_path for k in ("autore", "author", "libro", "cronolog", "chronolog", "biograf", "colophon")):
            scores["biography_editorial"] += 3.2
            reasons["biography_editorial"] = "Editorial blurb, biography, or chronology"
        if (pos <= 0.25 or pos >= 0.80) and rel_len < 0.35 and not _NUMBERED.match(title):
            scores["biography_editorial"] += 0.6

        # 4. Bibliography
        if _BIBLIO_TITLE.match(title) or "biblio" in src_path or bool(sem_tokens & {"bibliography", "doc-biblioentry"}):
            scores["bibliography"] += 3.2
            reasons["bibliography"] = "Bibliographic reference section"
        bib_hits = len(_BIBLIO_BODY.findall(raw))
        if words >= 20 and bib_hits >= max(3, words // 35):
            scores["bibliography"] += 1.7
            reasons.setdefault("bibliography", "High density of bibliographic citations")

        # 5. Notes / appendix
        if _NOTES_TITLE.match(title) or any(k in src_path for k in ("note", "appendi", "glossar", "acknowledg")) or bool(sem_tokens & {"appendix", "doc-appendix", "endnotes", "footnotes"}):
            scores["notes_appendix"] += 3.2
            reasons["notes_appendix"] = "Notes, appendix, or backmatter"

        # 6. Introduction / preface
        if _INTRO_TITLE.match(title) or any(k in src_path for k in ("intro", "prefa", "presentaz", "foreword")) or bool(sem_tokens & {"preface", "introduction", "foreword"}):
            scores["introduction"] += 3.2
            reasons["introduction"] = "Introduction or preface"

        # 7. Prologue / epilogue
        if _PROLOGUE_EPILOGUE_TITLE.match(title) or any(k in src_path for k in ("prolog", "epilog", "afterword")):
            scores["prologue_epilogue"] += 3.2
            reasons["prologue_epilogue"] = "Prologue, epilogue, or afterword"

        # 8. Poetry / short intentional content
        if poetry >= 0.7:
            scores["short_intentional"] += 2.2
            reasons["short_intentional"] = "Poetic or verse-structured section"
        elif 10 <= words <= max(60, int(p25_words)) and lex_density >= 0.70 and link_ratio < 0.15 and 0.10 <= pos <= 0.92:
            if _NUMBERED.match(title) or reason in {"epub-nav", "ncx", "pdf-outline"}:
                scores["short_intentional"] += 1.2
                reasons["short_intentional"] = "Intentional short chapter or literary fragment"

        # 9. Subsection vs Main work
        is_numbered = bool(_NUMBERED.match(title))
        if depth >= 2 and idx > 0 and not _BIO_EDITORIAL_TITLE.match(title) and not _INTRO_TITLE.match(title):
            prev_depth = chapters[idx - 1].get("depth", 1)
            if prev_depth < depth or (prev_depth == depth and idx > 0 and enriched[-1]["best_class"] in {"main_work", "subsection"}):
                scores["subsection"] += 1.6
                reasons["subsection"] = "Hierarchical subsection"

        # Main narrative baseline: lexical density, length relative to book median, central position
        main_score = 0.75
        if is_numbered:
            main_score += 1.3
        if rel_len >= 0.55:
            main_score += 1.1
        elif rel_len >= 0.30:
            main_score += 0.6
        if lex_density >= 0.72:
            main_score += 0.4
        if 0.12 <= pos <= 0.90:
            main_score += 0.35
        if link_ratio < 0.10:
            main_score += 0.25
        scores["main_work"] += main_score
        reasons["main_work"] = "Main narrative section"

        best_class = max(scores, key=lambda k: scores[k])
        sorted_vals = sorted(scores.values(), reverse=True)
        margin = sorted_vals[0] - (sorted_vals[1] if len(sorted_vals) > 1 else 0.0)
        semantic_conf = round(min(0.99, max(0.50, 0.58 + 0.18 * margin)), 2)

        enriched.append({
            "best_class": best_class,
            "semantic_conf": semantic_conf,
            "boundary_conf": boundary_conf,
            "reason": reasons.get(best_class, "Adaptive multi-signal classification"),
            "signals": {
                "position": round(pos, 2),
                "length_ratio": round(rel_len, 2),
                "lexical_density": round(lex_density, 2),
                "link_ratio": round(link_ratio, 2),
                "poetry_score": round(poetry, 2),
                "depth": depth,
            },
            "scores": scores,
        })

    # Second pass: continuity adjustment for short sections flanked by main_work,
    # and propagation of editorial/biblio/notes context within the same source document.
    doc_class = {}
    for idx, info in enumerate(enriched):
        spans = chapters[idx].get("source_spans") or []
        src = spans[0].get("source") if spans else None
        if src and info["best_class"] in {"biography_editorial", "bibliography", "notes_appendix"}:
            doc_class.setdefault(src, info["best_class"])

    for idx, info in enumerate(enriched):
        spans = chapters[idx].get("source_spans") or []
        src = spans[0].get("source") if spans else None
        if src and src in doc_class and info["best_class"] == "main_work" and not _NUMBERED.match(chapters[idx]["title"]):
            info["best_class"] = doc_class[src]
            info["reason"] = f"Continuation of {doc_class[src].replace('_', ' ')} section"
        prev_cls = enriched[idx - 1]["best_class"] if idx > 0 else None
        next_cls = enriched[idx + 1]["best_class"] if idx + 1 < len(enriched) else None
        if info["best_class"] == "biography_editorial" and prev_cls == "main_work" and next_cls == "main_work":
            if not _BIO_EDITORIAL_TITLE.match(chapters[idx]["title"]):
                info["best_class"] = "short_intentional"
                info["reason"] = "Short literary section continuous with main narrative"

    for ch, info in zip(chapters, enriched):
        cls = info["best_class"]
        ch["semantic_class"] = cls
        ch["semantic_confidence"] = info["semantic_conf"]
        ch["boundary_confidence"] = info["boundary_conf"]
        ch["decision_reason"] = info["reason"]
        ch["signals"] = info["signals"]
        ch["recommended_profiles"] = {
            name: (cls in allowed) for name, allowed in SELECTION_PROFILES.items()
        }
    return chapters


def apply_intelligent_merging(sections, chapters, *, language="it"):
    """Logically merge non-autonomous fragments into adjacent narrative sections losslessly."""
    if len(sections) <= 1:
        return sections, chapters

    word_counts = [ch.get("word_count", 0) for ch in chapters if ch.get("word_count", 0) > 0]
    med_words = median(word_counts) if word_counts else 1

    def is_mergeable_fragment(idx, ch):
        cls = ch.get("semantic_class")
        if cls == "typographic_separator":
            return True
        if (ch.get("boundary_reason") in {"fallback", "retained_auxiliary"}
                and cls in {"main_work", "subsection"}
                and ch.get("word_count", 0) <= max(8, int(0.03 * med_words))):
            return True
        return False

    merged_sections = []
    merged_chapters = []
    pending_prefix = []

    for idx, (sec, ch) in enumerate(zip(sections, chapters)):
        if is_mergeable_fragment(idx, ch):
            if merged_chapters:
                target_sec = merged_sections[-1]
                target_ch = merged_chapters[-1]
                _, _, frag_raw = sec
                _, target_title, target_raw = target_sec
                combined_raw = target_raw + ("\n\n" if target_raw and frag_raw else "") + frag_raw
                offset_shift = len(target_raw) + (2 if target_raw and frag_raw else 0)
                new_spans = list(target_ch.get("source_spans", []))
                for sp in ch.get("source_spans", []):
                    shifted = dict(sp)
                    shifted["section_start"] = sp["section_start"] + offset_shift
                    shifted["section_end"] = sp["section_end"] + offset_shift
                    shifted["section_id"] = target_ch["section_id"]
                    new_spans.append(shifted)
                target_ch["source_spans"] = new_spans
                target_ch["characters"] = len(combined_raw)
                target_ch["word_count"] = target_ch.get("word_count", 0) + ch.get("word_count", 0)
                target_ch["sha256"] = hashlib.sha256(combined_raw.encode("utf-8")).hexdigest()
                target_ch.setdefault("merged_from", []).append({
                    "section_id": ch["section_id"],
                    "title": ch["title"],
                    "word_count": ch.get("word_count", 0),
                    "reason": ch.get("decision_reason", "Non-autonomous fragment"),
                })
                merged_sections[-1] = (target_ch["section_id"], target_title, combined_raw)
            else:
                pending_prefix.append((sec, ch))
            continue

        cur_sec = sec
        cur_ch = dict(ch)
        if pending_prefix:
            prefix_raw = ""
            prefix_spans = []
            merged_meta = []
            for p_sec, p_ch in pending_prefix:
                _, _, p_raw = p_sec
                shift = len(prefix_raw)
                for sp in p_ch.get("source_spans", []):
                    shifted = dict(sp)
                    shifted["section_start"] = sp["section_start"] + shift
                    shifted["section_end"] = sp["section_end"] + shift
                    shifted["section_id"] = cur_ch["section_id"]
                    prefix_spans.append(shifted)
                prefix_raw += p_raw + ("\n\n" if p_raw else "")
                merged_meta.append({
                    "section_id": p_ch["section_id"],
                    "title": p_ch["title"],
                    "word_count": p_ch.get("word_count", 0),
                    "reason": p_ch.get("decision_reason", "Leading fragment"),
                })
            _, c_title, c_raw = cur_sec
            shift = len(prefix_raw)
            for sp in cur_ch.get("source_spans", []):
                shifted = dict(sp)
                shifted["section_start"] = sp["section_start"] + shift
                shifted["section_end"] = sp["section_end"] + shift
                prefix_spans.append(shifted)
            combined_raw = prefix_raw + c_raw
            cur_ch["source_spans"] = prefix_spans
            cur_ch["characters"] = len(combined_raw)
            cur_ch["word_count"] = cur_ch.get("word_count", 0) + sum(m["word_count"] for m in merged_meta)
            cur_ch["sha256"] = hashlib.sha256(combined_raw.encode("utf-8")).hexdigest()
            cur_ch["merged_from"] = merged_meta + cur_ch.get("merged_from", [])
            cur_sec = (cur_ch["section_id"], c_title, combined_raw)
            pending_prefix = []

        merged_sections.append(cur_sec)
        merged_chapters.append(cur_ch)

    if pending_prefix:
        # All sections were fragments; preserve them untouched so no content is lost.
        return sections, chapters
    return merged_sections, merged_chapters
