"""Deterministic, verifiable text normalization for Italian and English narration."""
import re

from studio98.text import lexical_projection


def _expand_page_range(start_str, end_str):
    if len(end_str) < len(start_str) and int(end_str) < int(start_str):
        prefix = start_str[:len(start_str) - len(end_str)]
        candidate = prefix + end_str
        if int(candidate) > int(start_str):
            return candidate
    return end_str


def _it_pp_range(match):
    start_str, end_str = match.group(1), _expand_page_range(match.group(1), match.group(2))
    return f"pagine da {start_str} a {end_str}"


def _en_pp_range(match):
    start_str, end_str = match.group(1), _expand_page_range(match.group(1), match.group(2))
    return f"pages {start_str} to {end_str}"


def _it_elision_sapre(match):
    prefix = "Si" if match.group(0)[0].isupper() else "si"
    return f"{prefix} apre"


_RULES = {
    "it": [
        ("editorial_ellipsis", re.compile(r"\[\s*(?:\.\.\.|…)\s*\]"), lambda _: ""),
        ("editorial_par", re.compile(r"\[\s*[Pp]ar\.?\s+(\d+)\s*\]"), lambda m: f"Paragrafo {m.group(1)}"),
        ("bib_trad_it", re.compile(r"\btrad\.\s*it\.", re.IGNORECASE), lambda _: "traduzione italiana:"),
        ("bib_vol", re.compile(r"\bvol\.\s*(?=\d)", re.IGNORECASE), lambda _: "volume "),
        ("bib_num", re.compile(r"\bn\.\s*(?=\d)", re.IGNORECASE), lambda _: "numero "),
        ("bib_pp_range", re.compile(r"\bpp\.\s*(\d+)\s*[-–—]\s*(\d+)\b", re.IGNORECASE), _it_pp_range),
        ("bib_p_single", re.compile(r"\bp\.\s*(\d+)\b", re.IGNORECASE), lambda m: f"pagina {m.group(1)}"),
        ("bib_cfr", re.compile(r"\bcfr\.", re.IGNORECASE), lambda _: "confronta"),
        ("bib_cap", re.compile(r"\bcap\.\s*(?=\d)", re.IGNORECASE), lambda _: "capitolo "),
        ("bib_fig", re.compile(r"\bfig\.\s*(?=\d)", re.IGNORECASE), lambda _: "figura "),
        ("bib_art", re.compile(r"\bart\.\s*(?=\d)", re.IGNORECASE), lambda _: "articolo "),
        ("table_equals", re.compile(r"(?<=\S)\s*=\s*(?=\S)"), lambda _: " uguale "),
        ("elision_s_apre", re.compile(r"\bs[’']apre\b", re.IGNORECASE), _it_elision_sapre),
    ],
    "en": [
        ("editorial_ellipsis", re.compile(r"\[\s*(?:\.\.\.|…)\s*\]"), lambda _: ""),
        ("editorial_par", re.compile(r"\[\s*[Pp]ar\.?\s+(\d+)\s*\]"), lambda m: f"Paragraph {m.group(1)}"),
        ("bib_vol", re.compile(r"\bvol\.\s*(?=\d)", re.IGNORECASE), lambda _: "volume "),
        ("bib_no", re.compile(r"\bno\.\s*(?=\d)", re.IGNORECASE), lambda _: "number "),
        ("bib_pp_range", re.compile(r"\bpp\.\s*(\d+)\s*[-–—]\s*(\d+)\b", re.IGNORECASE), _en_pp_range),
        ("bib_p_single", re.compile(r"\bp\.\s*(\d+)\b", re.IGNORECASE), lambda m: f"page {m.group(1)}"),
        ("bib_ed", re.compile(r"\bed\.", re.IGNORECASE), lambda _: "edition"),
        ("bib_trans", re.compile(r"\btrans\.", re.IGNORECASE), lambda _: "translated"),
        ("table_equals", re.compile(r"(?<=\S)\s*=\s*(?=\S)"), lambda _: " equals "),
    ],
}


def normalize_for_narration(text, language="it"):
    """Normalize text deterministically while preserving source and edit mapping."""
    source = lexical_projection(text)
    lang = "it" if str(language).casefold().startswith("it") else "en"
    rules = _RULES[lang]

    # Collect non-overlapping matches against the source projection so every
    # span maps directly to exact character offsets in `source`.
    candidates = []
    for rule_name, pattern, replacer in rules:
        for match in pattern.finditer(source):
            candidates.append((match.start(), match.end(), rule_name, match.group(0), replacer(match)))
    candidates.sort(key=lambda item: (item[0], -(item[1] - item[0])))

    selected = []
    cursor = 0
    for start, end, rule_name, original, replacement in candidates:
        if start < cursor:
            continue
        selected.append((start, end, rule_name, original, replacement))
        cursor = end

    out = []
    spans = []
    src_pos = 0
    spk_pos = 0
    for start, end, rule_name, original, replacement in selected:
        if start > src_pos:
            unchanged = source[src_pos:start]
            out.append(unchanged)
            spk_pos += len(unchanged)
        out.append(replacement)
        spans.append({
            "source_start": start,
            "source_end": end,
            "spoken_start": spk_pos,
            "spoken_end": spk_pos + len(replacement),
            "rule": rule_name,
            "original": original,
            "replacement": replacement,
        })
        spk_pos += len(replacement)
        src_pos = end
    if src_pos < len(source):
        out.append(source[src_pos:])

    raw_spoken = "".join(out)
    # Collapse redundant spaces introduced by empty replacements while keeping span offsets exact.
    spoken_chars = []
    index_map = {}
    prev_space = True
    for idx, ch in enumerate(raw_spoken):
        if ch.isspace():
            if not prev_space:
                index_map[idx] = len(spoken_chars)
                spoken_chars.append(" ")
                prev_space = True
            else:
                index_map[idx] = len(spoken_chars)
        else:
            index_map[idx] = len(spoken_chars)
            spoken_chars.append(ch)
            prev_space = False
    while spoken_chars and spoken_chars[-1] == " ":
        spoken_chars.pop()
    index_map[len(raw_spoken)] = len(spoken_chars)
    spoken = "".join(spoken_chars)
    for span in spans:
        span["spoken_start"] = min(len(spoken), index_map[span["spoken_start"]])
        span["spoken_end"] = min(len(spoken), index_map[span["spoken_end"]])
    return {
        "source": source,
        "spoken": spoken,
        "spans": spans,
        "changed": spoken != source,
    }
