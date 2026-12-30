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


_IT_CONTRASTIVE_ACCENTS = frozenset({
    ("è", "e"), ("dà", "da"), ("sì", "si"), ("né", "ne"),
    ("lì", "li"), ("là", "la"), ("sé", "se"), ("tè", "te"),
})

_EN_NEG_CONTRACTIONS = [
    (re.compile(r"\bcannot\b", re.IGNORECASE), "can not"),
    (re.compile(r"\bcan['’]t\b", re.IGNORECASE), "can not"),
    (re.compile(r"\bwon['’]t\b", re.IGNORECASE), "will not"),
    (re.compile(r"\bshan['’]t\b", re.IGNORECASE), "shall not"),
    (re.compile(r"\b(do|does|did|would|could|should|is|are|was|were|have|has|had)n['’]t\b", re.IGNORECASE), r"\1 not"),
]

_NEGATION_WORDS = {
    "it": frozenset({"non", "né", "nessuno", "nessuna", "nessun", "mai", "senza"}),
    "en": frozenset({"not", "no", "never", "none", "nothing", "without", "neither", "nor"}),
}

_SIGN_AND_UNIT_WORDS = {
    "it": frozenset({
        "meno", "più",
        "euro", "dollaro", "dollari", "sterlina", "sterline", "centesimo", "centesimi",
        "metro", "metri", "chilometro", "chilometri", "centimetro", "centimetri",
        "millimetro", "millimetri", "chilogrammo", "chilogrammi", "grammo", "grammi",
        "milligrammo", "milligrammi", "litro", "litri", "millilitro", "millilitri",
        "ora", "ore", "minuto", "minuti", "secondo", "secondi", "millisecondo", "millisecondi",
        "grado", "gradi", "celsius", "fahrenheit", "hertz", "kilohertz", "megahertz", "gigahertz",
        "watt", "kilowatt", "gigabyte", "megabyte", "kilobyte", "terabyte", "cento",
    }),
    "en": frozenset({
        "minus", "negative", "plus",
        "dollar", "dollars", "euro", "euros", "pound", "pounds", "cent", "cents", "penny", "pence",
        "meter", "meters", "kilometer", "kilometers", "centimeter", "centimeters",
        "millimeter", "millimeters", "kilogram", "kilograms", "gram", "grams",
        "milligram", "milligrams", "liter", "liters", "milliliter", "milliliters",
        "hour", "hours", "minute", "minutes", "second", "seconds", "millisecond", "milliseconds",
        "degree", "degrees", "celsius", "fahrenheit", "hertz", "kilohertz", "megahertz", "gigahertz",
        "watt", "watts", "kilowatt", "kilowatts", "gigabyte", "gigabytes", "megabyte", "megabytes",
        "percent", "mile", "miles",
    }),
}

_NUMBER_TOKEN_RE = {
    "it": re.compile(
        r"^(?:\d+|zero|uno|un|una|due|tre|quattro|cinque|sei|sette|otto|nove|dieci|"
        r"undici|dodici|tredici|quattordici|quindici|sedici|diciassette|diciotto|diciannove|"
        r"vent\w*|trent\w*|quarant\w*|cinquant\w*|sessant\w*|settant\w*|ottant\w*|novant\w*|"
        r"cent\w*|mill\w*|duemil\w*|milion\w*|miliard\w*|"
        r"primo|prima|secondo|seconda|terzo|terza|quarto|quarta|quinto|quinta|"
        r"sesto|sesta|settimo|settima|ottavo|ottava|nono|nona|decimo|decima|\w+esim[oa])$"
    ),
    "en": re.compile(
        r"^(?:\d+|zero|one|two|three|four|five|six|seven|eight|nine|ten|"
        r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
        r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion|"
        r"first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
        r"eleventh|twelfth|\w+teenth|\w+tieth)$"
    ),
}


def _canonicalize_contractions(text, lang):
    if lang != "en":
        return text
    s = text
    for pat, rep in _EN_NEG_CONTRACTIONS:
        s = pat.sub(rep, s)
    return s


def _extract_semantic_tokens(text, lang):
    norm_text = _canonicalize_contractions(text, lang)
    words = re.findall(r"[^\W_]+(?:'[^\W_]+)?", norm_text.casefold(), re.UNICODE)
    num_re = _NUMBER_TOKEN_RE[lang]
    unit_set = _SIGN_AND_UNIT_WORDS[lang]
    neg_set = _NEGATION_WORDS[lang]
    nums_units = [w for w in words if num_re.match(w) or w in unit_set]
    negs_scoped = []
    for idx, w in enumerate(words):
        if w in neg_set:
            nxt = words[idx + 1] if idx + 1 < len(words) else ""
            negs_scoped.append((w, nxt))
    return nums_units, negs_scoped


def source_semantic_guard(original_source, spoken_ref, hypothesis, language="it", *, symmetric_hypothesis=None):
    """Independent semantic check against original_source so equivalence never hides omissions,
    wrong numbers, dropped signs, dropped negations, or contrastive accent swaps."""
    lang = "it" if str(language).casefold().startswith("it") else "en"
    hyp_eval = symmetric_hypothesis if symmetric_hypothesis is not None else hypothesis
    spoken_counts, _ = edit_counts(spoken_ref, hyp_eval)
    eq_counts, _ = equivalence_edit_counts(original_source, hyp_eval, lang)

    ref_nums, ref_negs = _extract_semantic_tokens(spoken_ref, lang)
    hyp_nums, hyp_negs = _extract_semantic_tokens(hyp_eval, lang)
    numeric_or_sign_mismatch = ref_nums != hyp_nums
    negation_mismatch = ref_negs != hyp_negs

    contrastive_mismatch = 0
    if lang == "it":
        src_words = re.findall(r"[^\W\d_]+", original_source.casefold(), re.UNICODE)
        hyp_words = re.findall(r"[^\W\d_]+", hypothesis.casefold(), re.UNICODE)
        for accented, plain in _IT_CONTRASTIVE_ACCENTS:
            if src_words.count(accented) > hyp_words.count(accented) and hyp_words.count(plain) > src_words.count(plain):
                contrastive_mismatch += 1

    spoken_edits = spoken_counts["insertions"] + spoken_counts["deletions"] + spoken_counts["substitutions"]
    spoken_wer = spoken_edits / max(1, spoken_counts["words"])
    semantic_critical = bool(numeric_or_sign_mismatch or negation_mismatch or contrastive_mismatch > 0)
    return {
        "spoken_wer": round(spoken_wer, 6),
        "spoken_deletions": spoken_counts["deletions"],
        "spoken_substitutions": spoken_counts["substitutions"],
        "source_eq_deletions": eq_counts["deletions"],
        "source_eq_substitutions": eq_counts["substitutions"],
        "numeric_or_sign_mismatch": numeric_or_sign_mismatch,
        "negation_mismatch": negation_mismatch,
        "contrastive_accent_mismatches": contrastive_mismatch,
        "semantic_critical": semantic_critical,
        "omission_suspected": spoken_counts["deletions"] > 0 or eq_counts["deletions"] > 0,
    }
