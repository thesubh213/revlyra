"""Detector suite mirrored from packages/core/src/detectors/*."""

from __future__ import annotations

import re
from typing import Any

from .codes import CODE_DESCRIPTIONS, CODES
from .lexicons import (
    CONDITIONAL_INCENTIVE_PATTERNS,
    DISCLOSURE_PATTERNS,
    INCENTIVE_PATTERNS,
    INSIDER_SELF_ASSERT_PATTERNS,
    SAFETY_INCIDENT_PATTERNS,
    SUPPRESSION_THREAT_PATTERNS,
)
from .normalize import NormalizedReview


def make_signal(
    code: str,
    family: str,
    severity: float,
    confidence: float,
    explanation: str | None = None,
    evidence: dict | None = None,
    hard: bool = False,
) -> dict:
    signal = {
        "code": code,
        "family": family,
        "severity": min(1.0, max(0.0, severity)),
        "confidence": min(1.0, max(0.0, confidence)),
        "evidence": evidence or {},
        "explanation": explanation or CODE_DESCRIPTIONS.get(code, code),
    }
    if hard:
        signal["hard"] = True
    return signal


def _enabled(policy: dict, detector: str, family: str) -> bool:
    return detector not in policy.get("disabledDetectors", []) and family not in policy.get(
        "disabledFamilies", []
    )


def _safety_style_factor(features: dict, policy: dict) -> tuple[float, bool]:
    safety = (policy.get("safety") or {}).get("styleSuppression", True)
    if features.get("safety.present", 0) > 0 and safety:
        return 0.3, True
    return 1.0, False


def duplicate_detector(ctx: dict) -> list[dict]:
    if not _enabled(ctx["policy"], "duplicate", "content"):
        return []
    features = ctx["features"]
    signals: list[dict] = []

    if features.get("text.exactDup", 0) > 0:
        signals.append(
            make_signal(
                "TEXT_EXACT_DUPLICATE_CROSS_ACCOUNT",
                "content",
                0.98,
                0.95,
                evidence={
                    "matches": [
                        match
                        for match in (ctx["analysis"].get("textMatches") or [])
                        if match.get("kind") == "exact"
                    ][:5],
                    "reviewerId": ctx["review"]["reviewerId"],
                },
                hard=True,
            )
        )

    near = features.get("text.nearDup", 0)
    if near > 0.05:
        signals.append(
            make_signal(
                "TEXT_NEAR_DUPLICATE",
                "content",
                min(0.95, 0.5 + near * 0.45),
                0.7 + min(0.2, near * 0.2),
                evidence={
                    "similarity": round(0.72 + near * 0.28, 3),
                    "matches": [
                        match
                        for match in (ctx["analysis"].get("textMatches") or [])
                        if match.get("kind") == "near"
                    ][:5],
                },
            )
        )

    template = max(features.get("text.templateMatch", 0), features.get("text.templateCoverage", 0))
    if template > 0.25:
        signals.append(
            make_signal(
                "TEXT_TEMPLATE",
                "content",
                min(0.8, 0.35 + template * 0.5),
                0.55 + min(0.25, template * 0.3),
                evidence={
                    "coverage": round(template, 3),
                    "corpusSize": (ctx["analysis"].get("corpus") or {}).get("totalReviews", 0),
                },
            )
        )

    obfuscation = features.get("text.obfuscation", 0)
    if obfuscation >= 0.4:
        signals.append(
            make_signal(
                "TEXT_UNICODE_OBFUSCATION",
                "content",
                min(0.85, 0.3 + obfuscation * 0.55),
                0.8,
                evidence={
                    "zeroWidthRemoved": ctx["normalized"].stats["zeroWidthRemoved"],
                    "homoglyphsMapped": ctx["normalized"].stats["homoglyphsMapped"],
                    "mixedScriptTokens": ctx["normalized"].stats["mixedScriptTokens"],
                },
            )
        )

    evasion = features.get("text.evasionScore", 0)
    if evasion >= 0.4:
        stats = ctx["normalized"].stats
        signals.append(
            make_signal(
                "TEXT_EVASION_ATTEMPT",
                "content",
                min(0.8, 0.3 + evasion * 0.55),
                0.72,
                "The review uses deliberate text-obfuscation patterns (leetspeak, spaced letters, bidi controls, or invisible characters) consistent with evading duplicate or classifier checks.",
                {
                    "evasionScore": round(evasion, 3),
                    "zeroWidth": stats.get("zeroWidthRemoved", 0),
                    "homoglyphs": stats.get("homoglyphsMapped", 0),
                    "leetTokens": stats.get("leetTokens", 0),
                    "spacedLetterRuns": stats.get("spacedLetterRuns", 0),
                    "bidiControls": stats.get("bidiControls", 0),
                },
            )
        )
    return signals


