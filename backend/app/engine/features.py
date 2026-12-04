"""Feature extraction, mirrored from packages/core/src/features/*.

Every feature name is identical to the TypeScript engine so a model artifact
trained here can be consumed by the Node runtime (and vice versa). Values are
all finite floats; missing context degrades to neutral defaults exactly like
the TS implementation.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .lexicons import (
    COMPARATIVES,
    EXPERIENCE_MARKERS,
    FIRST_PERSON,
    HEDGES,
    NEGATIVE_WORDS,
    NUMBER_RE,
    POSITIVE_WORDS,
    PROMO_PHRASES,
    SAFETY_INCIDENT_PATTERNS,
    STOPWORDS,
    SUPERLATIVES,
    TRANSITIONS,
    UNIT_RE,
    HEADLESS_UA_RE,
    EDIT_SOFTWARE_RE,
)
from .normalize import NormalizedReview, sentences_length_variance, shingles

GENERIC_BASELINE = [0.05, 0.05, 0.1, 0.2, 0.6]
DAY_MS = 86_400_000
HOUR_MS = 3_600_000
MINUTE_MS = 60_000


def clamp(value: float, minimum: float = 0.0, maximum: float = 1.0) -> float:
    return min(maximum, max(minimum, value))


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def iso_to_ms(value: str | None) -> float | None:
    parsed = parse_iso(value)
    return parsed.timestamp() * 1000 if parsed is not None else None


def _count_set_hits(tokens: list[str], words: frozenset[str]) -> int:
    return sum(1 for token in tokens if token in words)


def _count_phrase_hits(text_lower: str, phrases) -> int:
    hits = 0
    for phrase in phrases:
        start = 0
        while True:
            index = text_lower.find(phrase, start)
            if index == -1:
                break
            hits += 1
            start = index + len(phrase)
    return hits


def _entropy_from_counts(counts: list[float]) -> float:
    total = sum(counts)
    if total <= 0:
        return 0.0
    entropy = 0.0
    for count in counts:
        if count <= 0:
            continue
        probability = count / total
        entropy -= probability * math.log2(probability)
    return entropy


# --------------------------------------------------------------------------
# content
# --------------------------------------------------------------------------


def extract_content_features(
    review: dict,
    normalized: NormalizedReview,
    analysis: dict,
) -> dict[str, float]:
    tokens = normalized.tokens
    token_count = max(1, len(tokens))
    lower = normalized.text.lower()
    sentence_list = normalized.sentences
    unique = len(set(tokens))
    letters = [char for char in normalized.text if char.isalpha()]
    uppercase_letters = [char for char in normalized.text if char.isupper()]

    positive = _count_set_hits(tokens, POSITIVE_WORDS)
    negative = _count_set_hits(tokens, NEGATIVE_WORDS)
    polarity = (positive - negative) / (positive + negative + 1)

    expected_polarity = (float(review["rating"]) - 3) / 2
    mismatch = (
        clamp((expected_polarity - polarity) / 2)
        if expected_polarity >= 0
        else clamp((polarity - expected_polarity) / 2)
    )

    promo_hits = _count_phrase_hits(lower, PROMO_PHRASES)
    superlative_hits = _count_set_hits(tokens, SUPERLATIVES)
    promo_density = clamp((promo_hits * 2 + superlative_hits) / token_count)

    transition_hits = _count_set_hits(tokens, TRANSITIONS)
    hedge_hits = _count_set_hits(tokens, HEDGES)
    first_person_hits = _count_set_hits(tokens, FIRST_PERSON)
    comparative_hits = _count_set_hits(tokens, COMPARATIVES)
    experience_hits = _count_set_hits(tokens, EXPERIENCE_MARKERS)
    stopword_hits = _count_set_hits(tokens, STOPWORDS)

    sentence_cv = sentences_length_variance(sentence_list)
    has_conclusion = re.search(
        r"\b(in conclusion|to sum up|in summary|overall)\b", normalized.text, re.IGNORECASE
    ) is not None
    ends_cleanly = re.search(r"[.!?][\"')\]]?$", normalized.text.strip()) is not None
    starts_uppercase = re.search(r"^[\w\d]", normalized.text.strip()) is not None
    repeated_punctuation = re.search(r"([!?.,])\1{1,}", normalized.text) is not None
    perfect_punctuation = ends_cleanly and starts_uppercase and not repeated_punctuation

    number_hits = len(NUMBER_RE.findall(normalized.text))
    unit_hits = len(UNIT_RE.findall(normalized.text))

    specificity = clamp(
        0.3 * clamp(number_hits / 3)
        + 0.3 * clamp(unit_hits / 2)
        + 0.2 * clamp(comparative_hits / 2)
        + 0.2 * clamp(experience_hits / 3)
    )

    genericness = clamp(0.7 * (1 - specificity) + 0.3 * clamp(stopword_hits / token_count / 0.45))
    corpus = analysis.get("corpus") or {}
    if corpus.get("tokenIdf") and corpus.get("totalReviews", 0) >= 50:
        total = 0.0
        counted = 0
        for token in tokens:
            idf = corpus["tokenIdf"].get(token)
            if idf is not None:
                total += float(idf)
                counted += 1
        if counted > 0:
            genericness = clamp(1 - (total / counted) / 8)

    template_coverage = 0.0
    if corpus.get("documentFrequency") and corpus.get("totalReviews", 0) >= 50:
        grams = shingles(tokens, 5, 400)
        if grams:
            threshold = max(3, int(corpus["totalReviews"] * 0.002))
            frequent = sum(
                1
                for gram in grams
                if int(corpus["documentFrequency"].get(gram, 0)) >= threshold
            )
            template_coverage = clamp(frequent / len(grams))

    llm_style = clamp(
        0.22 * clamp(transition_hits / token_count / 0.025)
        + 0.18 * clamp(hedge_hits / token_count / 0.02)
        + 0.2 * clamp(1 - sentence_cv / 0.55)
        + 0.15 * (1 if has_conclusion else 0)
        + 0.15 * (1 if perfect_punctuation else 0)
        + 0.1
        * clamp(1 - abs(token_count / max(1, len(sentence_list)) - 18) / 18),
        0,
        0.85,
    )

    matches = analysis.get("textMatches") or []
    exact_dup = 0.0
    near_dup = 0.0
    template_match = 0.0
    cross_account_matches = 0
    for match in matches:
        if match.get("reviewerId") != review["reviewerId"]:
            cross_account_matches += 1
        cross = (
            match.get("reviewerId") != review["reviewerId"]
            or match.get("itemId") != review["itemId"]
        )
        if not cross:
            continue
        if match.get("kind") == "exact":
            exact_dup = 1.0
        if match.get("kind") == "near":
            near_dup = max(near_dup, clamp((float(match.get("similarity", 0)) - 0.72) / 0.28))
        if match.get("kind") == "template":
            template_match = 1.0
    if template_coverage > 0.45 and corpus.get("totalReviews", 0) >= 100:
        template_match = max(template_match, clamp((template_coverage - 0.35) / 0.5))
    cross_matches = [
        match
        for match in matches
        if match.get("reviewerId") != review["reviewerId"]
        or match.get("itemId") != review["itemId"]
    ]
    if len(cross_matches) >= 3:
        average_similarity = sum(float(match.get("similarity", 0)) for match in cross_matches) / len(
            cross_matches
        )
        template_match = max(
            template_match,
            clamp((len(cross_matches) - 2) / 6 + average_similarity * 0.4),
        )

    disclosure = (
        re.search(
            r"\b(received (?:this|the) (?:product|item) (?:for free|at no cost)|gifted|sponsored|in exchange for (?:an? )?(?:honest )?review)\b",
            normalized.text,
            re.IGNORECASE,
        )
        is not None
    )

    injection_hits = normalized.injection_hits
    injected_quoted = sum(1 for hit in injection_hits if hit.quoted)
    injection_distinct = len({hit.code for hit in injection_hits})
    injection_quoted_ratio = injected_quoted / len(injection_hits) if injection_hits else 0.0

    safety_categories: set[str] = set()
    safety_count = 0
    safety_max_weight = 0.0
    for category, weight, pattern in SAFETY_INCIDENT_PATTERNS:
        hits = len(pattern.findall(normalized.text))
        if hits > 0:
            safety_categories.add(category)
            safety_count += hits
            safety_max_weight = max(safety_max_weight, weight)

    uppercase_ratio = len(uppercase_letters) / len(letters) if letters else 0.0
    exclamation_density = normalized.text.count("!") / token_count
    distress_style = 1.0 if (
        uppercase_ratio > 0.5 or exclamation_density > 0.25 or token_count < 12
    ) else 0.0

    return {
        "text.tokenCount": float(min(token_count, 1000)),
        "text.charCount": float(min(len(normalized.text), 5000)),
        "text.sentenceCount": float(len(sentence_list)),
        "text.avgSentenceTokens": token_count / max(1, len(sentence_list)),
        "text.sentenceLengthCv": sentence_cv,
        "text.typeTokenRatio": unique / token_count,
        "text.stopwordRatio": stopword_hits / token_count,
        "text.firstPersonRatio": first_person_hits / token_count,
        "text.uppercaseRatio": uppercase_ratio,
        "text.exclamationDensity": exclamation_density,
        "text.questionDensity": normalized.text.count("?") / token_count,
        "text.emojiDensity": float(normalized.stats["emojiCount"]) / token_count,
        "text.injectionDistinct": float(injection_distinct),
        "text.injectionHits": min(1.0, len(injection_hits) / 3),
        "text.injectionQuotedRatio": injection_quoted_ratio,
        "safety.categories": float(len(safety_categories)),
        "safety.hits": float(safety_count),
        "safety.maxWeight": safety_max_weight,
        "safety.present": 1.0 if safety_categories else 0.0,
        "safety.distressStyle": distress_style,
        "text.promoDensity": promo_density,
        "text.superlativeDensity": superlative_hits / token_count,
        "text.transitionDensity": transition_hits / token_count,
        "text.hedgeDensity": hedge_hits / token_count,
        "text.comparativeDensity": comparative_hits / token_count,
        "text.experienceDensity": experience_hits / token_count,
        "text.specificity": specificity,
        "text.genericness": genericness,
        "text.templateCoverage": template_coverage,
        "text.sentimentPolarity": polarity,
        "text.sentimentMismatch": mismatch,
        "text.llmStyle": llm_style,
        "text.exactDup": exact_dup,
        "text.nearDup": near_dup,
        "text.templateMatch": template_match,
        "text.crossAccountMatches": min(1.0, cross_account_matches / 5),
        "text.disclosure": 1.0 if disclosure else 0.0,
        "text.obfuscation": min(
            1.0,
            (0.5 if normalized.stats["zeroWidthRemoved"] > 0 else 0.0)
            + (0.5 if normalized.stats["homoglyphsMapped"] >= 2 else 0.0)
            + (0.4 if normalized.stats["mixedScriptTokens"] > 0 else 0.0),
        ),
        "text.evasionScore": float(normalized.stats.get("evasionScore", 0) or 0),
        "text.leetTokens": min(1.0, float(normalized.stats.get("leetTokens", 0) or 0) / 3),
        "text.spacedLetterRuns": min(1.0, float(normalized.stats.get("spacedLetterRuns", 0) or 0)),
        "text.elongatedTokens": min(1.0, float(normalized.stats.get("elongatedTokens", 0) or 0) / 4),
        "text.bidiControls": min(1.0, float(normalized.stats.get("bidiControls", 0) or 0)),
        "text.ratingPolarityGap": abs(polarity - expected_polarity),
    }


# --------------------------------------------------------------------------
# behaviour
# --------------------------------------------------------------------------


def _distribution_entropy(distribution) -> float:
    if not distribution or len(distribution) != 5:
        return 0.0
    total = sum(max(0, float(value)) for value in distribution)
    if total <= 0:
        return 0.0
    return clamp(_entropy_from_counts([float(value) for value in distribution]) / math.log2(5))


def _five_star_ratio(reviewer: dict | None) -> float:
    if not reviewer:
        return 0.0
    if reviewer.get("fiveStarRatio") is not None:
        return clamp(float(reviewer["fiveStarRatio"]))
    distribution = reviewer.get("ratingDistribution")
    if distribution and len(distribution) == 5:
        total = sum(max(0, float(value)) for value in distribution)
        return clamp(float(distribution[4]) / total) if total > 0 else 0.0
    return 0.0


def extract_behaviour_features(review: dict, analysis: dict) -> dict[str, float]:
    reviewer = analysis.get("reviewer") or {}
    now = parse_iso(analysis.get("now")) or datetime.now(timezone.utc)
    submitted = parse_iso(review["submittedAt"])
    created = parse_iso(reviewer.get("accountCreatedAt"))
    account_age_days = None
    if submitted is not None and created is not None:
        account_age_days = max(0.0, (submitted.timestamp() - created.timestamp()) * 1000 / DAY_MS)

    reviews_24h = float(reviewer.get("reviewsLast24h", 0) or 0)
    reviews_7d = float(reviewer.get("reviewsLast7d", 0) or 0)
    reviews_30d = float(reviewer.get("reviewsLast30d", 0) or 0)

    peer = analysis.get("peer") or {}
    peer_median_per_day = float(peer.get("medianReviewsPerDay", 0.5) or 0.5)
    velocity_ratio = (reviews_24h + 1) / (peer_median_per_day + 1)
    velocity = clamp(
        max(
            reviews_24h / 5,
            reviews_7d / 20,
            reviews_30d / 60,
            math.log10(velocity_ratio + 1) / 1.5,
        )
    )

    item = analysis.get("item") or {}
    item_average = item.get("averageRating")
    item_count = int(item.get("totalReviews", 0) or 0)
    rating_deviation = (
        clamp(abs(float(review["rating"]) - float(item_average)) / 2)
        if item_average is not None and item_count >= 5
        else 0.0
    )

    if reviewer.get("ratingEntropy") is not None:
        entropy = clamp(float(reviewer["ratingEntropy"]) / math.log2(5))
    else:
        entropy = _distribution_entropy(reviewer.get("ratingDistribution"))

    if reviewer.get("ratingDistribution"):
        low_entropy = clamp(1 - entropy)
    elif reviewer.get("ratingEntropy") is not None:
        low_entropy = clamp(1 - float(reviewer["ratingEntropy"]) / math.log2(5))
    else:
        low_entropy = 0.0

    prior_flags = clamp(float(reviewer.get("priorFlags", 0) or 0) / 3)
    unverified = 1.0 if review.get("verifiedPurchase") is False else 0.0
    new_account = 1.0 if account_age_days is not None and account_age_days < 7 else 0.0
    category_hopping = clamp(float(reviewer.get("categoryEntropy", 0) or 0) / 3)

    last_review_ms = iso_to_ms(reviewer.get("lastReviewAt"))
    days_since_last = (
        clamp((now.timestamp() * 1000 - last_review_ms) / DAY_MS / 365)
        if last_review_ms is not None
        else 1.0
    )

    return {
        "beh.historyAvailable": 1.0 if reviewer else 0.0,
        "beh.accountAgeDays": min(account_age_days, 3650.0) if account_age_days is not None else 365.0,
        "beh.accountAgeKnown": 0.0 if account_age_days is None else 1.0,
        "beh.newAccount": new_account,
        "beh.reviewCount": min(500.0, float(reviewer.get("totalReviews", 0) or 0)),
        "beh.reviewsLast24h": min(100.0, reviews_24h),
        "beh.reviewsLast7d": min(200.0, reviews_7d),
        "beh.reviewsLast30d": min(500.0, reviews_30d),
        "beh.velocity": velocity,
        "beh.velocityRatio": clamp(math.log10(velocity_ratio + 1) / 1.5),
        "beh.ratingDeviation": rating_deviation,
        "beh.ratingEntropy": entropy,
        "beh.lowEntropy": low_entropy,
        "beh.fiveStarRatio": _five_star_ratio(reviewer),
        "beh.priorFlags": prior_flags,
        "beh.unverified": unverified,
        "beh.categoryHopping": category_hopping,
        "beh.sharedDeviceCount": clamp(float(reviewer.get("sharedDeviceCount", 0) or 0) / 5),
        "beh.sharedSubnetCount": clamp(float(reviewer.get("sharedSubnetCount", 0) or 0) / 20),
        "beh.appealsOverturned": clamp(float(reviewer.get("priorAppealsOverturned", 0) or 0) / 3),
        "beh.daysSinceLastReview": days_since_last,
    }


# --------------------------------------------------------------------------
# temporal
# --------------------------------------------------------------------------


def normal_cdf(z: float) -> float:
    sign = -1 if z < 0 else 1
    x = abs(z) / math.sqrt(2)
    t = 1 / (1 + 0.3275911 * x)
    poly = t * (
        0.254829592
        + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429)))
    )
    erf = 1 - poly * math.exp(-x * x)
    return 0.5 * (1 + sign * erf)


def poisson_survival(k: int, lam: float) -> float:
    if k <= 0 or not math.isfinite(lam) or lam <= 0:
        return 1.0
    if lam > 30 or k > 200:
        z = (k - 0.5 - lam) / math.sqrt(lam)
        return clamp(1 - normal_cdf(z), 1e-12, 1)
    cumulative = 0.0
    term = math.exp(-lam)
    for index in range(k):
        if index > 0:
            term *= lam / index
        cumulative += term
    return clamp(1 - cumulative, 1e-12, 1)


def poisson_surprise(k: int, lam: float) -> float:
    survival = poisson_survival(k, lam)
    return -math.log10(max(survival, 1e-300))


def coefficient_of_variation(values: list[float]) -> float:
    if len(values) < 2:
        return 1.0
    mean = sum(values) / len(values)
    if mean <= 0:
        return 1.0
    variance = sum((value - mean) ** 2 for value in values) / len(values)
    return (variance**0.5) / mean


def _local_hour(iso_value: str, time_zone: str | None) -> int | None:
    parsed = parse_iso(iso_value)
    if parsed is None:
        return None
    if not time_zone:
        return parsed.hour
    try:
        return parsed.astimezone(ZoneInfo(time_zone)).hour
    except Exception:
        return parsed.hour


def extract_temporal_features(review: dict, analysis: dict) -> dict[str, float]:
    submitted = parse_iso(review["submittedAt"])
    submitted_ms = submitted.timestamp() * 1000 if submitted else 0.0
    item = analysis.get("item") or {}
    expected_per_day = item.get("expectedReviewsPerDay")
    recent_24h = int(item.get("recentReviews24h", 0) or 0)

    burst_surprise = 0.0
    if expected_per_day is not None and float(expected_per_day) > 0 and recent_24h >= 3:
        burst_surprise = poisson_surprise(recent_24h, float(expected_per_day))
    burst = clamp((burst_surprise - 2) / 3)

    reviewer = analysis.get("reviewer") or {}
    intervals = [
        float(value)
        for value in (reviewer.get("recentIntervalsSeconds") or [])
        if isinstance(value, (int, float)) and math.isfinite(float(value)) and value >= 0
    ]
    cv = coefficient_of_variation(intervals)
    low_inter_arrival_cv = clamp(1 - cv / 0.3) if len(intervals) >= 5 else 0.0
    min_interval = min(intervals) if intervals else math.inf
    impossible_intervals = 1.0 if min_interval < 30 else 0.0

    timestamps = [
        value
        for value in (iso_to_ms(item_value) for item_value in (reviewer.get("recentReviewTimestamps") or []))
        if value is not None
    ]
    sync_count = sum(1 for ts in timestamps if abs(ts - submitted_ms) <= 10 * MINUTE_MS)
    sync = clamp((sync_count - 2) / 3)

    hour = _local_hour(review["submittedAt"], item.get("localTimezone"))
    hour_of_day = hour if hour is not None else (submitted.hour if submitted else 0)
    is_weekend = submitted.weekday() >= 5 if submitted else False
    odd_hour = 1.0 if 2 <= hour_of_day <= 5 else 0.0

    account_age_hours = None
    created = parse_iso(reviewer.get("accountCreatedAt"))
    if created is not None and submitted is not None:
        account_age_hours = (submitted_ms - created.timestamp() * 1000) / HOUR_MS
    review_within_hour_of_signup = (
        1.0 if account_age_hours is not None and 0 <= account_age_hours <= 1 else 0.0
    )

    now = parse_iso(analysis.get("now")) or datetime.now(timezone.utc)
    submitted_age_days = clamp((now.timestamp() * 1000 - submitted_ms) / DAY_MS / 3650)

    return {
        "temp.burstSurprise": min(20.0, burst_surprise),
        "temp.burst": burst,
        "temp.reviewsLast24h": min(200.0, float(recent_24h)),
        "temp.interArrivalCv": clamp(cv),
        "temp.lowInterArrivalCv": low_inter_arrival_cv,
        "temp.minIntervalSeconds": min(min_interval, 1_000_000.0) if math.isfinite(min_interval) else 0.0,
        "temp.impossibleIntervals": impossible_intervals,
        "temp.syncCount": float(sync_count),
        "temp.sync": sync,
        "temp.hourOfDay": float(hour_of_day),
        "temp.isWeekend": 1.0 if is_weekend else 0.0,
        "temp.oddHour": odd_hour,
        "temp.reviewWithinHourOfSignup": review_within_hour_of_signup,
        "temp.ageHours": account_age_hours if account_age_hours is not None else 0.0,
        "temp.hasBurstBaseline": 1.0
        if expected_per_day is not None and float(expected_per_day) > 0
        else 0.0,
        "temp.hasIntervals": 1.0 if len(intervals) >= 5 else 0.0,
        "temp.submittedAgeDays": submitted_age_days,
    }


# --------------------------------------------------------------------------
# network
# --------------------------------------------------------------------------


def derive_subnet(ip: str | None) -> str | None:
    if not ip:
        return None
    trimmed = ip.strip()
    if ":" in trimmed:
        groups = [group for group in trimmed.split(":") if group]
        return f"{':'.join(groups[:3])}::/48"
    parts = trimmed.split(".")
    if len(parts) != 4:
        return None
    return f"{parts[0]}.{parts[1]}.{parts[2]}.0/24"


def extract_network_features(review: dict, analysis: dict) -> dict[str, float]:
    context = review.get("context") or {}
    reviewer = analysis.get("reviewer") or {}
    subnet = context.get("subnet") or derive_subnet(context.get("ip"))

    accounts_on_device = context.get("recentAccountsOnDevice")
    if accounts_on_device is None:
        accounts_on_device = reviewer.get("sharedDeviceCount", 0)
    accounts_on_subnet = context.get("recentAccountsOnSubnet")
    if accounts_on_subnet is None:
        accounts_on_subnet = reviewer.get("sharedSubnetCount", 0)

    headless = context.get("headlessUserAgent") is True or (
        HEADLESS_UA_RE.search(str(context.get("userAgent", ""))) is not None
    )

    locale = context.get("locale")
    locale_mismatch = context.get("localeMismatch") is True
    if locale is not None and review.get("language") is not None and review.get("language") != "und":
        locale_mismatch = locale_mismatch or not str(locale).lower().startswith(
            str(review["language"])[:2].lower()
        )

    return {
        "net.ipPresent": 1.0 if context.get("ip") else 0.0,
        "net.subnetPresent": 1.0 if subnet else 0.0,
        "net.devicePresent": 1.0 if context.get("deviceId") else 0.0,
        "net.accountsOnDevice": min(100.0, float(accounts_on_device or 0)),
        "net.accountsOnSubnet": min(1000.0, float(accounts_on_subnet or 0)),
        "net.deviceReuse": clamp(float(accounts_on_device or 0) / 5),
        "net.subnetReuse": clamp(float(accounts_on_subnet or 0) / 20),
        "net.headless": 1.0 if headless else 0.0,
        "net.datacenter": 1.0 if context.get("isDatacenterAsn") is True else 0.0,
        "net.localeMismatch": 1.0 if locale_mismatch else 0.0,
        "net.reviewsOnSubnet": min(10000.0, float(context.get("recentReviewsOnSubnet", 0) or 0)),
        "net.subnetConcentration": clamp(float(context.get("recentReviewsOnSubnet", 0) or 0) / 100),
    }


# --------------------------------------------------------------------------
# media
# --------------------------------------------------------------------------


def _exif_string(exif: dict | None, key: str) -> str | None:
    if not exif:
        return None
    direct = exif.get(key)
    if isinstance(direct, str):
        return direct
    lowered = exif.get(key.lower())
    if isinstance(lowered, str):
        return lowered
    for exif_key, value in exif.items():
        if exif_key.lower() == key.lower() and isinstance(value, str):
            return value
    return None


def extract_media_features(review: dict, analysis: dict) -> dict[str, float]:
    media = review.get("media") or []
    matches = analysis.get("mediaMatches") or []
    exact_reuse = 0.0
    near_reuse = 0.0
    for match in matches:
        cross = (
            match.get("reviewerId") != review["reviewerId"]
            or match.get("itemId") != review["itemId"]
        )
        if not cross:
            continue
        if match.get("kind") == "exact":
            exact_reuse = 1.0
        elif match.get("kind") == "near":
            distance = float(match.get("distance", 99))
            similarity = 1.0 if distance <= 6 else 0.6 if distance <= 10 else 0.25 if distance <= 14 else 0.0
            near_reuse = max(near_reuse, similarity)

    exif_stripped = 0.0
    edit_software = 0.0
    screenshot = 0.0
    time_mismatch = 0.0
    if media:
        has_camera_metadata = False
        for item in media:
            make = _exif_string(item.get("exif"), "Make")
            model = _exif_string(item.get("exif"), "Model")
            if make or model:
                has_camera_metadata = True
            software = _exif_string(item.get("exif"), "Software")
            if software and EDIT_SOFTWARE_RE.search(software):
                edit_software = 1.0
            width, height = item.get("width"), item.get("height")
            if item.get("mime") == "image/png" and width and height:
                ratio = max(width, height) / max(1, min(width, height))
                if ratio > 1.7 and max(width, height) > 1200:
                    screenshot = 1.0
            captured = iso_to_ms(item.get("capturedAt"))
            submitted = iso_to_ms(review.get("submittedAt"))
            if captured is not None and submitted is not None:
                delta = submitted - captured
                if delta < -DAY_MS or delta > 365 * DAY_MS:
                    time_mismatch = 1.0
        if not has_camera_metadata:
            exif_stripped = 0.5

    provisional = bool(media) and all(
        not item.get("sha256") and not item.get("phash") and not item.get("dhash") and not item.get("exif")
        for item in media
    )

    return {
        "media.present": 1.0 if media else 0.0,
        "media.count": float(len(media)),
        "media.exactReuse": exact_reuse,
        "media.nearReuse": near_reuse,
        "media.matchCount": float(len(matches)),
        "media.exifStripped": exif_stripped,
        "media.editSoftware": edit_software,
        "media.screenshot": screenshot,
        "media.timeMismatch": time_mismatch,
        "media.provisional": 1.0 if provisional else 0.0,
    }


# --------------------------------------------------------------------------
# rating
# --------------------------------------------------------------------------


def _normalize_distribution(counts) -> list[float]:
    if not counts or len(counts) != 5:
        return []
    total = sum(max(0, float(value)) for value in counts)
    if total <= 0:
        return []
    return [max(0, float(value)) / total for value in counts]


def _expand_distribution(proportions: list[float]) -> list[int]:
    values: list[int] = []
    for index, proportion in enumerate(proportions):
        count = round(proportion * 1000)
        values.extend([index + 1] * count)
    return values


def _moments(values: list[int]) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / len(values)
    return mean, math.sqrt(variance)


def _skewness(values: list[int], mean: float, std_dev: float) -> float:
    if std_dev == 0 or len(values) < 3:
        return 0.0
    n = len(values)
    total = sum(((value - mean) / std_dev) ** 3 for value in values)
    return (n / ((n - 1) * (n - 2))) * total


def _kurtosis(values: list[int], mean: float, std_dev: float) -> float:
    if std_dev == 0 or len(values) < 4:
        return 0.0
    n = len(values)
    total = sum(((value - mean) / std_dev) ** 4 for value in values)
    return ((n * (n + 1)) / ((n - 1) * (n - 2) * (n - 3))) * total - (
        3 * (n - 1) ** 2
    ) / ((n - 2) * (n - 3))


def compute_bimodality(proportions: list[float]) -> float:
    values = _expand_distribution(proportions)
    if len(values) < 4:
        return 0.0
    mean, std_dev = _moments(values)
    if std_dev == 0:
        return 0.0
    n = len(values)
    skew = _skewness(values, mean, std_dev)
    kurt = _kurtosis(values, mean, std_dev)
    denominator = kurt + (3 * (n - 1) ** 2) / ((n - 2) * (n - 3))
    if not math.isfinite(denominator) or denominator == 0:
        return 0.0
    return clamp((skew * skew + 1) / denominator, 0, 1.5)


def extract_rating_features(item: dict | None) -> dict[str, float]:
    counts = (item or {}).get("ratingDistribution")
    n = sum(float(value) for value in counts) if counts else 0.0
    if not counts or len(counts) != 5 or n == 0:
        return {
            "rating.sampleSize": 0.0,
            "rating.excessFiveStar": 0.0,
            "rating.chiSquare": 0.0,
            "rating.chiSeverity": 0.0,
            "rating.bimodality": 0.0,
            "rating.meanShift": 0.0,
            "rating.distributionAnomaly": 0.0,
        }

    observed = [float(value) / n for value in counts]
    normalized_baseline = _normalize_distribution((item or {}).get("baselineDistribution"))
    baseline = normalized_baseline if len(normalized_baseline) == 5 else GENERIC_BASELINE

    chi_square = 0.0
    for index, value in enumerate(observed):
        expected = baseline[index]
        if expected > 0:
            chi_square += (value - expected) ** 2 / expected
    chi_square *= n

    chi_severity = 1.0 if chi_square >= 13.28 else 0.7 if chi_square >= 9.49 else 0.4 if chi_square >= 7.78 else 0.0
    excess_five_star = clamp(observed[4] - baseline[4], 0, 1)
    bimodality = compute_bimodality(observed)

    mean = sum(value * (index + 1) for index, value in enumerate(observed))
    variance = sum(value * ((index + 1) - mean) ** 2 for index, value in enumerate(observed))
    std_dev = math.sqrt(variance)
    baseline_mean = (item or {}).get("baselineMean")
    if baseline_mean is None:
        baseline_mean = sum(value * (index + 1) for index, value in enumerate(baseline))
    standard_error = std_dev / math.sqrt(max(1, n))
    mean_shift = (
        clamp(abs(mean - float(baseline_mean)) / (standard_error * 2)) if standard_error > 0 else 0.0
    )

    anomaly = clamp(
        max(chi_severity * 0.9, excess_five_star / 0.25, (bimodality - 0.55) / 0.4, mean_shift * 0.8)
    )

    return {
        "rating.sampleSize": min(5000.0, n),
        "rating.observedMean": mean,
        "rating.baselineMean": float(baseline_mean),
        "rating.excessFiveStar": excess_five_star,
        "rating.chiSquare": min(1000.0, chi_square),
        "rating.chiSeverity": chi_severity,
        "rating.bimodality": bimodality,
        "rating.meanShift": mean_shift,
        "rating.distributionAnomaly": anomaly,
    }


# --------------------------------------------------------------------------
# aggregate
# --------------------------------------------------------------------------


def extract_features(review: dict, normalized: NormalizedReview, analysis: dict) -> dict[str, float]:
    features: dict[str, float] = {}
    features.update(extract_content_features(review, normalized, analysis))
    features.update(extract_behaviour_features(review, analysis))
    features.update(extract_temporal_features(review, analysis))
    features.update(extract_network_features(review, analysis))
    features.update(extract_media_features(review, analysis))
    features.update(extract_rating_features(analysis.get("item")))

    corpus = analysis.get("corpus") or {}
    reviewer = analysis.get("reviewer") or {}
    metadata = review.get("metadata") or {}
    semantic = analysis.get("semantic") or {}
    campaign = analysis.get("campaign") or {}
    relationship = review.get("reviewerRelationship") or reviewer.get("relationship")

    features.update(
        {
            "meta.languageEn": 1.0 if normalized.language == "en" else 0.0,
            "meta.languageConfidence": normalized.language_confidence,
            "meta.textLength": float(len(normalized.text)),
            "meta.hasMedia": 1.0 if review.get("media") else 0.0,
            "meta.hasReviewerProfile": 1.0 if analysis.get("reviewer") else 0.0,
            "meta.hasItemProfile": 1.0 if analysis.get("item") else 0.0,
            "meta.hasCorpus": 1.0 if corpus.get("totalReviews", 0) >= 50 else 0.0,
            "meta.relationshipDeclared": 1.0 if relationship else 0.0,
            "meta.insiderRelationship": 1.0
            if relationship is not None and relationship != "customer"
            else 0.0,
            "meta.gateFunnel": 1.0 if metadata.get("gateFunnel") is True else 0.0,
            "meta.purchasedEngagement": 1.0
            if metadata.get("purchasedEngagement") is True
            else 0.0,
            "meta.hasTextMatches": 1.0 if analysis.get("textMatches") else 0.0,
            "meta.hasMediaMatches": 1.0 if analysis.get("mediaMatches") else 0.0,
            "meta.hasCampaign": 1.0 if campaign else 0.0,
            "meta.campaignScore": float(campaign.get("score", 0) or 0),
            "meta.hasSemantic": 1.0 if semantic else 0.0,
            "meta.paraphraseSimilarity": float(semantic.get("paraphraseSimilarity", 0) or 0),
            "meta.llmLikelihood": float(semantic.get("llmLikelihood", 0) or 0),
        }
    )
    return {name: float(value) for name, value in features.items() if math.isfinite(float(value))}
