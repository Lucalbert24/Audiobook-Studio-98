"""Foreign-language quote and passage detection for multilingual ASR verification."""
import re


_FRENCH_MARKERS = frozenset({
    "est", "pour", "dans", "mesure", "justement", "où", "celle", "sceptique",
    "méthodique", "humaine", "horreur", "des", "les", "une", "qui", "que",
    "avec", "sans", "sur", "sous", "être", "avoir", "cette", "nous", "vous",
})
_ENGLISH_MARKERS = frozenset({
    "the", "of", "and", "in", "to", "for", "with", "on", "from", "by",
    "review", "books", "november", "december", "january", "february", "pages",
})

_QUOTE_SPAN = re.compile(r"«([^»]{8,})»|“([^”]{8,})”|\"([^\"]{8,})\"")


def _score_language(text, default_language="it"):
    words = re.findall(r"[^\W\d_]+", text.casefold(), re.UNICODE)
    if len(words) < 3:
        return default_language
    fr_hits = sum(1 for w in words if w in _FRENCH_MARKERS)
    en_hits = sum(1 for w in words if w in _ENGLISH_MARKERS)
    # Require clear lexical evidence before overriding the book's primary language.
    if fr_hits >= 2 and fr_hits >= en_hits and fr_hits / len(words) >= 0.18:
        return "fr"
    if en_hits >= 2 and en_hits > fr_hits and en_hits / len(words) >= 0.18:
        return "en"
    return default_language


def detect_foreign_segments(text, default_language="it"):
    """Return language-tagged spans if the text contains foreign quotes/passages."""
    segments = []
    cursor = 0
    for match in _QUOTE_SPAN.finditer(text):
        inner = match.group(1) or match.group(2) or match.group(3) or ""
        lang = _score_language(inner, default_language)
        if lang != default_language:
            if match.start() > cursor:
                prefix = text[cursor:match.start()].strip()
                if prefix:
                    segments.append((default_language, prefix))
            segments.append((lang, inner.strip()))
            cursor = match.end()
    if cursor == 0:
        whole = _score_language(text, default_language)
        return [(whole, text)]
    if cursor < len(text):
        tail = text[cursor:].strip()
        if tail:
            segments.append((default_language, tail))
    return segments


def has_foreign_content(text, default_language="it"):
    return any(lang != default_language for lang, _ in detect_foreign_segments(text, default_language))


def has_bilingual_translation_pair(text, default_language="it"):
    """True when a chunk pairs a foreign quote with an inline [...] translation."""
    return has_foreign_content(text, default_language) and bool(re.search(r"\[[^\]]{12,}\]", text))
