"""Audiobook Studio 98 — Deterministic Linguistic Normalizer V2 (Research Prototype).

Pure-Python stdlib, zero external dependencies, offline, MIT-licensed.
Preserves all 4 traceable stages:
  1. original_source
  2. canonical_text
  3. spoken_representation
  4. voxtral_input
Plus traceable source-to-spoken mappings, normalizer version, and config fingerprint.
"""
import hashlib
import json
import re

from studio98.multilingual import detect_foreign_segments, has_bilingual_translation_pair
from studio98.nonspeech import classify_non_speech
from studio98.text import lexical_projection

NORMALIZER_V2_VERSION = "2.0.0-research"

# ---------------------------------------------------------------------------
# 1. Typographic / PDF artifact cleanup (before linguistic rules)
# ---------------------------------------------------------------------------
_LIGATURES = str.maketrans({
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\u00a0": " ",
    "\u00ad": "",   # soft hyphen
    "\u200b": "",   # zero-width space
    "\u200c": "",
    "\u200d": "",
    "\ufeff": "",
})
_LINEBREAK_HYPHEN = re.compile(r"([A-Za-zÀ-ÖØ-öø-ÿ])-\s*\n\s*([a-zà-öø-ÿ])")


def clean_pdf_artifacts(text):
    """Repair PDF line-break hyphenation, Unicode ligatures, and invisible chars."""
    s = _LINEBREAK_HYPHEN.sub(r"\1\2", text)
    s = s.translate(_LIGATURES)
    return lexical_projection(s)


# ---------------------------------------------------------------------------
# 2. Strict canonical Roman numerals
# ---------------------------------------------------------------------------
_CANONICAL_ROMAN_RE = re.compile(
    r"^(?=[IVXLCDM]+$)M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})$"
)
_ROMAN_VAL = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def strict_roman_to_int(token):
    """Convert strictly uppercase canonical Roman numeral to int (1..3999), else None."""
    if not token or token != token.upper() or not _CANONICAL_ROMAN_RE.match(token):
        return None
    total, prev = 0, 0
    for ch in reversed(token):
        v = _ROMAN_VAL[ch]
        total = total - v if v < prev else total + v
        prev = v
    return total if 1 <= total <= 3999 else None


# ---------------------------------------------------------------------------
# 3. Italian & English cardinal and ordinal verbalizers (0 .. 999,999,999,999)
# ---------------------------------------------------------------------------
_IT_UNITS = [
    "zero", "uno", "due", "tre", "quattro", "cinque", "sei", "sette", "otto", "nove",
    "dieci", "undici", "dodici", "tredici", "quattordici", "quindici", "sedici",
    "diciassette", "diciotto", "diciannove",
]
_IT_TENS = ["", "", "venti", "trenta", "quaranta", "cinquanta", "sessanta", "settanta", "ottanta", "novanta"]
_IT_ORD_10 = ["", "primo", "secondo", "terzo", "quarto", "quinto", "sesto", "settimo", "ottavo", "nono", "decimo"]

_EN_UNITS = [
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
    "seventeen", "eighteen", "nineteen",
]
_EN_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_EN_ORD_UNITS = {
    1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth",
    6: "sixth", 7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth",
    11: "eleventh", 12: "twelfth", 13: "thirteenth", 14: "fourteenth", 15: "fifteenth",
    16: "sixteenth", 17: "seventeenth", 18: "eighteenth", 19: "nineteenth",
}
_EN_ORD_TENS = {
    2: "twentieth", 3: "thirtieth", 4: "fortieth", 5: "fiftieth",
    6: "sixtieth", 7: "seventieth", 8: "eightieth", 9: "ninetieth",
}


def _it_under_100(n):
    if n < 20:
        return _IT_UNITS[n]
    d, u = divmod(n, 10)
    t = _IT_TENS[d]
    if u in (1, 8):
        t = t[:-1]
    return t + (_IT_UNITS[u] if u else "")


def _it_under_1000(n):
    c, r = divmod(n, 100)
    head = "" if c == 0 else ("cento" if c == 1 else _IT_UNITS[c] + "cento")
    tail = _it_under_100(r) if r else ""
    if head and tail.startswith("ottant"):
        head = head[:-1]
    return head + tail


def _it_under_million(n):
    m, r = divmod(n, 1000)
    head = "" if m == 0 else ("mille" if m == 1 else _it_under_1000(m) + "mila")
    s = head + (_it_under_1000(r) if r else "")
    if n % 10 == 3 and n % 100 != 13 and n > 10:
        s = s[:-1] + "é"
    return s


def it_cardinal(n):
    if n < 0:
        return "meno " + it_cardinal(-n)
    if n == 0:
        return "zero"
    if n >= 10**12:
        return str(n)
    parts = []
    for val, one, many in ((10**9, "un miliardo", "miliardi"), (10**6, "un milione", "milioni")):
        q, n = divmod(n, val)
        if q:
            if q == 1:
                parts.append(one)
            else:
                head = _it_under_million(q)
                if head.endswith("uno"):
                    head = head[:-1]
                parts.append(f"{head} {many}")
    if n:
        parts.append(_it_under_million(n))
    return " ".join(parts)


def it_ordinal(n, feminine=False):
    if n <= 0:
        return it_cardinal(n)
    if n <= 10:
        s = _IT_ORD_10[n]
    else:
        s = it_cardinal(n).replace(" ", "")
        if s.endswith("tré"):
            s = s[:-1] + "e"
        elif not s.endswith("sei"):
            s = s[:-1]
        s += "esimo"
    return s[:-1] + "a" if feminine else s


def en_cardinal(n):
    if n < 0:
        return "minus " + en_cardinal(-n)
    if n < 20:
        return _EN_UNITS[n]
    if n < 100:
        d, u = divmod(n, 10)
        return _EN_TENS[d] + (f"-{_EN_UNITS[u]}" if u else "")
    if n < 1000:
        h, r = divmod(n, 100)
        return f"{_EN_UNITS[h]} hundred" + (f" {en_cardinal(r)}" if r else "")
    if n >= 10**12:
        return str(n)
    parts = []
    for val, name in ((10**9, "billion"), (10**6, "million"), (1000, "thousand")):
        q, n = divmod(n, val)
        if q:
            parts.append(f"{en_cardinal(q)} {name}")
    if n:
        parts.append(en_cardinal(n))
    return " ".join(parts)


def en_ordinal(n):
    if n <= 0:
        return en_cardinal(n)
    if n < 20:
        return _EN_ORD_UNITS[n]
    if n < 100:
        d, u = divmod(n, 10)
        return _EN_ORD_TENS[d] if u == 0 else f"{_EN_TENS[d]}-{_EN_ORD_UNITS[u]}"
    if n % 100 == 0:
        return en_cardinal(n) + "th"
    head, rem = divmod(n, 100)
    return f"{en_cardinal(head * 100)} {en_ordinal(rem)}"


def en_year(n):
    """Natural English pronunciation for historical years 1000..2099."""
    if 2000 <= n <= 2009:
        return "two thousand" if n == 2000 else f"two thousand {_EN_UNITS[n - 2000]}"
    if 2010 <= n <= 2099:
        return f"twenty {en_cardinal(n - 2000)}"
    if 1000 <= n <= 1999:
        hi, lo = divmod(n, 100)
        if lo == 0:
            return f"{en_cardinal(hi)} hundred"
        if lo < 10:
            return f"{en_cardinal(hi)} oh {_EN_UNITS[lo]}"
        return f"{en_cardinal(hi)} {en_cardinal(lo)}"
    return en_cardinal(n)


def it_decimal(int_part, frac_part):
    i_str = int_part.replace(".", "")
    head = it_cardinal(int(i_str))
    if not frac_part:
        return head
    if frac_part[0] == "0" or len(frac_part) > 3:
        tail = " ".join(_IT_UNITS[int(c)] for c in frac_part)
    else:
        tail = it_cardinal(int(frac_part))
    return f"{head} virgola {tail}"


def en_decimal(int_part, frac_part):
    i_str = int_part.replace(",", "")
    head = en_cardinal(int(i_str))
    if not frac_part:
        return head
    tail = " ".join(_EN_UNITS[int(c)] for c in frac_part)
    return f"{head} point {tail}"


