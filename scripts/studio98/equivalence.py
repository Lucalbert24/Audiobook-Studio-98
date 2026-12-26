"""Equivalence-aware comparison for ASR verification of normalized narration."""
import re
import unicodedata

from studio98.compiler import int_to_words
from studio98.metrics import edit_counts

_ELISION_PREFIXES = ("l'", "l’", "s'", "s’", "d'", "d’", "c'", "c’", "un'", "un’", "all'", "all’", "nell'", "nell’", "dell'", "dell’", "sull'", "sull’")

_ABBREV_CANONICAL = {
    "it": {
        "vol": "volume", "n": "numero", "pp": "pagine", "p": "pagina",
        "cfr": "confronta", "cap": "capitolo", "fig": "figura", "art": "articolo",
        "ecc": "eccetera", "prof": "professor", "dott": "dottor",
        "km": "chilometri", "cm": "centimetri", "mm": "millimetri",
        "kg": "chilogrammi", "mg": "milligrammi",
    },
    "en": {
        "vol": "volume", "no": "number", "pp": "pages", "p": "page",
        "ed": "edition", "trans": "translated", "etc": "etcetera",
        "prof": "professor", "dr": "doctor",
        "km": "kilometers", "cm": "centimeters", "mm": "millimeters",
        "kg": "kilograms", "mg": "milligrams",
    },
}


def strip_accents(text):
    """Remove diacritic stress marks for lexical equivalence comparison."""
    nfd = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")


def canonicalize_for_equivalence(text, language="it"):
    """Normalize digits, abbreviations, apostrophes, and stress marks for fair ASR comparison."""
    lang = "it" if str(language).casefold().startswith("it") else "en"
    s = strip_accents(text.casefold())

    # Split common Italian elisions so l'ancora <-> l ancora <-> la ancora align cleanly
    if lang == "it":
        s = re.sub(r"\bs[’']apre\b", "si apre", s)
        s = re.sub(r"\b([ldcs]|un|all|nell|dell|sull)[’'](?=[a-z])", r"\1 ", s)

    # Expand standalone integers 0..9999 to words
    def _num_rep(m):
        val = int(m.group(0))
        return int_to_words(val, lang) if 0 <= val <= 9999 else m.group(0)

    s = re.sub(r"\b\d{1,4}\b", _num_rep, s)

    # Expand known abbreviations
    abbr = _ABBREV_CANONICAL[lang]
    words = re.findall(r"[^\W_]+", s, re.UNICODE)
    out = [abbr.get(w, w) for w in words]
    return " ".join(out)


def equivalence_edit_counts(reference, hypothesis, language="it"):
    """Compute edit_counts after equivalence-aware canonicalization."""
    ref_eq = canonicalize_for_equivalence(reference, language)
    hyp_eq = canonicalize_for_equivalence(hypothesis, language)
    return edit_counts(ref_eq, hyp_eq)
