"""Edit distance for ASR evidence."""
from studio98.text import load_json, tokens


def edit_counts(reference, hypothesis):
    from rapidfuzz.distance import Levenshtein

    left, right = tokens(reference), tokens(hypothesis)
    edits = Levenshtein.editops(left, right)
    counts = {"words": len(left), "substitutions": 0, "insertions": 0, "deletions": 0}
    operations = []
    for edit in edits:
        key = {"replace": "substitutions", "insert": "insertions", "delete": "deletions"}[edit.tag]
        counts[key] += 1
        operations.append({"operation": edit.tag, "source_index": edit.src_pos, "asr_index": edit.dest_pos})
    letters = ["".join(part) for part in (left, right)]
    counts["chars"] = len(letters[0])
    counts["char_edits"] = Levenshtein.distance(*letters)
    counts["repeated_trigrams"] = max(0, repeated(right) - repeated(left))
    return counts, operations


def repeated(words):
    trigrams = list(zip(words, words[1:], words[2:]))
    return len(trigrams) - len(set(trigrams))


def needs_review(row):
    return row["suspect"] or row["deletions"] > 0


def rates(rows):
    names = ("words", "chars", "substitutions", "deletions", "insertions", "char_edits", "repeated_trigrams")
    totals = {key: sum(row[key] for row in rows) for key in names}
    totals["wer"] = sum(totals[key] for key in ("substitutions", "deletions", "insertions")) / max(1, totals["words"])
    totals["cer"] = totals["char_edits"] / max(1, totals["chars"])
    return totals


def verified_quality(directory, manifest):
    from studio98.book import checkpoint
    path = directory / "quality.json"
    if not path.is_file():
        return None
    value = load_json(path)
    if value.get("job") != manifest["id"] or len(value["segments"]) != len(manifest["chunks"]):
        return None
    for row, score in zip(manifest["chunks"], value["segments"]):
        _, receipt = checkpoint(directory, row, manifest["id"])
        if receipt is None or score["id"] != row["id"] or score["wav_sha256"] != receipt["sha256"]:
            return None
    return value
