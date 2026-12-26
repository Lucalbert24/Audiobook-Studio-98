"""Source-preserving Narration Text Compiler for Audiobook Studio 98.

Provides a deterministic, reversible linguistic compilation layer between
extracted document text and Voxtral synthesis, preserving 4 traceable stages:
1. original_source
2. canonical_text
3. spoken_representation
4. voxtral_input
"""
import re

from studio98.multilingual import detect_foreign_segments, has_bilingual_translation_pair
from studio98.nonspeech import classify_non_speech
from studio98.normalize import normalize_for_narration
from studio98.text import lexical_projection

_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}

_IT_UNITS = {
    0: "zero", 1: "uno", 2: "due", 3: "tre", 4: "quattro", 5: "cinque",
    6: "sei", 7: "sette", 8: "otto", 9: "nove", 10: "dieci",
    11: "undici", 12: "dodici", 13: "tredici", 14: "quattordici", 15: "quindici",
    16: "sedici", 17: "diciassette", 18: "diciotto", 19: "diciannove",
}
_IT_TENS = {
    2: "venti", 3: "trenta", 4: "quaranta", 5: "cinquanta",
    6: "sessanta", 7: "settanta", 8: "ottanta", 9: "novanta",
}
_IT_ORDINALS = {
    1: "primo", 2: "secondo", 3: "terzo", 4: "quarto", 5: "quinto",
    6: "sesto", 7: "settimo", 8: "ottavo", 9: "nono", 10: "decimo",
    11: "undicesimo", 12: "dodicesimo", 13: "tredicesimo", 14: "quattordicesimo",
    15: "quindicesimo", 16: "sedicesimo", 17: "diciassettesimo", 18: "diciottesimo",
    19: "diciannovesimo", 20: "ventesimo", 21: "ventunesimo",
}

_EN_UNITS = {
    0: "zero", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five",
    6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten",
    11: "eleven", 12: "twelve", 13: "thirteen", 14: "fourteen", 15: "fifteen",
    16: "sixteen", 17: "seventeen", 18: "eighteen", 19: "nineteen",
}
_EN_TENS = {
    2: "twenty", 3: "thirty", 4: "forty", 5: "fifty",
    6: "sixty", 7: "seventy", 8: "eighty", 9: "ninety",
}

_UNITS_MAP = {
    "it": {
        "km": "chilometri", "m": "metri", "cm": "centimetri", "mm": "millimetri",
        "kg": "chilogrammi", "g": "grammi", "mg": "milligrammi",
        "khz": "kilohertz", "hz": "hertz", "°c": "gradi Celsius", "%": "per cento",
    },
    "en": {
        "km": "kilometers", "m": "meters", "cm": "centimeters", "mm": "millimeters",
        "kg": "kilograms", "g": "grams", "mg": "milligrams",
        "khz": "kilohertz", "hz": "hertz", "°c": "degrees Celsius", "%": "percent",
    },
}

_IT_HOMOGRAPHS = {
    "ancora": ("àncora (noun: anchor)", "ancóra (adv: still/again)"),
    "principi": ("prìncipi (princes)", "princìpi (principles)"),
    "capitano": ("càpitano (they happen)", "capitàno (captain)"),
    "seguito": ("sèguito (following/retinue)", "seguìto (followed)"),
    "subito": ("sùbito (immediately)", "subìto (undergone)"),
    "pesca": ("pèsca (peach)", "pésca (fishing)"),
    "venti": ("vénti (twenty)", "vènti (winds)"),
    "colto": ("cólto (cultured)", "còlto (picked/caught)"),
    "legge": ("légge (law)", "lègge (reads)"),
    "meta": ("mèta (goal)", "méta (half)"),
    "voto": ("vóto (vote/vow)", "vòto (empty, poetic)"),
}

_UNIT_PATTERN = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(km|cm|mm|kg|mg|khz|hz|°c|m|g|%)(?!\w)", re.IGNORECASE)
_ROMAN_CONTEXT_IT = re.compile(
    r"\b(secolo|sec\.|capitolo|cap\.|volume|vol\.|parte|libro|atto|scena|luigi|enrico|carlo|pio|giovanni|benedetto|papa|re)\s+([IVXLCDM]{1,6})\b",
    re.IGNORECASE,
)
_ROMAN_CONTEXT_EN = re.compile(
    r"\b(century|chapter|volume|vol\.|part|book|act|scene|henry|charles|louis|george|edward|king|queen|pope)\s+([IVXLCDM]{1,6})\b",
    re.IGNORECASE,
)
_EXTRA_ABBREV_IT = [
    ("bib_op_cit", re.compile(r"\bop\.\s*cit\.", re.IGNORECASE), lambda _: "opera citata"),
    ("bib_ecc", re.compile(r"\becc\.", re.IGNORECASE), lambda _: "eccetera"),
    ("title_prof", re.compile(r"\bprof\.\s+(?=[A-ZÀ-Ý])", re.IGNORECASE), lambda _: "professor "),
    ("title_dott", re.compile(r"\bdott\.\s+(?=[A-ZÀ-Ý])", re.IGNORECASE), lambda _: "dottor "),
]
_EXTRA_ABBREV_EN = [
    ("bib_etc", re.compile(r"\betc\.", re.IGNORECASE), lambda _: "etcetera"),
    ("title_prof", re.compile(r"\bProf\.\s+(?=[A-Z])"), lambda _: "Professor "),
    ("title_dr", re.compile(r"\bDr\.\s+(?=[A-Z])"), lambda _: "Doctor "),
]


