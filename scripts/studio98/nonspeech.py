"""Deterministic non-speech handling so non-lexical text never reaches Voxtral."""
import re

from studio98.text import lexical_projection, tokens


_TYPOGRAPHIC_SEPARATOR = re.compile(r"^(?:[.\s…]+|\*{1,5}(?:\s+\*{1,5})*|[-–—_\s]{2,}|[•·\s]+)$")

_SYMBOL_VERBALIZATION = {
    "it": {
        "=": "uguale.",
        "+": "più.",
        "×": "per.",
        "÷": "diviso.",
        "≠": "diverso da.",
        "≈": "circa uguale a.",
        "&": "e.",
        "%": "per cento.",
    },
    "en": {
        "=": "equals.",
        "+": "plus.",
        "×": "times.",
        "÷": "divided by.",
        "≠": "not equal to.",
        "≈": "approximately equals.",
        "&": "and.",
        "%": "percent.",
    },
}


def classify_non_speech(text, language="it"):
    """Classify a chunk without lexical tokens into pause or verbalized symbol."""
    projected = lexical_projection(text)
    if tokens(projected):
        return None
    lang = "it" if str(language).casefold().startswith("it") else "en"
    if not projected:
        return {"kind": "narrative_pause", "action": "silence", "pause_ms": 400, "spoken": ""}
    if projected in _SYMBOL_VERBALIZATION[lang]:
        return {
            "kind": "semantic_symbol",
            "action": "verbalize",
            "pause_ms": 0,
            "spoken": _SYMBOL_VERBALIZATION[lang][projected],
        }
    if _TYPOGRAPHIC_SEPARATOR.match(projected):
        return {"kind": "typographic_separator", "action": "silence", "pause_ms": 800, "spoken": ""}
    return {"kind": "narrative_pause", "action": "silence", "pause_ms": 450, "spoken": ""}


def render_deterministic_pause(pause_ms, rate=24000):
    """Return mono float32 zero-PCM silence meeting the minimum 200ms frame floor."""
    import numpy as np

    samples = max(rate // 5, int(rate * max(200, int(pause_ms)) / 1000))
    return np.zeros(samples, dtype=np.float32)