# ---------------------------------------------------------------------------
# 4. Data tables (months, units, fractions, titles, bibliographic rules)
# ---------------------------------------------------------------------------
_IT_MONTHS = [
    "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
    "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre",
]
_EN_MONTHS = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]
_EN_MONTH_ABBR = {
    "jan.": "January", "feb.": "February", "mar.": "March", "apr.": "April",
    "aug.": "August", "sept.": "September", "sep.": "September",
    "oct.": "October", "nov.": "November", "dec.": "December",
}
_EN_MONTH_NAMES = (
    "January|February|March|April|May|June|July|August|September|October|November|December"
)

# Case-sensitive units: key -> (singular, plural, is_feminine_or_vowel_elision)
_IT_UNITS_TABLE = {
    "km/h": ("chilometro orario", "chilometri orari"),
    "m/s": ("metro al secondo", "metri al secondo"),
    "km²": ("chilometro quadrato", "chilometri quadrati"),
    "m²": ("metro quadrato", "metri quadrati"),
    "m³": ("metro cubo", "metri cubi"),
    "km": ("chilometro", "chilometri"),
    "cm": ("centimetro", "centimetri"),
    "mm": ("millimetro", "millimetri"),
    "kg": ("chilogrammo", "chilogrammi"),
    "mg": ("milligrammo", "milligrammi"),
    "ml": ("millilitro", "millilitri"),
    "ms": ("millisecondo", "millisecondi"),
    "min": ("minuto", "minuti"),
    "kHz": ("kilohertz", "kilohertz"),
    "khz": ("kilohertz", "kilohertz"),
    "MHz": ("megahertz", "megahertz"),
    "GHz": ("gigahertz", "gigahertz"),
    "Hz": ("hertz", "hertz"),
    "hz": ("hertz", "hertz"),
    "kW": ("kilowatt", "kilowatt"),
    "W": ("watt", "watt"),
    "GB": ("gigabyte", "gigabyte"),
    "MB": ("megabyte", "megabyte"),
    "KB": ("kilobyte", "kilobyte"),
    "TB": ("terabyte", "terabyte"),
    "°C": ("grado Celsius", "gradi Celsius"),
    "°F": ("grado Fahrenheit", "gradi Fahrenheit"),
    "m": ("metro", "metri"),
    "g": ("grammo", "grammi"),
    "l": ("litro", "litri"),
    "s": ("secondo", "secondi"),
    "h": ("ora", "ore"),
}

_EN_UNITS_TABLE = {
    "km/h": ("kilometer per hour", "kilometers per hour"),
    "mph": ("mile per hour", "miles per hour"),
    "m/s": ("meter per second", "meters per second"),
    "km²": ("square kilometer", "square kilometers"),
    "m²": ("square meter", "square meters"),
    "m³": ("cubic meter", "cubic meters"),
    "km": ("kilometer", "kilometers"),
    "cm": ("centimeter", "centimeters"),
    "mm": ("millimeter", "millimeters"),
    "kg": ("kilogram", "kilograms"),
    "mg": ("milligram", "milligrams"),
    "ml": ("milliliter", "milliliters"),
    "ms": ("millisecond", "milliseconds"),
    "min": ("minute", "minutes"),
    "kHz": ("kilohertz", "kilohertz"),
    "khz": ("kilohertz", "kilohertz"),
    "MHz": ("megahertz", "megahertz"),
    "GHz": ("gigahertz", "gigahertz"),
    "Hz": ("hertz", "hertz"),
    "hz": ("hertz", "hertz"),
    "kW": ("kilowatt", "kilowatts"),
    "W": ("watt", "watts"),
    "GB": ("gigabyte", "gigabytes"),
    "MB": ("megabyte", "megabytes"),
    "KB": ("kilobyte", "kilobytes"),
    "TB": ("terabyte", "terabytes"),
    "°C": ("degree Celsius", "degrees Celsius"),
    "°F": ("degree Fahrenheit", "degrees Fahrenheit"),
    "m": ("meter", "meters"),
    "g": ("gram", "grams"),
    "l": ("liter", "liters"),
    "s": ("second", "seconds"),
    "h": ("hour", "hours"),
}