def text_authenticity_detector(ctx: dict) -> list[dict]:
    if not _enabled(ctx["policy"], "text-authenticity", "content"):
        return []
    features = ctx["features"]
    normalized: NormalizedReview = ctx["normalized"]
    language_multiplier = 1.0 if normalized.language == "en" else 0.6
    confidence_base = min(
        0.9, 0.35 + min(0.35, len(normalized.text) / 1200) * (normalized.language_confidence or 0.5)
    )
    safety_style_factor, style_suppressed = _safety_style_factor(features, ctx["policy"])
    signals: list[dict] = []

    injection_distinct = features.get("text.injectionDistinct", 0)
    if injection_distinct >= 1:
        quoted_ratio = features.get("text.injectionQuotedRatio", 0)
        severity = min(0.6, 0.35 + injection_distinct * 0.25)
        if quoted_ratio >= 0.5:
            severity *= 0.5
        severity = min(0.6, severity * language_multiplier)
        if severity >= 0.15:
            signals.append(
                make_signal(
                    "TEXT_PROMPT_INJECTION",
                    "content",
                    severity,
                    0.6,
                    "The review contains phrases that target AI review processors; weak evidence on its own and neutralized before any model input.",
                    {
                        "distinctPatterns": int(injection_distinct),
                        "hitCount": len(normalized.injection_hits),
                        "quotedRatio": round(quoted_ratio, 2),
                        "sanitizedForModel": normalized.model_text != normalized.text,
                    },
                )
            )

    generic = features.get("text.genericness", 0)
    if generic >= 0.7:
        severity = min(0.55, (generic - 0.6) * 1.1) * language_multiplier * safety_style_factor
        if severity >= 0.12:
            signals.append(
                make_signal(
                    "TEXT_GENERIC",
                    "content",
                    severity,
                    confidence_base,
                    "The review is written in generic language with little concrete detail.",
                    {"genericness": round(generic, 3), "styleSuppressed": style_suppressed},
                )
            )

    specificity = features.get("text.specificity", 1)
    if specificity <= 0.18 and len(normalized.text) >= 80:
        severity = 0.3 * language_multiplier * safety_style_factor
        if severity >= 0.12:
            signals.append(
                make_signal(
                    "TEXT_NO_SPECIFICS",
                    "content",
                    severity,
                    confidence_base,
                    "The review lacks measurements, comparisons or firsthand usage details.",
                    {"specificity": round(specificity, 3), "styleSuppressed": style_suppressed},
                )
            )

    mismatch = features.get("text.sentimentMismatch", 0)
    if mismatch >= 0.4:
        severity = min(0.5, mismatch * 0.7) * language_multiplier * safety_style_factor
        if severity >= 0.12:
            signals.append(
                make_signal(
                    "TEXT_SENTIMENT_RATING_MISMATCH",
                    "content",
                    severity,
                    0.55 + min(0.25, normalized.language_confidence * 0.25),
                    "The sentiment of the text conflicts with the star rating.",
                    {
                        "mismatch": round(mismatch, 3),
                        "rating": ctx["review"]["rating"],
                        "styleSuppressed": style_suppressed,
                    },
                )
            )

    promo = features.get("text.promoDensity", 0)
    if promo >= 0.06:
        signals.append(
            make_signal(
                "TEXT_PROMOTIONAL",
                "content",
                min(0.55, promo * 3) * language_multiplier,
                0.65,
                "The review contains unusually dense promotional or superlative language.",
                {"promoDensity": round(promo, 3)},
            )
        )

    llm = features.get("text.llmStyle", 0)
    if llm >= 0.65:
        severity = min(0.35, llm * 0.4) * safety_style_factor
        if severity >= 0.12:
            signals.append(
                make_signal(
                    "TEXT_LLM_STYLE",
                    "content",
                    severity,
                    0.5,
                    "The text shows structural patterns sometimes associated with generated reviews; this is weak evidence on its own.",
                    {"llmStyle": round(llm, 3), "styleSuppressed": style_suppressed},
                )
            )

    return [signal for signal in signals if signal["severity"] >= 0.12]


