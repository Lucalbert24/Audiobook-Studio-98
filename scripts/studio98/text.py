"""Text projection and file receipts shared by the Studio pipeline."""
import hashlib
import json
import os
import re
import unicodedata


ABBREVIATIONS = frozenset("dott dott.ssa prof prof.ssa sig sig.ra ing avv pag pp cap fig vol art cfr ecc es dr".split())


WORD = re.compile(r"[^\W_]+", re.UNICODE)


def tokens(text):
    return WORD.findall(unicodedata.normalize("NFKC", text).casefold())


def atomic_json(path, value):
    pending = path.with_suffix(path.suffix + ".tmp")
    with pending.open("w", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, sort_keys=True, allow_nan=False)
        file.write("\n")
        file.flush()
        os.fsync(file.fileno())
    pending.replace(path)


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def lexical_projection(text):
    return re.sub(r"\s+", " ", text).strip()


def boundary_priority(text, cut):
    left = text[:cut].rstrip().rstrip('"”’»)]}')
    if not left:
        return 0
    if left.endswith("."):
        m = re.search(r"([\w.]+)\.$", left)
        if m and (m[1].casefold() in ABBREVIATIONS or len(m[1]) == 1):
            return 0
    if text[:cut].rstrip(" \t").endswith("\n\n"):
        return 7
    if left[-1] in ".!?…":
        return 5
    if left[-1] in ";:":
        return 4
    if left[-1] in ",–—":
        return 2
    return 0


def abbreviation_boundary(text, cut):
    left = text[:cut].rstrip().rstrip('"”’»)]}')
    match = re.search(r"([\w.]+)\.$", left)
    return bool(match and (match[1].casefold() in ABBREVIATIONS or len(match[1]) == 1))