_IT_FRAC_UNICODE = {
    "½": "un mezzo", "¼": "un quarto", "¾": "tre quarti",
    "⅓": "un terzo", "⅔": "due terzi", "⅕": "un quinto", "⅛": "un ottavo",
}
_EN_FRAC_UNICODE = {
    "½": "one half", "¼": "one quarter", "¾": "three quarters",
    "⅓": "one third", "⅔": "two thirds", "⅕": "one fifth", "⅛": "one eighth",
}
_IT_FRAC_DENOM = {
    2: ("mezzo", "mezzi"), 3: ("terzo", "terzi"), 4: ("quarto", "quarti"),
    5: ("quinto", "quinti"), 6: ("sesto", "sesti"), 7: ("settimo", "settimi"),
    8: ("ottavo", "ottavi"), 9: ("nono", "noni"), 10: ("decimo", "decimi"),
}
_EN_FRAC_DENOM = {
    2: ("half", "halves"), 3: ("third", "thirds"), 4: ("quarter", "quarters"),
    5: ("fifth", "fifths"), 6: ("sixth", "sixths"), 7: ("seventh", "sevenths"),
    8: ("eighth", "eighths"), 9: ("ninth", "ninths"), 10: ("tenth", "tenths"),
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

# Syntactic right-hand tokens that validly follow Roman numeral "I" in English
# (prepositions, conjunctions, or 3rd-person singular verbs ending in -s; never 1st-person past verbs!)
_EN_ROMAN_I_ALLOWED_NEXT = frozenset({
    "of", "in", "on", "at", "for", "by", "to", "from", "with", "and", "or",
    "is", "has", "was", "will", "shall", "may", "can", "must",
})
_EN_PRECEDING_DETERMINER = re.compile(r"\b(?:the|a|an|this|that|my|your|his|her|our|their|which|every|each)\s+$", re.IGNORECASE)

# ---------------------------------------------------------------------------
# 5. Helper utilities
# ---------------------------------------------------------------------------
def _expand_page_range(start_str, end_str):
    if len(end_str) < len(start_str) and int(end_str) < int(start_str):
        prefix = start_str[:len(start_str) - len(end_str)]
        candidate = prefix + end_str
        if int(candidate) > int(start_str):
            return candidate
    return end_str


def _match_case(template, replacement):
    if template and template[0].isupper():
        return replacement[0].upper() + replacement[1:]
    return replacement


def _apply_rule(text, pattern, fn, rule_name, mappings):
    def _wrap(m):
        orig = m.group(0)
        rep = fn(m)
        if rep != orig:
            mappings.append({"rule": rule_name, "original": orig, "replacement": rep})
        return rep
    return pattern.sub(_wrap, text)


# ---------------------------------------------------------------------------
# 6. Precompiled regex patterns
# ---------------------------------------------------------------------------
_RE_EDITORIAL_ELLIPSIS = re.compile(r"\[\s*(?:\.\.\.|…)\s*\]")
_RE_EDITORIAL_PAR = re.compile(r"\[\s*[Pp]ar\.?\s+(\d+)\s*\]")

# Roman numeral contexts — note: NO re.IGNORECASE on the Roman capture group!
_IT_ROMAN_PREFIXES = (
    r"(?:[Ss]ecolo|[Ss]ec\.|[Cc]apitolo|[Cc]ap\.|[Vv]olume|[Vv]ol\.|[Pp]arte|[Ll]ibro|"
    r"[Aa]tto|[Ss]cena|[Ss]ezione|[Ss]ez\.|"
    r"Luigi|Enrico|Carlo|Pio|Giovanni|Benedetto|Leone|Gregorio|Paolo|Vittorio\s+Emanuele|"
    r"Francesco|Federico|Filippo|Alessandro|Guglielmo|Umberto|Ferdinando|Napoleone|Papa\s+[A-ZÀ-Ý][a-zà-ÿ]+|Re\s+[A-ZÀ-Ý][a-zà-ÿ]+)"
)
_RE_IT_ROMAN = re.compile(rf"\b({_IT_ROMAN_PREFIXES})\s+([IVXLCDM]{{1,7}})\b")

_EN_ROMAN_STRUCT_PREFIXES = (
    r"(?:[Cc]hapter|[Cc]h\.|[Vv]olume|[Vv]ol\.|[Pp]art|[Bb]ook|[Aa]ct|[Ss]cene|[Ss]ection|[Ss]ec\.|World\s+War)"
)
_EN_ROMAN_MONARCH_PREFIXES = (
    r"(?:Henry|Charles|Louis|George|Edward|Richard|William|James|Philip|Frederick|"
    r"Elizabeth|Victoria|Catherine|Alexander|Nicholas|Napoleon|"
    r"(?:King|Queen|Pope)\s+[A-Z][a-z]+)"
)
_RE_EN_ROMAN_STRUCT = re.compile(rf"\b({_EN_ROMAN_STRUCT_PREFIXES})\s+([IVXLCDM]{{1,7}})\b(?:\s+([A-Za-z']+))?")
_RE_EN_ROMAN_MONARCH = re.compile(rf"\b({_EN_ROMAN_MONARCH_PREFIXES})\s+([IVXLCDM]{{1,7}})\b(?:\s+([A-Za-z']+))?")

# Build sorted unit regexes (longest first, CASE-SENSITIVE!)
_IT_UNIT_ALT = "|".join(re.escape(k) for k in sorted(_IT_UNITS_TABLE, key=len, reverse=True))
_EN_UNIT_ALT = "|".join(re.escape(k) for k in sorted(_EN_UNITS_TABLE, key=len, reverse=True))
# Note: require whitespace before single-letter units or non-alnum boundary, and forbid following letters/digits
_RE_IT_UNIT = re.compile(
    rf"(?<![A-Za-z0-9.,])([-−+])?(\d{{1,3}}(?:\.\d{{3}})+|\d+)(?:,(\d+))?\s*({_IT_UNIT_ALT})(?![A-Za-zÀ-ÖØ-öø-ÿ0-9²³'’])"
)
_RE_EN_UNIT = re.compile(
    rf"(?<![A-Za-z0-9.,])([-−+])?(\d{{1,3}}(?:,\d{{3}})+|\d+)(?:\.(\d+))?\s*({_EN_UNIT_ALT})(?![A-Za-z0-9²³'’])"
)

# Scientific notation
_RE_SCI_IT = re.compile(r"(?<![A-Za-z0-9.,])([-−])?(?:(\d+(?:,\d+)?)\s*[×x]\s*)?10\^([-−])?(\d+)\b")
_RE_SCI_EN = re.compile(r"(?<![A-Za-z0-9.,])([-−])?(?:(\d+(?:\.\d+)?)\s*[×x]\s*)?10\^([-−])?(\d+)\b")


def _it_sci(m):
    sign, mant, exp_sign, exp_s = m.group(1), m.group(2), m.group(3), m.group(4)
    exp_n = int(exp_s)
    parts = []
    if sign:
        parts.append("meno")
    if mant:
        if "," in mant:
            i_p, f_p = mant.split(",", 1)
            parts.append(it_decimal(i_p, f_p))
        else:
            parts.append(it_cardinal(int(mant)))
        parts.append("per")
    if exp_sign:
        parts.append(f"dieci alla meno {it_cardinal(exp_n)}")
    else:
        if exp_n <= 10:
            ord_f = it_ordinal(exp_n, feminine=True)
            prep = "all'" if ord_f[0] in "aeiou" else "alla "
            parts.append(f"dieci {prep}{ord_f}")
        else:
            parts.append(f"dieci alla {it_cardinal(exp_n)}")
    return " ".join(parts)


def _en_sci(m):
    sign, mant, exp_sign, exp_s = m.group(1), m.group(2), m.group(3), m.group(4)
    exp_n = int(exp_s)
    parts = []
    if sign:
        parts.append("minus")
    if mant:
        if "." in mant:
            i_p, f_p = mant.split(".", 1)
            parts.append(en_decimal(i_p, f_p))
        else:
            parts.append(en_cardinal(int(mant)))
        parts.append("times")
    exp_str = f"minus {en_cardinal(exp_n)}" if exp_sign else en_cardinal(exp_n)
    parts.append(f"ten to the power of {exp_str}")
    return " ".join(parts)


# ---------------------------------------------------------------------------
# 7. Italian compilation pipeline
# ---------------------------------------------------------------------------
_IT_ROMAN_ABBR_EXPAND = {
    "cap.": "capitolo",
    "sec.": "secolo",
    "vol.": "volume",
    "sez.": "sezione",
}
_IT_ROMAN_FEM = frozenset({"parte", "scena", "sezione", "sez."})

_IT_TITLES = [
    ("title_dott_ssa", re.compile(r"\b([Dd])ott\.ssa(?=\s+[A-ZÀ-Ý])"), lambda m: f"{m.group(1)}ottoressa"),
    ("title_prof_ssa", re.compile(r"\b([Pp])rof\.ssa(?=\s+[A-ZÀ-Ý])"), lambda m: f"{m.group(1)}rofessoressa"),
    ("title_sig_ra", re.compile(r"\b([Ss])ig\.ra(?=\s+[A-ZÀ-Ý])"), lambda m: f"{m.group(1)}ignora"),
    ("title_sig_na", re.compile(r"\b([Ss])ig\.na(?=\s+[A-ZÀ-Ý])"), lambda m: f"{m.group(1)}ignorina"),
    ("title_dott", re.compile(r"\b([Dd])ott\.(?=\s+[A-ZÀ-Ý])"), lambda m: f"{m.group(1)}ottor"),
    ("title_prof", re.compile(r"\b([Pp])rof\.(?=\s+[A-ZÀ-Ý])"), lambda m: f"{m.group(1)}rofessor"),
    ("title_sig", re.compile(r"\b([Ss])ig\.(?=\s+[A-ZÀ-Ý])"), lambda m: f"{m.group(1)}ignor"),
    ("title_ing", re.compile(r"\b([Ii])ng\.(?=\s+[A-ZÀ-Ý])"), lambda m: f"{m.group(1)}ngegner"),
    ("title_avv", re.compile(r"\b([Aa])vv\.(?=\s+[A-ZÀ-Ý])"), lambda m: f"{m.group(1)}vvocato"),
    ("title_arch", re.compile(r"\b([Aa])rch\.(?=\s+[A-ZÀ-Ý])"), lambda m: f"{m.group(1)}rchitetto"),
    ("title_rag", re.compile(r"\b([Rr])ag\.(?=\s+[A-ZÀ-Ý])"), lambda m: f"{m.group(1)}agionier"),
    ("title_geom", re.compile(r"\b([Gg])eom\.(?=\s+[A-ZÀ-Ý])"), lambda m: f"{m.group(1)}eometra"),
    ("title_gen", re.compile(r"\b([Gg])en\.(?=\s+[A-ZÀ-Ý])"), lambda m: f"{m.group(1)}enerale"),
    ("title_col", re.compile(r"\b([Cc])ol\.(?=\s+[A-ZÀ-Ý])"), lambda m: f"{m.group(1)}olonnello"),
    ("title_cap_mil", re.compile(r"\b([Cc])ap\.(?=\s+[A-ZÀ-Ý][a-zà-ÿ])"), lambda m: f"{m.group(1)}apitano"),
    ("title_sen", re.compile(r"\b([Ss])en\.(?=\s+[A-ZÀ-Ý])"), lambda m: f"{m.group(1)}enatore"),
    ("title_on", re.compile(r"\b([Oo])n\.(?=\s+[A-ZÀ-Ý])"), lambda m: f"{m.group(1)}norevole"),
]

_IT_BIB_RULES = [
    ("editorial_ellipsis", _RE_EDITORIAL_ELLIPSIS, lambda _: ""),
    ("editorial_par", _RE_EDITORIAL_PAR, lambda m: f"Paragrafo {m.group(1)}"),
    ("bib_trad_it", re.compile(r"\b([Tt])rad\.\s*it\."), lambda m: _match_case(m.group(1), "traduzione italiana:")),
    ("bib_op_cit", re.compile(r"\b([Oo])p\.\s*cit\."), lambda m: _match_case(m.group(1), "opera citata")),
    ("bib_cfr", re.compile(r"\b([Cc])fr\."), lambda m: _match_case(m.group(1), "confronta")),
    ("bib_ecc", re.compile(r"\b([Ee])cc\."), lambda m: _match_case(m.group(1), "eccetera")),
    ("bib_ad_es", re.compile(r"\b([Aa])d\s+es\."), lambda m: f"{m.group(1)}d esempio"),
    ("bib_pp_range", re.compile(r"\b([Pp])(?:p|agg)\.\s*(\d+)\s*[-–—]\s*(\d+)\b"),
     lambda m: f"{_match_case(m.group(1), 'pagine')} da {m.group(2)} a {_expand_page_range(m.group(2), m.group(3))}"),
    ("bib_p_single", re.compile(r"\b([Pp])(?:ag)?\.\s*(\d+)\b"),
     lambda m: f"{_match_case(m.group(1), 'pagina')} {m.group(2)}"),
    ("bib_vol", re.compile(r"\b([Vv])ol\.\s*(?=\d)"), lambda m: _match_case(m.group(1), "volume ")),
    ("bib_num", re.compile(r"\b([Nn])\.\s*(?=\d)"), lambda m: _match_case(m.group(1), "numero ")),
    ("bib_cap", re.compile(r"\b([Cc])ap\.\s*(?=\d)"), lambda m: _match_case(m.group(1), "capitolo ")),
    ("bib_fig", re.compile(r"\b([Ff])ig\.\s*(?=\d)"), lambda m: _match_case(m.group(1), "figura ")),
    ("bib_art", re.compile(r"\b([Aa])rt\.\s*(?=\d)"), lambda m: _match_case(m.group(1), "articolo ")),
    ("bib_tab", re.compile(r"\b([Tt])ab\.\s*(?=\d)"), lambda m: _match_case(m.group(1), "tabella ")),
    ("bib_par", re.compile(r"\b([Pp])ar\.\s*(?=\d)"), lambda m: _match_case(m.group(1), "paragrafo ")),
    ("bib_sez", re.compile(r"\b([Ss])ez\.\s*(?=\d)"), lambda m: _match_case(m.group(1), "sezione ")),
    ("bib_es", re.compile(r"\b([Ee])s\.\s*(?=\d)"), lambda m: _match_case(m.group(1), "esempio ")),
    ("elision_s_apre", re.compile(r"\b([Ss])[’']apre\b"), lambda m: f"{m.group(1)}i apre"),
]


def _normalize_it(text, mappings, *, expand_units=True, expand_roman=True):
    s = text

    # 1. Bibliographic & editorial
    for rname, pat, fn in _IT_BIB_RULES:
        s = _apply_rule(s, pat, fn, rname, mappings)

    # 2. Professional titles (before Roman so "Cap. Riva" is not confused with "Cap. IV")
    for rname, pat, fn in _IT_TITLES:
        s = _apply_rule(s, pat, fn, rname, mappings)

    # 3. Context-aware strict uppercase Roman numerals
    if expand_roman:
        def _it_rom(m):
            prefix, rom = m.group(1), m.group(2)
            val = strict_roman_to_int(rom)
            if val is None:
                return m.group(0)
            p_low = prefix.casefold()
            expanded_prefix = _match_case(prefix, _IT_ROMAN_ABBR_EXPAND[p_low]) if p_low in _IT_ROMAN_ABBR_EXPAND else prefix
            fem = p_low in _IT_ROMAN_FEM
            return f"{expanded_prefix} {it_ordinal(val, feminine=fem)}"
        s = _apply_rule(s, _RE_IT_ROMAN, _it_rom, "roman_numeral_context", mappings)

    # 4. Era markers (a.C. / d.C.)
    s = _apply_rule(s, re.compile(r"\b(\d+)\s+a\.C\."), lambda m: f"{it_cardinal(int(m.group(1)))} avanti Cristo", "era_bc", mappings)
    s = _apply_rule(s, re.compile(r"\b(\d+)\s+d\.C\."), lambda m: f"{it_cardinal(int(m.group(1)))} dopo Cristo", "era_ad", mappings)

    # 5. Dates DD/MM/YYYY
    def _it_date(m):
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if not (1 <= d <= 31 and 1 <= mo <= 12):
            return m.group(0)
        day_w = "primo" if d == 1 else it_cardinal(d)
        return f"{day_w} {_IT_MONTHS[mo - 1]} {it_cardinal(y)}"
    s = _apply_rule(s, re.compile(r"(?<![0-9.])(\d{1,2})/(\d{1,2})/(\d{4})(?![0-9]|\.\d)"), _it_date, "date_it", mappings)

    # 5b. Atomic ISO-8601 dates: YYYY-MM-DD
    def _it_iso_date(m):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if not (1 <= mo <= 12 and 1 <= d <= 31):
            return m.group(0)
        day_w = "primo" if d == 1 else it_cardinal(d)
        return f"{day_w} {_IT_MONTHS[mo - 1]} {it_cardinal(y)}"
    s = _apply_rule(s, re.compile(r"(?<![0-9\-])(\d{4})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])(?![0-9\-])"), _it_iso_date, "date_iso_it", mappings)

    # 5c. Phone numbers & leading-zero identifiers (preserve digit-by-digit identity, never drop leading zeros!)
    def _it_digits(digit_str):
        return " ".join(_IT_UNITS[int(ch)] for ch in digit_str if ch.isdigit())

    s = _apply_rule(
        s,
        re.compile(r"(?<![0-9A-Za-z])(0\d{1,3})\s+(\d{6,8})(?![0-9A-Za-z])"),
        lambda m: f"{_it_digits(m.group(1))} {_it_digits(m.group(2))}",
        "phone_number_it",
        mappings,
    )
    s = _apply_rule(
        s,
        re.compile(r"(?<![0-9A-Za-z.,:])(0\d+)(?![0-9A-Za-z:]|[.,]\d)"),
        lambda m: _it_digits(m.group(1)),
        "leading_zero_id_it",
        mappings,
    )

    # 5d. Compact arithmetic equations (e.g. 10-3=7, 10+3=13) before intervals/numbers
    s = _apply_rule(
        s,
        re.compile(r"(?<![A-Za-z0-9.,])(\d+)\s*([-+])\s*(\d+)\s*=\s*(\d+)(?![A-Za-z0-9]|[.,]\d)"),
        lambda m: f"{it_cardinal(int(m.group(1)))} {'meno' if m.group(2) == '-' else 'più'} {it_cardinal(int(m.group(3)))} uguale {it_cardinal(int(m.group(4)))}",
        "compact_equation_it",
        mappings,
    )

    # 6. Decades: anni '80
    s = _apply_rule(s, re.compile(r"\banni\s+['’](\d0)\b", re.IGNORECASE),
                    lambda m: f"anni {it_cardinal(int(m.group(1)))}", "decade_it", mappings)

    # 7. Times HH:MM (require 2-digit hour OR explicit clock cue so citations like "Matteo 5:17" are NEVER corrupted!)
    _IT_TIME_CUE = re.compile(r"(?:alle|all['’]|ore|dalle|verso\s+le|fino\s+alle)\s*$", re.IGNORECASE)
    def _it_time(m):
        h_raw, mi_raw = m.group(1), m.group(2)
        h, mi = int(h_raw), int(mi_raw)
        if h > 23 or mi > 59:
            return m.group(0)
        before = m.string[max(0, m.start() - 16):m.start()]
        if len(h_raw) == 1 and not _IT_TIME_CUE.search(before):
            return m.group(0)
        h_w = "una" if h == 1 else it_cardinal(h)
        if mi == 0:
            return h_w
        return f"{h_w} e {it_cardinal(mi)}"
    s = _apply_rule(s, re.compile(r"(?<![0-9:])([01]?\d|2[0-3]):([0-5]\d)(?![0-9:])"), _it_time, "time_it", mappings)

    # 8. Scientific notation (before units & standalone numbers)
    s = _apply_rule(s, _RE_SCI_IT, _it_sci, "scientific_notation", mappings)

    # 9. Ordinals with ° / º / ª (excluding °C / °F)
    def _it_ord_sym(m):
        n = int(m.group(1))
        sym = m.group(2)
        return it_ordinal(n, feminine=(sym == "ª"))
    s = _apply_rule(s, re.compile(r"(?<![0-9.,])(\d{1,4})(°|º|ª)(?![CFcfA-Za-z])"), _it_ord_sym, "ordinal_symbol", mappings)

    # 10. Numeric intervals: 1914–1918, 10-15 km, 10–20 €, 5-8 persone
    # 10a. Year ranges 1000..2099
    s = _apply_rule(
        s,
        re.compile(r"\b(1\d{3}|20\d{2})\s*[-–—]\s*(1\d{3}|20\d{2})\b"),
        lambda m: f"{it_cardinal(int(m.group(1)))} {it_cardinal(int(m.group(2)))}",
        "year_interval",
        mappings,
    )
    # 10b. "Tra 5-8" -> "Tra cinque e otto"
    s = _apply_rule(
        s,
        re.compile(r"\b([Tt]ra)\s+(\d+)\s*[-–—]\s*(\d+)\b"),
        lambda m: f"{m.group(1)} {it_cardinal(int(m.group(2)))} e {it_cardinal(int(m.group(3)))}",
        "range_between_it",
        mappings,
    )
    # 10c. Currency intervals: 10–20 €
    s = _apply_rule(
        s,
        re.compile(r"(?<![0-9.,])(\d+)\s*[-–—]\s*(\d+)\s*€"),
        lambda m: f"da {it_cardinal(int(m.group(1)))} a {it_cardinal(int(m.group(2)))} euro",
        "currency_interval_it",
        mappings,
    )
    # 10d. Unit intervals: 10-15 km, 20-20000 Hz
    if expand_units:
        def _it_unit_interval(m):
            a, b, unit = int(m.group(1)), int(m.group(2)), m.group(3)
            _, pl = _IT_UNITS_TABLE[unit]
            return f"da {it_cardinal(a)} a {it_cardinal(b)} {pl}"
        s = _apply_rule(
            s,
            re.compile(rf"(?<![0-9.,])(\d+)\s*[-–—]\s*(\d+)\s*({_IT_UNIT_ALT})(?![A-Za-zÀ-ÖØ-öø-ÿ0-9²³'’])"),
            _it_unit_interval,
            "unit_interval_it",
            mappings,
        )
    # 10e. Generic intervals before nouns: 20–30 minuti, 2-3 ore
    s = _apply_rule(
        s,
        re.compile(r"(?<![0-9.,\-])(\d+)\s*[-–—]\s*(\d+)(?=\s+[a-zà-öø-ÿ])"),
        lambda m: f"da {it_cardinal(int(m.group(1)))} a {it_cardinal(int(m.group(2)))}",
        "numeric_interval_it",
        mappings,
    )

    # 11. Currencies (€, $, £) — atomic 1- or 2-digit fractional cents (12,5 € -> 50 centesimi)
    def _it_cur_fmt(sign, int_s, cent_s, sing, plur, cent_sing, cent_plur, fem=False):
        n = int(int_s.replace(".", ""))
        c = int(cent_s.ljust(2, "0")) if cent_s else 0
        prefix = "meno " if sign in ("-", "−") else ""
        if n == 1:
            unit_w = ("una " if fem else "un ") + sing
        else:
            unit_w = f"{it_cardinal(n)} {plur}"
        res = f"{prefix}{unit_w}"
        if c:
            c_w = f"un {cent_sing}" if c == 1 else f"{it_cardinal(c)} {cent_plur}"
            res += f" e {c_w}"
        return res

    s = _apply_rule(
        s,
        re.compile(r"(?<![A-Za-z0-9])([-−])?€\s*(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?(?![0-9])"),
        lambda m: _it_cur_fmt(m.group(1), m.group(2), m.group(3), "euro", "euro", "centesimo", "centesimi"),
        "currency_eur_pre",
        mappings,
    )
    s = _apply_rule(
        s,
        re.compile(r"(?<![A-Za-z0-9])([-−])?(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?\s*€"),
        lambda m: _it_cur_fmt(m.group(1), m.group(2), m.group(3), "euro", "euro", "centesimo", "centesimi"),
        "currency_eur_post",
        mappings,
    )
    s = _apply_rule(
        s,
        re.compile(r"(?<![A-Za-z0-9])([-−])?(\d{1,3}(?:\.\d{3})+|\d+),(\d{1,2})\s+euro\b", re.IGNORECASE),
        lambda m: _it_cur_fmt(m.group(1), m.group(2), m.group(3), "euro", "euro", "centesimo", "centesimi"),
        "currency_eur_word_dec",
        mappings,
    )
    s = _apply_rule(
        s,
        re.compile(r"(?<![A-Za-z0-9])([-−])?\$\s*(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?(?![0-9])"),
        lambda m: _it_cur_fmt(m.group(1), m.group(2), m.group(3), "dollaro", "dollari", "centesimo", "centesimi"),
        "currency_usd",
        mappings,
    )
    s = _apply_rule(
        s,
        re.compile(r"(?<![A-Za-z0-9])([-−])?£\s*(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?(?![0-9])"),
        lambda m: _it_cur_fmt(m.group(1), m.group(2), m.group(3), "sterlina", "sterline", "centesimo", "centesimi", fem=True),
        "currency_gbp",
        mappings,
    )

    # 12. Percentages
    def _it_pct(m):
        sign, int_s, frac_s = m.group(1), m.group(2), m.group(3)
        pre = "meno " if sign in ("-", "−") else ("più " if sign == "+" else "")
        num = it_decimal(int_s, frac_s) if frac_s else it_cardinal(int(int_s.replace(".", "")))
        return f"{pre}{num} per cento"
    s = _apply_rule(
        s,
        re.compile(r"(?<![A-Za-z0-9.,])([-−+])?(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d+))?\s*%"),
        _it_pct,
        "percentage_it",
        mappings,
    )

    # 13. Measurement units (case-sensitive, singular/plural)
    if expand_units:
        def _it_unit(m):
            sign, int_s, frac_s, unit = m.group(1), m.group(2), m.group(3), m.group(4)
            sing, plur = _IT_UNITS_TABLE[unit]
            pre = "meno " if sign in ("-", "−") else ("più " if sign == "+" else "")
            if not frac_s and int_s == "1":
                if sing == "ora":
                    return f"{pre}un'ora"
                return f"{pre}un {sing}"
            num = it_decimal(int_s, frac_s) if frac_s else it_cardinal(int(int_s.replace(".", "")))
            return f"{pre}{num} {plur}"
        s = _apply_rule(s, _RE_IT_UNIT, _it_unit, "measurement_unit", mappings)
        # Standalone unit after scientific notation: "all'ottava m/s"
        s = _apply_rule(s, re.compile(r"\bm/s\b"), lambda _: "metri al secondo", "measurement_unit_compound", mappings)

    # 14. Fractions (Unicode & simple a/b where denominator 2..10)
    for sym, rep in _IT_FRAC_UNICODE.items():
        if sym in s:
            s = _apply_rule(s, re.compile(re.escape(sym)), lambda _, r=rep: r, "fraction_unicode", mappings)

    def _it_frac(m):
        num, den = int(m.group(1)), int(m.group(2))
        if den not in _IT_FRAC_DENOM:
            return m.group(0)
        sing, plur = _IT_FRAC_DENOM[den]
        return f"un {sing}" if num == 1 else f"{it_cardinal(num)} {plur}"
    s = _apply_rule(s, re.compile(r"(?<![0-9/])(\d{1,2})/(\d{1,2})(?![0-9/])"), _it_frac, "fraction_slash", mappings)

    # 15. Mathematical operators & symbols
    _IT_MATH_OPS = [
        ("math_neq", re.compile(r"\s*≠\s*"), " diverso da "),
        ("math_approx", re.compile(r"\s*≈\s*"), " circa uguale a "),
        ("math_leq", re.compile(r"\s*≤\s*"), " minore o uguale a "),
        ("math_geq", re.compile(r"\s*≥\s*"), " maggiore o uguale a "),
        ("math_lt", re.compile(r"(?<=\S)\s*<\s*(?=\S)"), " minore di "),
        ("math_gt", re.compile(r"(?<=\S)\s*>\s*(?=\S)"), " maggiore di "),
        ("math_mul", re.compile(r"(?<=\S)\s*×\s*(?=\S)"), " per "),
        ("math_div", re.compile(r"(?<=\S)\s*÷\s*(?=\S)"), " diviso "),
        ("math_eq", re.compile(r"(?<=\S)\s*=\s*(?=\S)"), " uguale "),
        ("math_plus", re.compile(r"(?<=\S)\s+\+\s+(?=\S)"), " più "),
        ("math_minus", re.compile(r"(?<=\S)\s+-\s+(?=\S)"), " meno "),
        ("math_pi", re.compile(r"(?<![A-Za-zÀ-ÖØ-öø-ÿ])π(?![A-Za-zÀ-ÖØ-öø-ÿ])"), "pi greco"),
    ]
    for rname, pat, rep in _IT_MATH_OPS:
        s = _apply_rule(s, pat, lambda _, r=rep: r, rname, mappings)

    # 16. Standalone signed/unsigned decimals & cardinals
    # CRITICAL GUARD: never match digits attached to letters (5G, 4K, A4, M2, v2.04)
    # or version numbers (x.y where not a thousands group like 1.000).
    def _it_num(m):
        sign, int_s, frac_s = m.group(1), m.group(2), m.group(3)
        pre = "meno " if sign in ("-", "−") else ("più " if sign == "+" else "")
        if frac_s is not None:
            return pre + it_decimal(int_s, frac_s)
        val = int(int_s.replace(".", ""))
        # Guard bare port numbers / codes if preceded by "porta " / "file " / "versione " / "release " / "codice "
        start = m.start()
        ctx = m.string[max(0, start - 15):start].casefold()
        if any(w in ctx for w in ("versione ", "release ", "file ", "porta ", "codice ")):
            return m.group(0)
        return pre + it_cardinal(val)

    s = _apply_rule(
        s,
        re.compile(
            r"(?<![A-Za-zÀ-ÖØ-öø-ÿ0-9.,/:])([-−+])?(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d+))?(?![A-Za-zÀ-ÖØ-öø-ÿ0-9/:]|[.,]\d)"
        ),
        _it_num,
        "cardinal_decimal_it",
        mappings,
    )

    return " ".join(s.split())


# ---------------------------------------------------------------------------
# 8. English compilation pipeline
# ---------------------------------------------------------------------------
_EN_TITLES = [
    ("title_dr", re.compile(r"\bDr\.(?=\s+[A-Z])"), lambda _: "Doctor"),
    ("title_prof", re.compile(r"\bProf\.(?=\s+[A-Z])"), lambda _: "Professor"),
    ("title_mr", re.compile(r"\bMr\.(?=\s+[A-Z])"), lambda _: "Mister"),
    ("title_mrs", re.compile(r"\bMrs\.(?=\s+[A-Z])"), lambda _: "Missus"),
    ("title_st", re.compile(r"\bSt\.(?=\s+[A-Z])"), lambda _: "Saint"),
    ("title_jr", re.compile(r"\bJr\."), lambda _: "Junior"),
    ("title_sr", re.compile(r"\bSr\."), lambda _: "Senior"),
    ("title_vs", re.compile(r"\bvs\.", re.IGNORECASE), lambda _: "versus"),
    ("title_gen", re.compile(r"\bGen\.(?=\s+[A-Z])"), lambda _: "General"),
    ("title_col", re.compile(r"\bCol\.(?=\s+[A-Z])"), lambda _: "Colonel"),
    ("title_capt", re.compile(r"\bCapt\.(?=\s+[A-Z])"), lambda _: "Captain"),
    ("title_lt", re.compile(r"\bLt\.(?=\s+[A-Z])"), lambda _: "Lieutenant"),
    ("title_sen", re.compile(r"\bSen\.(?=\s+[A-Z])"), lambda _: "Senator"),
    ("title_gov", re.compile(r"\bGov\.(?=\s+[A-Z])"), lambda _: "Governor"),
    ("title_rev", re.compile(r"\bRev\.(?=\s+[A-Z])"), lambda _: "Reverend"),
]

_EN_BIB_RULES = [
    ("editorial_ellipsis", _RE_EDITORIAL_ELLIPSIS, lambda _: ""),
    ("editorial_par", _RE_EDITORIAL_PAR, lambda m: f"Paragraph {m.group(1)}"),
    ("bib_pp_range", re.compile(r"\b([Pp])p\.\s*(\d+)\s*[-–—]\s*(\d+)\b"),
     lambda m: f"{_match_case(m.group(1), 'pages')} {m.group(2)} to {_expand_page_range(m.group(2), m.group(3))}"),
    ("bib_p_single", re.compile(r"\b([Pp])\.\s*(\d+)\b"),
     lambda m: f"{_match_case(m.group(1), 'page')} {m.group(2)}"),
    ("bib_vol", re.compile(r"\b([Vv])ol\.\s*(?=\d)"), lambda m: _match_case(m.group(1), "volume ")),
    ("bib_no", re.compile(r"\b([Nn])o\.\s*(?=\d)"), lambda m: _match_case(m.group(1), "number ")),
    ("bib_ch", re.compile(r"\b([Cc])h\.\s*(?=\d)"), lambda m: _match_case(m.group(1), "chapter ")),
    ("bib_fig", re.compile(r"\b([Ff])ig\.\s*(?=\d)"), lambda m: _match_case(m.group(1), "figure ")),
    ("bib_sec", re.compile(r"\b([Ss])ec\.\s*(?=\d)"), lambda m: _match_case(m.group(1), "section ")),
    # CRITICAL GUARD: "ed." only expands when lowercase (never "Ed. Smith"!)
    ("bib_ed", re.compile(r"\bed\.(?!\s+[A-Z])"), lambda _: "edition"),
    ("bib_trans", re.compile(r"\btrans\."), lambda _: "translated"),
    ("bib_etc", re.compile(r"\betc\."), lambda _: "etcetera"),
    ("bib_cf", re.compile(r"\bcf\."), lambda _: "compare"),
    ("bib_eg", re.compile(r"\be\.g\."), lambda _: "for example"),
    ("bib_ie", re.compile(r"\bi\.e\."), lambda _: "that is"),
]

_EN_ROMAN_ABBR_EXPAND = {"vol.": "volume", "ch.": "chapter", "sec.": "section"}


def _normalize_en(text, mappings, *, expand_units=True, expand_roman=True):
    s = text

    # 1. Bibliographic & editorial
    for rname, pat, fn in _EN_BIB_RULES:
        s = _apply_rule(s, pat, fn, rname, mappings)

    # 2. Professional titles (before Roman)
    for rname, pat, fn in _EN_TITLES:
        s = _apply_rule(s, pat, fn, rname, mappings)

    # 3. Context-aware strict uppercase Roman numerals
    if expand_roman:
        def _is_en_pronoun_i(m, prefix, rom, nxt):
            if rom != "I":
                return False
            if prefix.casefold() == "world war":
                return False
            # Relative clause with determiner: "The part I ...", "The volume I ..."
            before = m.string[max(0, m.start() - 16):m.start()]
            if _EN_PRECEDING_DETERMINER.search(before):
                return True
            if not nxt:
                return False
            nxt_low = nxt.casefold()
            if nxt_low in _EN_ROMAN_I_ALLOWED_NEXT:
                return False
            # 3rd-person singular verbs end in 's' (opens, begins, sets, takes, reveals)
            if len(nxt_low) >= 3 and nxt_low.endswith("s") and not nxt_low.endswith(("ss", "us", "is")):
                return False
            # Any other bare/past verb (chose, discovered, recalled, finished, read, saw, wrote, etc.) -> pronoun I!
            return True

        def _en_rom_monarch(m):
            prefix, rom, nxt = m.group(1), m.group(2), m.group(3)
            if rom == "I":
                before = m.string[max(0, m.start() - 16):m.start()]
                if _EN_PRECEDING_DETERMINER.search(before):
                    return m.group(0)
            val = strict_roman_to_int(rom)
            if val is None:
                return m.group(0)
            tail = f" {nxt}" if nxt else ""
            return f"{prefix} the {en_ordinal(val)}{tail}"

        def _en_rom_struct(m):
            prefix, rom, nxt = m.group(1), m.group(2), m.group(3)
            if _is_en_pronoun_i(m, prefix, rom, nxt):
                return m.group(0)
            val = strict_roman_to_int(rom)
            if val is None:
                return m.group(0)
            p_low = prefix.casefold()
            exp_p = _match_case(prefix, _EN_ROMAN_ABBR_EXPAND[p_low]) if p_low in _EN_ROMAN_ABBR_EXPAND else prefix
            tail = f" {nxt}" if nxt else ""
            return f"{exp_p} {en_cardinal(val)}{tail}"

        s = _apply_rule(s, _RE_EN_ROMAN_MONARCH, _en_rom_monarch, "roman_numeral_monarch", mappings)
        s = _apply_rule(s, _RE_EN_ROMAN_STRUCT, _en_rom_struct, "roman_numeral_context", mappings)

    # 4. Dates: "Jan. 5, 1984", "July 4, 1776", "Mar. 15, 44 BC"
    def _en_month_date(m):
        mon_raw, day_s, year_s, era = m.group(1), m.group(2), m.group(3), m.group(4)
        mon = _EN_MONTH_ABBR.get(mon_raw.casefold(), mon_raw)
        day_w = en_ordinal(int(day_s))
        y_n = int(year_s)
        y_w = en_year(y_n) if (1000 <= y_n <= 2099 and not era) else en_cardinal(y_n)
        era_s = f" {era}" if era else ""
        return f"{mon} {day_w}, {y_w}{era_s}"

    s = _apply_rule(
        s,
        re.compile(rf"\b((?:Jan|Feb|Mar|Apr|Aug|Sept|Sep|Oct|Nov|Dec)\.|{_EN_MONTH_NAMES})\s+(\d{{1,2}}),\s*(\d{{1,4}})(?:\s+(BC|AD))?\b"),
        _en_month_date,
        "date_en",
        mappings,
    )

    # 4b. Atomic ISO-8601 dates: YYYY-MM-DD
    def _en_iso_date(m):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if not (1 <= mo <= 12 and 1 <= d <= 31):
            return m.group(0)
        return f"{_EN_MONTHS[mo - 1]} {en_ordinal(d)}, {en_cardinal(y)}"
    s = _apply_rule(s, re.compile(r"(?<![0-9\-])(\d{4})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])(?![0-9\-])"), _en_iso_date, "date_iso_en", mappings)

    # 4c. Phone numbers & leading-zero identifiers (preserve digit-by-digit identity!)
    def _en_digits(digit_str):
        return " ".join(_EN_UNITS[int(ch)] for ch in digit_str if ch.isdigit())

    s = _apply_rule(
        s,
        re.compile(r"(?<![0-9A-Za-z])(0\d{1,3})\s+(\d{6,8})(?![0-9A-Za-z])"),
        lambda m: f"{_en_digits(m.group(1))} {_en_digits(m.group(2))}",
        "phone_number_en",
        mappings,
    )
    s = _apply_rule(
        s,
        re.compile(r"(?<![0-9A-Za-z.,:])(0\d+)(?![0-9A-Za-z:]|[.,]\d)"),
        lambda m: _en_digits(m.group(1)),
        "leading_zero_id_en",
        mappings,
    )

    # 4d. Compact arithmetic equations (e.g. 10-3=7, 10+3=13) before intervals/numbers
    s = _apply_rule(
        s,
        re.compile(r"(?<![A-Za-z0-9.,])(\d+)\s*([-+])\s*(\d+)\s*=\s*(\d+)(?![A-Za-z0-9]|[.,]\d)"),
        lambda m: f"{en_cardinal(int(m.group(1)))} {'minus' if m.group(2) == '-' else 'plus'} {en_cardinal(int(m.group(3)))} equals {en_cardinal(int(m.group(4)))}",
        "compact_equation_en",
        mappings,
    )

    # 5. Decades: 1980s -> nineteen eighties
    def _en_decade(m):
        century, dec = int(m.group(1)), int(m.group(2))
        dec_names = {0: "hundreds", 20: "twenties", 30: "thirties", 40: "forties",
                     50: "fifties", 60: "sixties", 70: "seventies", 80: "eighties", 90: "nineties"}
        if dec in dec_names:
            return f"{en_cardinal(century)} {dec_names[dec]}"
        return m.group(0)
    s = _apply_rule(s, re.compile(r"\b(1\d|20)([2-9]0)s\b"), _en_decade, "decade_en", mappings)

    # 6. Times: H:MM AM/PM and 24h HH:MM
    def _en_time_ampm(m):
        h, mi, ap = int(m.group(1)), int(m.group(2)), m.group(3)
        if h > 12 or mi > 59:
            return m.group(0)
        if mi == 0:
            return f"{en_cardinal(h)} {ap}"
        if mi < 10:
            return f"{en_cardinal(h)} oh {_EN_UNITS[mi]} {ap}"
        return f"{en_cardinal(h)} {en_cardinal(mi)} {ap}"

    s = _apply_rule(s, re.compile(r"\b(\d{1,2}):([0-5]\d)\s*(AM|PM)\b"), _en_time_ampm, "time_en_ampm", mappings)

    def _en_time_24(m):
        h, mi = int(m.group(1)), int(m.group(2))
        if h > 23 or mi > 59:
            return m.group(0)
        if mi == 0:
            return f"{en_cardinal(h)} hundred" if h >= 13 else f"{en_cardinal(h)} o'clock"
        if mi < 10:
            return f"{en_cardinal(h)} oh {_EN_UNITS[mi]}"
        return f"{en_cardinal(h)} {en_cardinal(mi)}"

    s = _apply_rule(s, re.compile(r"(?<![0-9:])([01]\d|2[0-3]):([0-5]\d)(?![0-9:])"), _en_time_24, "time_en_24", mappings)

    # 7. Scientific notation
    s = _apply_rule(s, _RE_SCI_EN, _en_sci, "scientific_notation", mappings)

    # 8. Ordinals: 1st, 2nd, 3rd, 21st, 100th
    s = _apply_rule(s, re.compile(r"\b(\d+)(?:st|nd|rd|th)\b"), lambda m: en_ordinal(int(m.group(1))), "ordinal_en", mappings)

    # 9. Intervals: 1914–1918, $10–20, 10-15 km, 20–30 minutes
    s = _apply_rule(
        s,
        re.compile(r"\b(1\d{3}|20\d{2})\s*[-–—]\s*(1\d{3}|20\d{2})\b"),
        lambda m: f"{en_year(int(m.group(1)))} to {en_year(int(m.group(2)))}",
        "year_interval_en",
        mappings,
    )
    s = _apply_rule(
        s,
        re.compile(r"\$(\d+)\s*[-–—]\s*(\d+)\b"),
        lambda m: f"{en_cardinal(int(m.group(1)))} to {en_cardinal(int(m.group(2)))} dollars",
        "currency_interval_en",
        mappings,
    )
    if expand_units:
        def _en_unit_interval(m):
            a, b, unit = int(m.group(1)), int(m.group(2)), m.group(3)
            _, pl = _EN_UNITS_TABLE[unit]
            return f"{en_cardinal(a)} to {en_cardinal(b)} {pl}"
        s = _apply_rule(
            s,
            re.compile(rf"(?<![0-9.,])(\d+)\s*[-–—]\s*(\d+)\s*({_EN_UNIT_ALT})(?![A-Za-z0-9²³])"),
            _en_unit_interval,
            "unit_interval_en",
            mappings,
        )
    s = _apply_rule(
        s,
        re.compile(r"(?<![A-Za-z0-9.,\-])(\d+)\s*[-–—]\s*(\d+)(?=\s+[a-z])"),
        lambda m: f"{en_cardinal(int(m.group(1)))} to {en_cardinal(int(m.group(2)))}",
        "numeric_interval_en",
        mappings,
    )

    # 10. Currencies ($, €, £) — atomic 1- or 2-digit fractional cents ($12.5 -> 50 cents)
    def _en_cur_fmt(sign, int_s, cent_s, sing, plur, c_sing, c_plur):
        n = int(int_s.replace(",", ""))
        c = int(cent_s.ljust(2, "0")) if cent_s else 0
        pre = "minus " if sign in ("-", "−") else ""
        if n == 0 and c > 0:
            cw = f"one {c_sing}" if c == 1 else f"{en_cardinal(c)} {c_plur}"
            return f"{pre}{cw}"
        mw = f"one {sing}" if n == 1 else f"{en_cardinal(n)} {plur}"
        res = f"{pre}{mw}"
        if c:
            cw = f"one {c_sing}" if c == 1 else f"{en_cardinal(c)} {c_plur}"
            res += f" and {cw}"
        return res

    s = _apply_rule(
        s,
        re.compile(r"(?<![A-Za-z0-9])([-−])?\$\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?(?![0-9])"),
        lambda m: _en_cur_fmt(m.group(1), m.group(2), m.group(3), "dollar", "dollars", "cent", "cents"),
        "currency_usd",
        mappings,
    )
    s = _apply_rule(
        s,
        re.compile(r"(?<![A-Za-z0-9])([-−])?€\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?(?![0-9])"),
        lambda m: _en_cur_fmt(m.group(1), m.group(2), m.group(3), "euro", "euros", "cent", "cents"),
        "currency_eur",
        mappings,
    )
    s = _apply_rule(
        s,
        re.compile(r"(?<![A-Za-z0-9])([-−])?£\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?(?![0-9])"),
        lambda m: _en_cur_fmt(m.group(1), m.group(2), m.group(3), "pound", "pounds", "penny", "pence"),
        "currency_gbp",
        mappings,
    )

    # 11. Percentages
    def _en_pct(m):
        sign, int_s, frac_s = m.group(1), m.group(2), m.group(3)
        pre = "minus " if sign in ("-", "−") else ("plus " if sign == "+" else "")
        num = en_decimal(int_s, frac_s) if frac_s else en_cardinal(int(int_s.replace(",", "")))
        return f"{pre}{num} percent"
    s = _apply_rule(
        s,
        re.compile(r"(?<![A-Za-z0-9.,])([-−+])?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s*%"),
        _en_pct,
        "percentage_en",
        mappings,
    )

    # 12. Measurement units
    if expand_units:
        def _en_unit(m):
            sign, int_s, frac_s, unit = m.group(1), m.group(2), m.group(3), m.group(4)
            sing, plur = _EN_UNITS_TABLE[unit]
            pre = "minus " if sign in ("-", "−") else ("plus " if sign == "+" else "")
            if not frac_s and int_s == "1":
                return f"{pre}one {sing}"
            num = en_decimal(int_s, frac_s) if frac_s else en_cardinal(int(int_s.replace(",", "")))
            return f"{pre}{num} {plur}"
        s = _apply_rule(s, _RE_EN_UNIT, _en_unit, "measurement_unit", mappings)
        s = _apply_rule(s, re.compile(r"\bm/s\b"), lambda _: "meters per second", "measurement_unit_compound", mappings)

    # 13. Fractions
    for sym, rep in _EN_FRAC_UNICODE.items():
        if sym in s:
            s = _apply_rule(s, re.compile(re.escape(sym)), lambda _, r=rep: r, "fraction_unicode", mappings)

    def _en_frac(m):
        num, den = int(m.group(1)), int(m.group(2))
        if den not in _EN_FRAC_DENOM:
            return m.group(0)
        sing, plur = _EN_FRAC_DENOM[den]
        return f"one {sing}" if num == 1 else f"{en_cardinal(num)} {plur}"
    s = _apply_rule(s, re.compile(r"(?<![0-9/])(\d{1,2})/(\d{1,2})(?![0-9/])"), _en_frac, "fraction_slash", mappings)

    # 14. Math operators
    _EN_MATH_OPS = [
        ("math_neq", re.compile(r"\s*≠\s*"), " not equal to "),
        ("math_approx", re.compile(r"\s*≈\s*"), " approximately equals "),
        ("math_leq", re.compile(r"\s*≤\s*"), " less than or equal to "),
        ("math_geq", re.compile(r"\s*≥\s*"), " greater than or equal to "),
        ("math_lt", re.compile(r"(?<=\S)\s*<\s*(?=\S)"), " less than "),
        ("math_gt", re.compile(r"(?<=\S)\s*>\s*(?=\S)"), " greater than "),
        ("math_mul", re.compile(r"(?<=\S)\s*×\s*(?=\S)"), " times "),
        ("math_div", re.compile(r"(?<=\S)\s*÷\s*(?=\S)"), " divided by "),
        ("math_eq", re.compile(r"(?<=\S)\s*=\s*(?=\S)"), " equals "),
        ("math_plus", re.compile(r"(?<=\S)\s+\+\s+(?=\S)"), " plus "),
        ("math_minus", re.compile(r"(?<=\S)\s+-\s+(?=\S)"), " minus "),
        ("math_pi", re.compile(r"(?<![A-Za-z])π(?![A-Za-z])"), "pi"),
    ]
    for rname, pat, rep in _EN_MATH_OPS:
        s = _apply_rule(s, pat, lambda _, r=rep: r, rname, mappings)

    # 15. Historical years preceded by "In " / "in "
    s = _apply_rule(
        s,
        re.compile(r"\b([Ii]n)\s+(1\d{3}|20\d{2})\b"),
        lambda m: f"{m.group(1)} {en_year(int(m.group(2)))}",
        "year_en",
        mappings,
    )

    # 16. Standalone signed/unsigned decimals & cardinals
    def _en_num(m):
        sign, int_s, frac_s = m.group(1), m.group(2), m.group(3)
        start = m.start()
        ctx = m.string[max(0, start - 15):start].casefold()
        if any(w in ctx for w in ("version ", "release ", "build ", "code ", "port ")):
            return m.group(0)
        pre = "minus " if sign in ("-", "−") else ("plus " if sign == "+" else "")
        if frac_s is not None:
            return pre + en_decimal(int_s, frac_s)
        return pre + en_cardinal(int(int_s.replace(",", "")))

    s = _apply_rule(
        s,
        re.compile(
            r"(?<![A-Za-z0-9.,/\-:])([-−+])?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(?![A-Za-z0-9/:]|[.,]\d)"
        ),
        _en_num,
        "cardinal_decimal_en",
        mappings,
    )

    return " ".join(s.split())


# ---------------------------------------------------------------------------
# 9. Public API & Config Fingerprint
# ---------------------------------------------------------------------------
def normalizer_v2_fingerprint(language="it", *, expand_units=True, expand_roman=True):
    payload = {
        "version": NORMALIZER_V2_VERSION,
        "language": "it" if str(language).casefold().startswith("it") else "en",
        "expand_units": bool(expand_units),
        "expand_roman": bool(expand_roman),
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    return {"version": NORMALIZER_V2_VERSION, "fingerprint": digest, "config": payload}


def detect_ambiguities_v2(text, language="it"):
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


def compile_for_narration_v2(original_source, language="it", *, expand_units=True, expand_roman=True):
    """Compile original text into 4 traceable representations with zero-corruption guards."""
    lang = "it" if str(language).casefold().startswith("it") else "en"
    fp = normalizer_v2_fingerprint(lang, expand_units=expand_units, expand_roman=expand_roman)
    canonical = clean_pdf_artifacts(original_source)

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
            "normalizer": fp,
        }

    mappings = []
    if canonical != lexical_projection(original_source):
        mappings.append({
            "rule": "pdf_typographic_cleanup",
            "original": lexical_projection(original_source),
            "replacement": canonical,
        })

    if lang == "it":
        spoken = _normalize_it(canonical, mappings, expand_units=expand_units, expand_roman=expand_roman)
    else:
        spoken = _normalize_en(canonical, mappings, expand_units=expand_units, expand_roman=expand_roman)

    return {
        "original_source": original_source,
        "canonical_text": canonical,
        "spoken_representation": spoken,
        "voxtral_input": spoken,
        "non_speech": None,
        "mappings": mappings,
        "ambiguities": detect_ambiguities_v2(canonical, lang),
        "foreign_segments": detect_foreign_segments(canonical, lang),
        "bilingual_pair": has_bilingual_translation_pair(canonical, lang),
        "normalizer": fp,
    }