def reviewer_behaviour_detector(ctx: dict) -> list[dict]:
    if not _enabled(ctx["policy"], "reviewer-behaviour", "behaviour"):
        return []
    features = ctx["features"]
    analysis = ctx["analysis"]
    reviewer = analysis.get("reviewer") or {}
    history_confidence = (
        min(0.9, 0.45 + min(0.4, float(reviewer.get("totalReviews", 0) or 0) / 50))
        if reviewer
        else 0.2
    )
    signals: list[dict] = []

    if features.get("beh.newAccount", 0) > 0 and int(reviewer.get("totalReviews", 0) or 0) <= 1:
        signals.append(
            make_signal(
                "BEH_NEW_ACCOUNT",
                "behaviour",
                0.35,
                history_confidence,
                evidence={
                    "accountAgeDays": round(features.get("beh.accountAgeDays", 0), 1),
                    "totalReviews": reviewer.get("totalReviews", 0),
                },
            )
        )

    velocity = features.get("beh.velocity", 0)
    if velocity >= 0.3:
        signals.append(
            make_signal(
                "BEH_HIGH_VELOCITY",
                "behaviour",
                min(0.7, 0.3 + velocity * 0.45),
                history_confidence,
                evidence={
                    "last24h": reviewer.get("reviewsLast24h", 0),
                    "last7d": reviewer.get("reviewsLast7d", 0),
                    "last30d": reviewer.get("reviewsLast30d", 0),
                    "velocity": round(velocity, 3),
                },
            )
        )

    deviation = features.get("beh.ratingDeviation", 0)
    if deviation >= 0.5:
        signals.append(
            make_signal(
                "BEH_RATING_DEVIATION",
                "behaviour",
                min(0.55, 0.2 + deviation * 0.4),
                0.55,
                evidence={
                    "rating": ctx["review"]["rating"],
                    "itemAverage": (analysis.get("item") or {}).get("averageRating"),
                    "deviation": round(deviation, 3),
                },
            )
        )

    low_entropy = features.get("beh.lowEntropy", 0)
    if low_entropy >= 0.8 and int(reviewer.get("totalReviews", 0) or 0) >= 5:
        signals.append(
            make_signal(
                "BEH_RATING_ENTROPY",
                "behaviour",
                0.55,
                history_confidence,
                evidence={
                    "lowEntropy": round(low_entropy, 3),
                    "totalReviews": reviewer.get("totalReviews", 0),
                },
            )
        )

    five_star = features.get("beh.fiveStarRatio", 0)
    if five_star >= 0.95 and int(reviewer.get("totalReviews", 0) or 0) >= 10:
        signals.append(
            make_signal(
                "BEH_FIVESTAR_PATTERN",
                "behaviour",
                0.5,
                history_confidence,
                evidence={
                    "fiveStarRatio": round(five_star, 3),
                    "totalReviews": reviewer.get("totalReviews", 0),
                },
            )
        )

    prior = features.get("beh.priorFlags", 0)
    appeals_overturned = int(reviewer.get("priorAppealsOverturned", 0) or 0)
    if prior > 0 or appeals_overturned > 0:
        signals.append(
            make_signal(
                "BEH_PRIOR_FLAGS",
                "behaviour",
                min(0.8, 0.25 + prior * 0.5 + features.get("beh.appealsOverturned", 0) * 0.15),
                0.75,
                evidence={
                    "priorFlags": reviewer.get("priorFlags", 0),
                    "appealsOverturned": appeals_overturned,
                },
            )
        )

    category_hopping = features.get("beh.categoryHopping", 0)
    if category_hopping >= 0.7 and velocity >= 0.35:
        signals.append(
            make_signal(
                "BEH_CATEGORY_HOPPING",
                "behaviour",
                0.4,
                history_confidence,
                evidence={"categoryEntropy": reviewer.get("categoryEntropy", 0)},
            )
        )

    if features.get("beh.unverified", 0) > 0:
        signals.append(
            make_signal(
                "BEH_UNVERIFIED",
                "behaviour",
                0.15,
                0.5,
                evidence={"verifiedPurchase": ctx["review"].get("verifiedPurchase")},
            )
        )
    return signals


