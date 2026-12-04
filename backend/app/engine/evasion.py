"""Evasion analysis for review text (parity with normalize/evasion.ts).

Measures deliberate obfuscation attempts: zero-width characters, homoglyphs,
mixed scripts, bidi controls, leetspeak, letter spacing, elongation and
punctuation noise. Conservative by design so ordinary numeric detail and
enthusiastic prose do not trip the signal.
"""

from __future__ import annotations

import re
import unicodedata

LEET_DIGITS = {
    "0": "o",
    "3": "e",
    "4": "a",
    "5": "s",
    "7": "t",
    "8": "b",
    "9": "g",
    "@": "a",
    "$": "s",
}

VOWELS = re.compile(r"[aeiouy]")
WORD_RE = re.compile(r"[\w@$]+", re.UNICODE)
ELONGATION_RE = re.compile(r"([a-z])\1{2,}", re.IGNORECASE)
SPACED_LETTERS_RE = re.compile(r"\b(?:[a-z]\s){4,}[a-z]\b", re.IGNORECASE)
REPEATED_PUNCT_RE = re.compile(r"([!?.,])\1{2,}")
BIDI_RE = re.compile(r"[\u202a-\u202e\u2066-\u2069]")


def _looks_leet(token: str) -> bool:
    lowered = token.lower()
    if len(lowered) < 4:
        return False
    if not any(char.isalpha() for char in lowered):
        return False
    substitutions = 0
    ends_with_digit = False
    mapped: list[str] = []
    for index, char in enumerate(lowered):
        replacement = LEET_DIGITS.get(char)
        if replacement is not None:
            substitutions += 1
            mapped.append(replacement)
            ends_with_digit = index == len(lowered) - 1
        else:
            mapped.append(char)
    if substitutions == 0:
        return False
    # "mp3" / "gr8" style model numbers carry a single trailing digit only.
    if substitutions == 1 and ends_with_digit:
        return False
    # A token that starts with digits is only convincing with heavy substitution
    # ("4m4z1ng"); otherwise it is a measurement like "12mm".
    if lowered[0].isdigit() and substitutions < 3:
        return False
    return VOWELS.search("".join(mapped)) is not None


def analyze_evasion(raw_text: str, stats: dict[str, float]) -> dict[str, object]:
    text = unicodedata.normalize("NFKC", raw_text)
    leet_tokens = sum(1 for token in WORD_RE.findall(text) if _looks_leet(token))
    elongated_tokens = len(ELONGATION_RE.findall(text))
    spaced_letter_runs = len(SPACED_LETTERS_RE.findall(text))
    repeated_punctuation_runs = len(REPEATED_PUNCT_RE.findall(text))
    bidi_controls = len(BIDI_RE.findall(text))

    zero_width = int(stats.get("zeroWidthRemoved", 0) or 0)
    homoglyphs = int(stats.get("homoglyphsMapped", 0) or 0)
    mixed_script = int(stats.get("mixedScriptTokens", 0) or 0)

    rationale: list[str] = []
    if zero_width > 0:
        rationale.append("ZERO_WIDTH_CHARACTERS")
    if homoglyphs >= 2:
        rationale.append("HOMOGLYPHS")
    if mixed_script > 0:
        rationale.append("MIXED_SCRIPT_TOKENS")
    if bidi_controls > 0:
        rationale.append("BIDI_CONTROLS")
    if leet_tokens > 0:
        rationale.append("LEETSPEAK")
    if spaced_letter_runs > 0:
        rationale.append("SPACED_LETTERS")
    if elongated_tokens > 2:
        rationale.append("ELONGATION")
    if repeated_punctuation_runs > 2:
        rationale.append("PUNCTUATION_NOISE")

    score = min(
        1.0,
        (0.35 if zero_width > 0 else 0.0)
        + min(1.0, homoglyphs / 2) * 0.3
        + (0.2 if mixed_script > 0 else 0.0)
        + min(1.0, bidi_controls) * 0.45
        + min(1.0, leet_tokens / 2) * 0.4
        + min(1.0, spaced_letter_runs) * 0.45
        + min(1.0, elongated_tokens / 4) * 0.1
        + min(1.0, repeated_punctuation_runs / 3) * 0.15,
    )

    return {
        "score": round(score, 4),
        "zeroWidth": zero_width,
        "homoglyphs": homoglyphs,
        "mixedScript": mixed_script > 0,
        "bidiControls": bidi_controls,
        "leetTokens": leet_tokens,
        "elongatedTokens": elongated_tokens,
        "spacedLetterRuns": spaced_letter_runs,
        "repeatedPunctuationRuns": repeated_punctuation_runs,
        "rationale": rationale,
    }