def roman_to_int(roman):
    """Convert valid Roman numeral string to int, or None if invalid."""
    s = roman.upper()
    if not s or any(c not in _ROMAN_VALUES for c in s):
        return None
    total, prev = 0, 0
    for ch in reversed(s):
        val = _ROMAN_VALUES[ch]
        total = total - val if val < prev else total + val
        prev = val
    return total if 1 <= total <= 3999 else None


def int_to_words(n, language="it"):
    """Deterministic integer-to-words for 0..9999 in Italian or English."""
    if n < 0 or n > 9999:
        return str(n)
    lang = "it" if str(language).casefold().startswith("it") else "en"
    if lang == "it":
        if n < 20:
            return _IT_UNITS[n]
        if n < 100:
            t, u = divmod(n, 10)
            base = _IT_TENS[t]
            if u in (1, 8):
                base = base[:-1]
            return base + (_IT_UNITS[u] if u else "")
        if n < 1000:
            h, rem = divmod(n, 100)
            prefix = "cento" if h == 1 else f"{_IT_UNITS[h]}cento"
            if 80 <= rem < 90:
                prefix = prefix[:-1]
            return prefix + (int_to_words(rem, "it") if rem else "")
        th, rem = divmod(n, 1000)
        prefix = "mille" if th == 1 else f"{int_to_words(th, 'it')}mila"
        return prefix + (int_to_words(rem, "it") if rem else "")
    if n < 20:
        return _EN_UNITS[n]
    if n < 100:
        t, u = divmod(n, 10)
        return _EN_TENS[t] + (f"-{_EN_UNITS[u]}" if u else "")
    if n < 1000:
        h, rem = divmod(n, 100)
        return f"{_EN_UNITS[h]} hundred" + (f" {int_to_words(rem, 'en')}" if rem else "")
    th, rem = divmod(n, 1000)
    return f"{int_to_words(th, 'en')} thousand" + (f" {int_to_words(rem, 'en')}" if rem else "")


def detect_ambiguities(text, language="it"):
    """Identify potential lexical-stress or homograph ambiguities in context."""
    lang = "it" if str(language).casefold().startswith("it") else "en"
    if lang != "it":
        return []
    found = []
    for match in re.finditer(r"\b([a-zàèéìòóù]+)\b", text.casefold()):
        word = match.group(1)
        if word in _IT_HOMOGRAPHS:
            found.append({
                "word": word,
                "offset": match.start(),
                "candidates": list(_IT_HOMOGRAPHS[word]),
            })
    return found


def compile_for_narration(original_source, language="it", *, expand_units=True, expand_roman=True):
    """Compile original text into 4 traceable representations for Voxtral."""
    lang = "it" if str(language).casefold().startswith("it") else "en"
    canonical = lexical_projection(original_source)

    non_speech = classify_non_speech(canonical, lang)
    if non_speech is not None:
        vox_input = non_speech["spoken"] or None
        return {
            "original_source": original_source,
            "canonical_text": canonical,
            "spoken_representation": non_speech["spoken"],
            "voxtral_input": vox_input,
            "non_speech": non_speech,
            "mappings": [],
            "ambiguities": [],
            "foreign_segments": [],
            "bilingual_pair": False,
        }

    # Stage 1: existing deterministic bibliographic/editorial normalization
    norm = normalize_for_narration(canonical, lang)
    spoken = norm["spoken"]
    mappings = list(norm["spans"])

    # Stage 2: extra context-aware abbreviations
    extra_rules = _EXTRA_ABBREV_IT if lang == "it" else _EXTRA_ABBREV_EN
    for rule_name, pattern, replacer in extra_rules:
        def _sub(m, rn=rule_name, rep=replacer):
            r = rep(m)
            mappings.append({"rule": rn, "original": m.group(0), "replacement": r})
            return r
        spoken = pattern.sub(_sub, spoken)

    # Stage 3: measurement units preceded by numbers
    if expand_units:
        def _unit_sub(m):
            num_str, unit = m.group(1), m.group(2)
            expanded_unit = _UNITS_MAP[lang].get(unit.casefold(), unit)
            rep = f"{num_str} {expanded_unit}"
            mappings.append({"rule": "measurement_unit", "original": m.group(0), "replacement": rep})
            return rep
        spoken = _UNIT_PATTERN.sub(_unit_sub, spoken)

    # Stage 4: context-aware Roman numerals
    if expand_roman:
        rom_pat = _ROMAN_CONTEXT_IT if lang == "it" else _ROMAN_CONTEXT_EN
        def _rom_sub(m):
            prefix, rom = m.group(1), m.group(2)
            val = roman_to_int(rom)
            if val is None:
                return m.group(0)
            if lang == "it" and prefix.casefold() in {"secolo", "sec.", "capitolo", "cap.", "parte"} and val in _IT_ORDINALS:
                rep = f"{prefix} {_IT_ORDINALS[val]}"
            else:
                rep = f"{prefix} {int_to_words(val, lang)}"
            mappings.append({"rule": "roman_numeral_context", "original": m.group(0), "replacement": rep})
            return rep
        spoken = rom_pat.sub(_rom_sub, spoken)

    spoken = " ".join(spoken.split())
    return {
        "original_source": original_source,
        "canonical_text": canonical,
        "spoken_representation": spoken,
        "voxtral_input": spoken,
        "non_speech": None,
        "mappings": mappings,
        "ambiguities": detect_ambiguities(canonical, lang),
        "foreign_segments": detect_foreign_segments(canonical, lang),
        "bilingual_pair": has_bilingual_translation_pair(canonical, lang),
    }