def temporal_detector(ctx: dict) -> list[dict]:
    if not _enabled(ctx["policy"], "temporal", "temporal"):
        return []
    features = ctx["features"]
    analysis = ctx["analysis"]
    signals: list[dict] = []
    has_baseline = features.get("temp.hasBurstBaseline", 0) > 0
    burst = features.get("temp.burst", 0)

    if burst >= 0.25 and has_baseline:
        signals.append(
            make_signal(
                "TIME_PRODUCT_BURST",
                "temporal",
                min(0.85, 0.3 + burst * 0.55),
                0.7,
                evidence={
                    "reviewsLast24h": (analysis.get("item") or {}).get("recentReviews24h", 0),
                    "expectedPerDay": (analysis.get("item") or {}).get("expectedReviewsPerDay"),
                    "surprise": round(features.get("temp.burstSurprise", 0), 2),
                },
            )
        )

    low_cv = features.get("temp.lowInterArrivalCv", 0)
    if low_cv >= 0.5:
        signals.append(
            make_signal(
                "TIME_LOW_INTERARRIVAL_CV",
                "temporal",
                min(0.7, 0.35 + low_cv * 0.35),
                0.7,
                evidence={
                    "intervals": ((analysis.get("reviewer") or {}).get("recentIntervalsSeconds") or [])[:10],
                    "cv": round(features.get("temp.interArrivalCv", 0), 3),
                },
            )
        )

    if features.get("temp.impossibleIntervals", 0) > 0:
        signals.append(
            make_signal(
                "TIME_IMPOSSIBLE_INTERVALS",
                "temporal",
                0.7,
                0.8,
                evidence={"minIntervalSeconds": features.get("temp.minIntervalSeconds", 0)},
            )
        )

    sync = features.get("temp.sync", 0)
    if sync >= 0.3:
        signals.append(
            make_signal(
                "TIME_SYNC_POSTING",
                "temporal",
                min(0.65, 0.3 + sync * 0.35),
                0.6,
                evidence={"reviewsWithin10Minutes": features.get("temp.syncCount", 0)},
            )
        )

    if features.get("temp.reviewWithinHourOfSignup", 0) > 0:
        signals.append(
            make_signal(
                "TIME_REVIEW_AFTER_SIGNUP",
                "temporal",
                0.3,
                0.6,
                evidence={"accountAgeHours": round(features.get("temp.ageHours", 0), 2)},
            )
        )
    return signals


def media_detector(ctx: dict) -> list[dict]:
    if not _enabled(ctx["policy"], "media", "media"):
        return []
    features = ctx["features"]
    if features.get("media.present", 0) == 0:
        return []
    signals: list[dict] = []
    matches = ctx["analysis"].get("mediaMatches") or []

    if features.get("media.exactReuse", 0) > 0:
        signals.append(
            make_signal(
                "MEDIA_EXACT_REUSE",
                "media",
                0.95,
                0.9,
                evidence={"matches": [m for m in matches if m.get("kind") == "exact"][:5]},
                hard=True,
            )
        )
    near_reuse = features.get("media.nearReuse", 0)
    if near_reuse >= 0.25:
        signals.append(
            make_signal(
                "MEDIA_NEAR_REUSE",
                "media",
                min(0.8, 0.35 + near_reuse * 0.45),
                0.7,
                evidence={
                    "similarity": round(near_reuse, 3),
                    "matches": [m for m in matches if m.get("kind") == "near"][:5],
                },
            )
        )
    if features.get("media.exifStripped", 0) > 0:
        signals.append(
            make_signal(
                "MEDIA_EXIF_STRIPPED",
                "media",
                0.2,
                0.4,
                "The image has no camera metadata. Many platforms strip metadata, so this is weak evidence.",
                {"mediaCount": features.get("media.count", 0)},
            )
        )
    if features.get("media.editSoftware", 0) > 0:
        signals.append(
            make_signal(
                "MEDIA_EDIT_SOFTWARE",
                "media",
                0.25,
                0.45,
                "Image metadata references photo-editing software.",
                {"mediaCount": features.get("media.count", 0)},
            )
        )
    if features.get("media.timeMismatch", 0) > 0:
        signals.append(
            make_signal(
                "MEDIA_TIME_MISMATCH",
                "media",
                0.4,
                0.55,
                "The captured-image timestamp is inconsistent with the review date.",
                {"mediaCount": features.get("media.count", 0)},
            )
        )
    if features.get("media.screenshot", 0) > 0:
        signals.append(
            make_signal(
                "MEDIA_SCREENSHOT",
                "media",
                0.15,
                0.35,
                "The uploaded image appears to be a screenshot rather than an original photo.",
                {"mediaCount": features.get("media.count", 0)},
            )
        )
    return signals


