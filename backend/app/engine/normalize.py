"""Text normalization, fingerprinting and prompt-injection analysis.

Mirrors packages/core/src/normalize/text.ts closely enough that features fed to
the trained model match the Node runtime's semantics.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field

from .evasion import analyze_evasion
from .lexicons import INJECTION_PATTERNS

URL_RE = re.compile(r"\b(?:https?://|www\.)[^\s<>\"']+", re.IGNORECASE)
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", re.IGNORECASE)
PHONE_RE = re.compile(r"(?:\+?\d[\d\s().-]{7,}\d)")
TOKEN_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)?", re.UNICODE)
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+", re.UNICODE)
EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF]")

ZERO_WIDTH = frozenset("\u200b\u200c\u200d\u2060\uFEFF\u00ad")
CURRENCY_AND_MARKS = frozenset("\u20ac\u00a3\u00a5\u20b9\u2122\u00a9\u00ae")

_HOMOGLYPHS = {
    # Cyrillic / Greek lookalikes commonly used to dodge duplicate detection.
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x",
    "і": "i", "ј": "j", "ѕ": "s", "н": "h", "т": "t", "в": "b", "к": "k",
    "м": "m", "п": "n", "г": "r", "ѵ": "v", "ԁ": "d", "ӏ": "l",
    "α": "a", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ο": "o", "ρ": "p",
    "τ": "t", "υ": "u", "χ": "x",
}
_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
_GREEK_RE = re.compile(r"[\u0370-\u03FF]")
_LATIN_RE = re.compile(r"[A-Za-z]")

ENGLISH_MARKERS = frozenset(
    """
    the and of to in is it this that for with was were i my we our you your they
    their on at an as be been have has had not but so very just also can could
    would should do does did from by about into over after before
    """.split()
)


@dataclass
class InjectionHit:
    code: str
    start: int
    end: int
    quoted: bool


@dataclass
class MaskedText:
    text: str
    url_count: int = 0
    email_count: int = 0
    phone_count: int = 0


@dataclass
class NormalizedReview:
    text: str
    model_text: str
    fingerprint_text: str
    tokens: list[str]
    sentences: list[str]
    language: str
    language_confidence: float
    text_sha256: str
    simhash: str
    exact_hash: str
    injection_hits: list[InjectionHit] = field(default_factory=list)
    stats: dict[str, float] = field(default_factory=dict)


def mask_contacts(value: str) -> MaskedText:
    url_count = 0
    email_count = 0
    phone_count = 0

    def url_repl(_match: re.Match) -> str:
        nonlocal url_count
        url_count += 1
        return " [url] "

    def email_repl(_match: re.Match) -> str:
        nonlocal email_count
        email_count += 1
        return " [email] "

    def phone_repl(match: re.Match) -> str:
        nonlocal phone_count
        digits = re.sub(r"\D", "", match.group(0))
        if len(digits) < 9 or len(digits) > 16:
            return match.group(0)
        phone_count += 1
        return " [phone] "

    text = URL_RE.sub(url_repl, value)
    text = EMAIL_RE.sub(email_repl, text)
    text = PHONE_RE.sub(phone_repl, text)
    return MaskedText(text=text, url_count=url_count, email_count=email_count, phone_count=phone_count)


def collapse_whitespace(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def fingerprint_text(value: str) -> str:
    masked = mask_contacts(value).text
    normalized = unicodedata.normalize("NFKC", masked).lower()
    normalized = re.sub(r"[^\w\s]", " ", normalized, flags=re.UNICODE)
    return collapse_whitespace(normalized)


def light_normalize(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    normalized = normalized.replace("\u2018", "'").replace("\u2019", "'")
    normalized = normalized.replace("\u201c", '"').replace("\u201d", '"')
    normalized = normalized.replace("\u2013", "-").replace("\u2014", "-")
    return collapse_whitespace(normalized)


def tokenize(value: str) -> list[str]:
    tokens = [
        unicodedata.normalize("NFKC", match.group(0)).lower()
        for match in TOKEN_RE.finditer(value)
    ]
    return tokens[:4000]


def sentences(value: str) -> list[str]:
    parts = [part.strip() for part in SENTENCE_SPLIT_RE.split(value)]
    return [part for part in parts if part]


def count_emoji(value: str) -> int:
    return len(EMOJI_RE.findall(value))


def analyze_injection(text: str) -> list[InjectionHit]:
    quote_positions = [match.start() for match in re.finditer(r"[\"“”«»‹›]", text)]
    hits: list[InjectionHit] = []
    for code, regex in INJECTION_PATTERNS:
        for match in regex.finditer(text):
            start, end = match.start(), match.end()
            opens = sum(1 for position in quote_positions if position <= start)
            hits.append(InjectionHit(code=code, start=start, end=end, quoted=opens % 2 == 1))
    hits.sort(key=lambda hit: hit.start)
    return hits


def sanitize_for_model(text: str, hits: list[InjectionHit], marker: str = "[sanitized]") -> str:
    if not hits:
        return text
    output: list[str] = []
    cursor = 0
    for hit in hits:
        if hit.start < cursor:
            continue
        output.append(text[cursor:hit.start])
        output.append(marker)
        cursor = hit.end
    output.append(text[cursor:])
    return "".join(output)


def shingles(tokens: list[str], n: int = 5, limit: int = 600) -> list[str]:
    if len(tokens) < n:
        return []
    return [" ".join(tokens[index : index + n]) for index in range(min(len(tokens) - n + 1, limit))]


def sentences_length_variance(sentence_list: list[str]) -> float:
    if len(sentence_list) < 2:
        return 0.0
    lengths = [len(tokenize(sentence)) for sentence in sentence_list]
    mean = sum(lengths) / len(lengths)
    if mean == 0:
        return 0.0
    variance = sum((value - mean) ** 2 for value in lengths) / len(lengths)
    return (variance**0.5) / mean


def _simhash(tokens: list[str]) -> str:
    if not tokens:
        return "0" * 16
    vector = [0] * 64
    for token in tokens:
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "big")
        for bit in range(64):
            vector[bit] += 1 if (value >> bit) & 1 else -1
    result = 0
    for bit in range(64):
        if vector[bit] > 0:
            result |= 1 << bit
    return f"{result:016x}"


def _detect_language(tokens: list[str], text: str) -> tuple[str, float]:
    if not tokens:
        return "und", 0.2
    english = sum(1 for token in tokens if token in ENGLISH_MARKERS)
    latin_letters = len(_LATIN_RE.findall(text))
    letters = sum(1 for char in text if char.isalpha())
    latin_ratio = latin_letters / letters if letters else 0
    marker_ratio = english / len(tokens)
    if latin_ratio >= 0.85 and marker_ratio >= 0.12:
        return "en", min(0.98, 0.55 + marker_ratio * 2)
    if latin_ratio >= 0.95:
        return "en", 0.55
    return "und", 0.35


def normalize_review(text: str) -> NormalizedReview:
    original_length = len(text)

    zero_width_removed = sum(1 for char in text if char in ZERO_WIDTH)
    cleaned_chars: list[str] = []
    homoglyphs_mapped = 0
    for char in text:
        if char in ZERO_WIDTH:
            continue
        if char in CURRENCY_AND_MARKS:
            continue
        lowered = char.lower()
        if lowered in _HOMOGLYPHS:
            cleaned_chars.append(_HOMOGLYPHS[lowered])
            homoglyphs_mapped += 1
            continue
        cleaned_chars.append(char)
    cleaned = "".join(cleaned_chars)
    full_width_chars = sum(1 for char in cleaned if "\uFF00" <= char <= "\uFFEF")
    normalized = light_normalize(cleaned)

    masked = mask_contacts(normalized)
    tokens = tokenize(normalized)
    sentence_list = sentences(normalized)
    injection_hits = analyze_injection(normalized)
    model_text = sanitize_for_model(normalized, injection_hits)

    mixed_script_tokens = 0
    for token in tokens:
        scripts = 0
        if _CYRILLIC_RE.search(token):
            scripts += 1
        if _GREEK_RE.search(token):
            scripts += 1
        if _LATIN_RE.search(token):
            scripts += 1
        if scripts >= 2:
            mixed_script_tokens += 1

    language, language_confidence = _detect_language(tokens, normalized)

    stats = {
        "originalLength": original_length,
        "normalizedLength": len(normalized),
        "zeroWidthRemoved": zero_width_removed,
        "homoglyphsMapped": homoglyphs_mapped,
        "mixedScriptTokens": mixed_script_tokens,
        "fullWidthChars": full_width_chars,
        "urlCount": masked.url_count,
        "emailCount": masked.email_count,
        "phoneCount": masked.phone_count,
        "emojiCount": count_emoji(normalized),
        "script": "latin" if language == "en" else "other",
        "injectionHits": len(injection_hits),
    }
    evasion = analyze_evasion(text, stats)
    stats.update(
        {
            "bidiControls": evasion["bidiControls"],
            "leetTokens": evasion["leetTokens"],
            "elongatedTokens": evasion["elongatedTokens"],
            "spacedLetterRuns": evasion["spacedLetterRuns"],
            "repeatedPunctuationRuns": evasion["repeatedPunctuationRuns"],
            "evasionScore": evasion["score"],
        }
    )

    fingerprint = fingerprint_text(normalized)
    return NormalizedReview(
        text=normalized,
        model_text=model_text,
        fingerprint_text=fingerprint,
        tokens=tokens,
        sentences=sentence_list,
        language=language,
        language_confidence=language_confidence,
        text_sha256=hashlib.sha256(fingerprint.encode("utf-8")).hexdigest(),
        simhash=_simhash(tokens),
        exact_hash=hashlib.sha256(fingerprint.encode("utf-8")).hexdigest(),
        injection_hits=injection_hits,
        stats=stats,
    )
