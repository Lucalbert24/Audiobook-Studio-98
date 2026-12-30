"""Conservative corroboration of defects from frozen waveform and ASR evidence."""
from collections import Counter
from itertools import groupby

from studio98.multilingual import has_bilingual_translation_pair, has_foreign_content
from studio98.nonspeech import classify_non_speech
from studio98.text import tokens


def suspicion(row, flags, *, source_text=None, default_language="it"):
    bilingual = bool(source_text and has_bilingual_translation_pair(source_text, default_language))
    foreign = bool(source_text and has_foreign_content(source_text, default_language))
    rep_limit = 8 if bilingual else 2
    words = row.get("words", 0)
    edit_limit = max(5, .6 * words) if foreign else max(5, .4 * words)
    guard = row.get("source_guard") or {}
    semantic_critical = bool(guard.get("semantic_critical"))
    total_edits = sum(row.get(k, 0) for k in ("insertions", "substitutions", "deletions"))
    short_total_mismatch = bool(0 < words <= 4 and total_edits >= words)
    return bool(flags or semantic_critical or short_total_mismatch or row.get("multiword_deletions")
                or row.get("repeated_trigrams", 0) >= rep_limit or total_edits >= edit_limit)


def omission_runs(indices):
    for _, values in groupby(enumerate(sorted(indices)), lambda pair: pair[1] - pair[0]):
        run = [value for _, value in values]
        if len(run) >= 2:
            yield run


def missing(row):
    return {i for run in row["multiword_deletions"] for i in run}


def complete_transcript(row):
    # A looping or empty recognizer is evidence of uncertainty, not of content.
    spoken = tokens(row["hypothesis"])
    if not spoken or len(spoken) > max(45, row["words"] * 3):
        return None
    return spoken


def repeated_phrases(words, source):
    def trigrams(sequence):
        return Counter(zip(sequence, sequence[1:], sequence[2:]))

    heard = trigrams(words)
    expected = trigrams(source)
    return {phrase for phrase, count in heard.items() if count >= max(3, expected[phrase] + 2)}


def insertion_phrases(row, words, source):
    source_phrases = set(zip(source, source[1:], source[2:], source[3:]))
    inserted = sorted((op["asr_index"], op["source_index"]) for op in row["edit_ops"]
                      if op["operation"] == "insert")
    phrases = []
    for _, group in groupby(enumerate(inserted), lambda pair: pair[1][0] - pair[0]):
        block = [value for _, value in group]
        for offset, (start, anchor) in enumerate(block[:-3]):
            phrase = tuple(words[start:start + 4])
            if phrase not in source_phrases and len(set(phrase)) > 1:
                phrases.append((phrase, anchor))
    return phrases


def content_faults(first, second, source):
    left = complete_transcript(first)
    right = complete_transcript(second)
    if not left or not right:
        return []
    if not source:
        # Without a spoken reference, corroborated extended speech is reviewable
        # but cannot be adjudicated by an automatic replacement.
        overlap = Counter(left) & Counter(right)
        return [{"code": "unscorable_source"}] if len(overlap) >= 4 and sum(overlap.values()) >= 5 else []

    issues = []
    for run in omission_runs(missing(first) & missing(second)):
        start, stop = run[0], run[-1] + 1
        joined = "".join(source[start:stop])
        if not joined or joined in "".join(left) or joined in "".join(right):
            continue  # Joined spellings, elisions and split proper names.
        issues.append({"code": "truncation" if stop == len(source) else "omission",
                       "startWord": start, "endWord": stop})
    if repeated_phrases(left, source) & repeated_phrases(right, source):
        issues.append({"code": "repetition"})
    first_insertions = insertion_phrases(first, left, source)
    second_insertions = insertion_phrases(second, right, source)
    if any(a == b and abs(i - j) <= 1 for a, i in first_insertions for b, j in second_insertions):
        issues.append({"code": "extraneous_speech"})
    return issues


def screening(records, primary, secondary, default_language="it"):
    issues, uncertainty, rate_advisories = [], [], []
    for row in records:
        ident = row["chapter"]
        first, flags = primary[ident], row["flags"]
        source_text = row["text"]
        if not suspicion(first, flags, source_text=source_text, default_language=default_language):
            continue
        acoustic = [flag for flag in flags if flag != "rate"]
        if acoustic:
            issues.append({"chunkId": ident, "code": "audio_quality", "flags": acoustic})
        peer = secondary.get(ident)
        if peer is None:
            issues.append({"chunkId": ident, "code": "missing_peer_evidence"})
            uncertainty.append(ident)
            if "rate" in flags:
                rate_advisories.append(ident)
            continue
        content = content_faults(first, peer, tokens(source_text))
        if (
            not content
            and (first.get("source_guard") or {}).get("semantic_critical")
            and (peer.get("source_guard") or {}).get("semantic_critical")
        ):
            content = [{"code": "semantic_mismatch"}]
        issues.extend({"chunkId": ident, **issue} for issue in content)
        if not content and (
            suspicion(first, [], source_text=source_text, default_language=default_language)
            or suspicion(peer, [], source_text=source_text, default_language=default_language)
        ):
            uncertainty.append(ident)
        if "rate" in flags:
            rate_advisories.append(ident)
    return issues, uncertainty, rate_advisories


def replacement_passes(source, new, new_peer, original, candidate, issues, *, source_text=None, default_language="it"):
    ns = classify_non_speech(source_text or "", default_language) if not source else None
    if ns and ns["action"] == "silence":
        return not candidate["flags"] and candidate.get("attempt") == "deterministic_pause" and candidate["seconds"] >= 0.2
    if ns and ns["action"] == "verbalize":
        expected = tokens(ns["spoken"])
        return (not candidate["flags"] and bool(expected) and
                tokens(new.get("hypothesis", "")) == expected and
                tokens(new_peer.get("hypothesis", "")) == expected)
    if candidate["flags"] or not source or not complete_transcript(new) or not complete_transcript(new_peer):
        return False
    if content_faults(new, new_peer, source):
        return False
    if any(suspicion(result, [], source_text=source_text, default_language=default_language) for result in (new, new_peer)):
        return False  # Require both to clear substantive content screening.
    ratio = candidate["seconds"] / original["seconds"]
    if ratio < .55 or ratio > 1.65:
        return False
    tail_repair = any(
        issue["code"] == "truncation" or (issue["code"] == "omission" and issue.get("endWord", 0) >= len(source) * 0.75)
        for issue in issues
    )
    if ratio < .70:
        return False
    # A repaired missing tail may legitimately be longer than its original.
    return ratio <= (1.50 if tail_repair else 1.30)