def network_detector(ctx: dict) -> list[dict]:
    if not _enabled(ctx["policy"], "network", "network"):
        return []
    features = ctx["features"]
    signals: list[dict] = []

    device_reuse = features.get("net.deviceReuse", 0)
    if device_reuse >= 0.4:
        signals.append(
            make_signal(
                "NET_DEVICE_REUSE",
                "network",
                min(0.75, 0.25 + device_reuse * 0.55),
                0.6,
                evidence={"accountsOnDevice": features.get("net.accountsOnDevice", 0)},
            )
        )
    subnet_reuse = features.get("net.subnetReuse", 0)
    if subnet_reuse >= 0.5:
        signals.append(
            make_signal(
                "NET_SHARED_SUBNET",
                "network",
                min(0.55, 0.18 + subnet_reuse * 0.35),
                0.4,
                "Many reviewer accounts recently originated from the same subnet. Shared networks and carrier NAT can produce this legitimately.",
                {"accountsOnSubnet": features.get("net.accountsOnSubnet", 0)},
            )
        )
    if features.get("net.headless", 0) > 0:
        signals.append(
            make_signal(
                "NET_UA_HEADLESS",
                "network",
                0.4,
                0.55,
                "The request user agent indicates an automated or headless browser.",
                {"headless": True},
            )
        )
    if features.get("net.datacenter", 0) > 0:
        signals.append(
            make_signal(
                "NET_DATACENTER_ASN",
                "network",
                0.25,
                0.45,
                "The request originated from a datacenter network, which is unusual for consumer reviews.",
                {"datacenter": True},
            )
        )
    if features.get("net.localeMismatch", 0) > 0:
        signals.append(
            make_signal(
                "NET_LOCALE_MISMATCH",
                "network",
                0.2,
                0.35,
                "The reviewer locale does not match the review language.",
                {"localeMismatch": True},
            )
        )
    return signals


def rating_detector(ctx: dict) -> list[dict]:
    if not _enabled(ctx["policy"], "rating", "rating"):
        return []
    features = ctx["features"]
    n = features.get("rating.sampleSize", 0)
    if n < 30:
        return []
    confidence = 0.85 if n >= 100 else 0.6
    signals: list[dict] = []

    excess = features.get("rating.excessFiveStar", 0)
    if excess >= 0.12:
        signals.append(
            make_signal(
                "RATING_EXCESS_FIVESTAR",
                "rating",
                min(0.65, excess * 1.8),
                confidence,
                evidence={"excess": round(excess, 3), "sampleSize": n},
            )
        )
    chi_severity = features.get("rating.chiSeverity", 0)
    if chi_severity > 0:
        signals.append(
            make_signal(
                "RATING_DISTRIBUTION_ANOMALY",
                "rating",
                min(0.6, chi_severity * 0.6),
                confidence,
                evidence={"chiSquare": round(features.get("rating.chiSquare", 0), 2), "sampleSize": n},
            )
        )
    bimodality = features.get("rating.bimodality", 0)
    # A J-shaped marketplace baseline already scores ~0.66, so 0.6 flagged
    # almost every item. 0.8 isolates genuinely polarized distributions.
    if bimodality >= 0.8:
        signals.append(
            make_signal(
                "RATING_BIMODAL",
                "rating",
                min(0.5, (bimodality - 0.5) * 1.1),
                confidence,
                evidence={"bimodality": round(bimodality, 3), "sampleSize": n},
            )
        )
    mean_shift = features.get("rating.meanShift", 0)
    if mean_shift >= 0.5:
        signals.append(
            make_signal(
                "RATING_MEAN_SHIFT",
                "rating",
                min(0.55, mean_shift * 0.5),
                confidence,
                evidence={"meanShift": round(mean_shift, 3), "sampleSize": n},
            )
        )
    return signals


def policy_detector(ctx: dict) -> list[dict]:
    if not _enabled(ctx["policy"], "policy", "policy"):
        return []
    text = ctx["normalized"].text
    review = ctx["review"]
    analysis = ctx["analysis"]
    features = ctx["features"]
    signals: list[dict] = []

    incentive_score = 0.0
    matched: list[str] = []
    for code, regex, weight in INCENTIVE_PATTERNS:
        if regex.search(text):
            incentive_score += weight
            matched.append(code)
    incentive_score = min(1.0, incentive_score)
    if incentive_score > 0:
        signals.append(
            make_signal(
                "POLICY_INCENTIVE_LANGUAGE",
                "policy",
                min(0.7, 0.3 + incentive_score * 0.4),
                0.7,
                "The review contains language suggesting an incentive, sponsorship, or review-gating request.",
                {"patterns": matched},
            )
        )

    conditional = [code for code, regex in CONDITIONAL_INCENTIVE_PATTERNS if regex.search(text)]
    if conditional:
        signals.append(
            make_signal(
                "POLICY_CONDITIONAL_INCENTIVE",
                "policy",
                min(0.75, 0.45 + 0.15 * len(conditional)),
                0.7,
                "The text offers compensation conditioned on a rating direction, which is prohibited by 16 CFR § 465.4 regardless of disclosure.",
                {"patterns": conditional},
            )
        )

    suppression = [code for code, regex in SUPPRESSION_THREAT_PATTERNS if regex.search(text)]
    if suppression:
        signals.append(
            make_signal(
                "POLICY_REVIEW_SUPPRESSION_OFFER",
                "policy",
                min(0.7, 0.4 + 0.15 * len(suppression)),
                0.65,
                "The text appears to condition refunds or threaten legal action to coerce review edits or removal (16 CFR § 465.7).",
                {"patterns": suppression},
            )
        )

    relationship = review.get("reviewerRelationship") or (analysis.get("reviewer") or {}).get(
        "relationship"
    )
    is_insider = relationship is not None and relationship != "customer"
    self_assert = any(regex.search(text) for _code, regex in INSIDER_SELF_ASSERT_PATTERNS)
    disclosed = any(regex.search(text) for _code, regex in DISCLOSURE_PATTERNS) or features.get(
        "text.disclosure", 0
    ) > 0
    if is_insider and not disclosed:
        signals.append(
            make_signal(
                "POLICY_UNDISCLOSED_INSIDER",
                "policy",
                0.35 if self_assert else 0.5,
                0.75,
                "A material reviewer relationship is declared by the source but no disclosure appears in the text (16 CFR § 465.5).",
                {"relationship": relationship, "selfAsserted": self_assert, "disclosurePresent": False},
            )
        )

    metadata = review.get("metadata") or {}
    if metadata.get("gateFunnel") is True:
        signals.append(
            make_signal(
                "POLICY_GATING_EVIDENCE",
                "policy",
                0.3,
                0.9,
                "Caller metadata marks a pre-publication rating gate for this submission; compliance review may be required (not a legal determination).",
                {"gateFunnel": True},
            )
        )
    if metadata.get("purchasedEngagement") is True:
        signals.append(
            make_signal(
                "POLICY_ENGAGEMENT_PURCHASE",
                "policy",
                0.45,
                0.8,
                "Caller metadata indicates bought social engagement associated with this review (16 CFR § 465.8).",
                {"purchasedEngagement": True},
            )
        )

    stats = ctx["normalized"].stats
    contact_count = stats["urlCount"] + stats["emailCount"] + stats["phoneCount"]
    if contact_count > 0:
        signals.append(
            make_signal(
                "POLICY_CONTACT_INFO",
                "policy",
                0.15,
                0.5,
                "The review contains contact details or outbound links.",
                {
                    "urls": stats["urlCount"],
                    "emails": stats["emailCount"],
                    "phones": stats["phoneCount"],
                },
            )
        )
    return signals


def safety_detector(ctx: dict) -> list[dict]:
    if not _enabled(ctx["policy"], "safety", "policy"):
        return []
    if ctx["features"].get("safety.present", 0) <= 0:
        return []
    text = ctx["normalized"].text
    categories: dict[str, int] = {}
    for category, _weight, regex in SAFETY_INCIDENT_PATTERNS:
        count = len(regex.findall(text))
        if count > 0:
            categories[category] = count
    if not categories:
        return []
    total_hits = sum(categories.values())
    severity = min(0.95, 0.5 + 0.15 * (len(categories) - 1) + 0.05 * total_hits)
    return [
        make_signal(
            "SAFETY_REVIEW",
            "policy",
            severity,
            0.75,
            "The review reports a personal-safety incident. Routed to the human safety channel; not scored as fraud evidence.",
            {
                "categories": sorted(categories),
                "hits": total_hits,
                "distressStyle": ctx["features"].get("safety.distressStyle", 0) > 0,
            },
        )
    ]


def graph_detector(ctx: dict) -> list[dict]:
    if not _enabled(ctx["policy"], "graph", "graph"):
        return []
    campaign = ctx["analysis"].get("campaign")
    if not campaign or int(campaign.get("memberCount", 0)) < 3:
        return []
    families = campaign.get("signalFamilies") or []
    family_multiplier = 1.0 if len(families) >= 2 else 0.55
    severity = min(0.9, float(campaign.get("score", 0)) * 0.85 * family_multiplier)
    return [
        make_signal(
            "GRAPH_CAMPAIGN",
            "graph",
            severity,
            0.7 if len(families) >= 2 else 0.4,
            evidence={
                "campaignId": campaign.get("id"),
                "memberCount": campaign.get("memberCount"),
                "signalFamilies": families,
                "campaignScore": round(float(campaign.get("score", 0)), 3),
            },
        )
    ]


def semantic_detector(ctx: dict) -> list[dict]:
    if not _enabled(ctx["policy"], "semantic", "content"):
        return []
    semantic = ctx["analysis"].get("semantic")
    if not semantic:
        return []
    signals: list[dict] = []
    similarity = semantic.get("paraphraseSimilarity")
    if similarity is not None and float(similarity) >= 0.86:
        signals.append(
            make_signal(
                "SEM_PARAPHRASE_CLUSTER",
                "content",
                min(0.7, 0.3 + (float(similarity) - 0.8) * 2.5),
                0.65,
                "A semantic model found a close paraphrase of another account's review.",
                {
                    "similarity": round(float(similarity), 3),
                    "neighborId": semantic.get("paraphraseNeighborId"),
                },
            )
        )
    likelihood = semantic.get("llmLikelihood")
    if likelihood is not None and float(likelihood) >= 0.8:
        signals.append(
            make_signal(
                "SEM_LLM_TEXT_LIKELIHOOD",
                "content",
                min(0.35, float(likelihood) * 0.4),
                0.45,
                "A local classifier estimated a high likelihood of machine-generated text; this is weak and imperfect evidence.",
                {"likelihood": round(float(likelihood), 3)},
            )
        )
    return signals


DETECTORS = (
    duplicate_detector,
    text_authenticity_detector,
    reviewer_behaviour_detector,
    temporal_detector,
    media_detector,
    network_detector,
    rating_detector,
    policy_detector,
    safety_detector,
    graph_detector,
    semantic_detector,
)


def run_detectors(ctx: dict) -> list[dict]:
    signals: list[dict] = []
    for detector in DETECTORS:
        produced = detector(ctx)
        signals.extend(produced)
    signals.sort(key=lambda signal: signal["severity"] * signal["confidence"], reverse=True)
    return signals
