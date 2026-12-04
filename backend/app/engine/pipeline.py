"""Review analysis pipeline: normalize → features → detectors → fuse → explain."""

from __future__ import annotations

import math
import time
from datetime import datetime, timezone

from .codes import SIGNAL_FAMILIES
from .conformal import conformal_evaluate
from .detectors import run_detectors
from .evidence import evidence_logit
from .features import extract_features
from .model import calibrate, feature_contributions, load_model, logit, score_model, sigmoid
from .normalize import normalize_review
from .policy import get_policy
from .triage import triage_analysis

MAX_TEXT_LENGTH = 20_000
DECISION_ORDER = ["allow", "label", "downrank", "hold", "escalate", "remove"]


class ReviewValidationError(ValueError):
    def __init__(self, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = "VALIDATION_ERROR"
        self.details = details or {}


def _decision_at_least(current: str, floor: str) -> str:
    return current if DECISION_ORDER.index(current) >= DECISION_ORDER.index(floor) else floor


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_review(review: dict) -> dict:
    if not isinstance(review, dict):
        raise ReviewValidationError("Review must be an object.")
    for field in ("itemId", "reviewerId"):
        value = review.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ReviewValidationError(f"Review.{field} is required.", {"field": field})
    rating = review.get("rating")
    if not isinstance(rating, (int, float)) or not math.isfinite(float(rating)):
        raise ReviewValidationError("Review.rating must be a number between 1 and 5.", {"field": "rating"})
    if float(rating) < 1 or float(rating) > 5:
        raise ReviewValidationError(
            "Review.rating must be between 1 and 5.", {"field": "rating", "value": rating}
        )
    submitted = review.get("submittedAt")
    if submitted is None:
        raise ReviewValidationError("Review.submittedAt must be a valid ISO date.", {"field": "submittedAt"})
    try:
        datetime.fromisoformat(str(submitted).replace("Z", "+00:00"))
    except ValueError as error:
        raise ReviewValidationError(
            "Review.submittedAt must be a valid ISO date.", {"field": "submittedAt"}
        ) from error
    if not isinstance(review.get("text"), str):
        raise ReviewValidationError("Review.text must be a string.", {"field": "text"})

    normalized = dict(review)
    normalized.setdefault("id", f"{review['itemId']}:{review['reviewerId']}:{review['submittedAt']}")
    normalized["text"] = review["text"][:MAX_TEXT_LENGTH]
    normalized["rating"] = round(float(rating) * 10) / 10
    return normalized


def aggregate_families(signals: list[dict]) -> dict[str, dict]:
    details = {
        family: {"score": 0.0, "rawMax": 0.0, "count": 0, "hard": False}
        for family in SIGNAL_FAMILIES
    }
    for signal in signals:
        bucket = details[signal["family"]]
        bucket["count"] += 1
        bucket["rawMax"] = max(bucket["rawMax"], signal["severity"] * signal["confidence"])
        bucket["hard"] = bucket["hard"] or signal.get("hard") is True
    for family in SIGNAL_FAMILIES:
        bucket = details[family]
        corroboration = max(0, bucket["count"] - 1)
        bucket["score"] = min(1.0, bucket["rawMax"] + 0.15 * min(1.0, corroboration / 3))
    return details


def compute_data_completeness(review: dict, analysis: dict) -> float:
    text = 1.0 if len(str(review.get("text", "")).strip()) > 0 else 0.0
    reviewer = 1.0 if analysis.get("reviewer") else 0.0
    item = 1.0 if analysis.get("item") else 0.0
    corpus = 1.0 if (analysis.get("corpus") or {}).get("totalReviews", 0) >= 50 else 0.0
    context = review.get("context") or {}
    has_context = 1.0 if any(value is not None for value in context.values()) else 0.0
    media = review.get("media") or []
    has_media = len(media) > 0
    media_analyzed = (
        (1.0 if all(item.get("sha256") or item.get("phash") or item.get("exif") for item in media) else 0.0)
        if has_media
        else 1.0
    )
    graph = 1.0 if analysis.get("campaign") else 0.5
    return (
        text * 0.3
        + reviewer * 0.2
        + item * 0.15
        + corpus * 0.15
        + has_context * 0.1
        + media_analyzed * 0.05
        + graph * 0.05
    )


def compute_confidence(signals: list[dict], data_completeness: float, model: dict, analysis: dict) -> float:
    if not signals:
        return min(0.35, 0.15 + data_completeness * 0.2)
    top = signals[:5]
    average_signal_confidence = sum(signal["confidence"] for signal in top) / len(top)
    families = len({signal["family"] for signal in signals})
    model_quality = model.get("metrics", {}).get("calibrationStatus")
    model_quality = min(1.0, max(0.0, float(model_quality))) if model_quality is not None else 0.5
    confidence = (
        0.35 * data_completeness
        + 0.45 * average_signal_confidence
        + 0.1 * min(1.0, families / 3)
        + 0.1 * model_quality
    )
    if (analysis.get("corpus") or {}).get("totalReviews", 0) < 50:
        confidence -= 0.05
    if not analysis.get("reviewer"):
        confidence -= 0.05
    return min(0.99, max(0.05, confidence))


def fuse(signals: list[dict], features: dict, policy: dict, model: dict, review: dict, analysis: dict) -> dict:
    family_details = aggregate_families(signals)
    family_scores: dict[str, float] = {}
    value = float(policy["intercept"])
    for family in SIGNAL_FAMILIES:
        score = 0.0 if family in policy.get("disabledFamilies", []) else family_details[family]["score"]
        family_scores[family] = score
        value += float(policy["familyWeights"][family]) * score

    raw_model_score = score_model(features, model)
    model_score = calibrate(raw_model_score, model)
    value += float(policy["modelWeight"]) * logit(model_score)

    evidence_value, evidence_contributions = evidence_logit(signals, model.get("evidence"))
    value += float(policy.get("evidenceWeight", 0.0)) * evidence_value

    score = sigmoid(value)
    if any(signal.get("hard") is True for signal in signals):
        score = max(score, float(policy["hardFlagFloor"]))
    score = min(0.999, max(0.0, score))

    data_completeness = compute_data_completeness(review, analysis)
    confidence = compute_confidence(signals, data_completeness, model, analysis)
    return {
        "score": score,
        "confidence": confidence,
        "dataCompleteness": data_completeness,
        "modelScore": model_score,
        "familyDetails": family_details,
        "familyScores": family_scores,
        "evidenceLogit": evidence_value,
        "evidenceContributions": evidence_contributions,
    }


def decide(score: float, confidence: float, policy: dict) -> str:
    thresholds = policy["thresholds"]
    if score >= thresholds["remove"]:
        return "remove" if policy.get("autoRemove") and confidence >= policy["minConfidenceForRemove"] else "escalate"
    if score >= thresholds["escalate"]:
        return "escalate"
    if score >= thresholds["hold"]:
        return "hold"
    if score >= thresholds["downrank"]:
        return "downrank"
    if score >= thresholds["label"]:
        return "label"
    return "allow"


def risk_band(score: float, policy: dict) -> str:
    thresholds = policy["thresholds"]
    if score >= thresholds["escalate"]:
        return "critical"
    if score >= thresholds["hold"]:
        return "high"
    if score >= thresholds["label"]:
        return "medium"
    return "low"


def build_reasons(signals: list[dict], policy: dict) -> list[dict]:
    reasons = []
    for signal in signals:
        weight = float(policy["familyWeights"][signal["family"]])
        contribution = weight * signal["severity"] * signal["confidence"]
        reasons.append(
            {
                "code": signal["code"],
                "family": signal["family"],
                "contribution": round(contribution, 4),
                "severity": signal["severity"],
                "confidence": signal["confidence"],
                "message": signal["explanation"],
                "evidence": signal["evidence"],
            }
        )
    reasons.sort(key=lambda reason: reason["contribution"], reverse=True)
    return reasons


def analyze_review(review_input: dict, analysis: dict | None = None, options: dict | None = None) -> dict:
    started = time.perf_counter()
    review = validate_review(review_input)
    analysis = dict(analysis or {})
    options = options or {}
    policy = get_policy(options.get("policy"))
    model = options.get("model") or load_model()
    now = options.get("now") or analysis.get("now") or _now_iso()
    analysis["now"] = now

    normalize_started = time.perf_counter()
    normalized = normalize_review(review["text"])
    normalize_elapsed = time.perf_counter() - normalize_started

    feature_started = time.perf_counter()
    features = extract_features(review, normalized, analysis)
    feature_elapsed = time.perf_counter() - feature_started

    detector_started = time.perf_counter()
    ctx = {"review": review, "analysis": analysis, "features": features, "normalized": normalized, "policy": policy}
    signals = run_detectors(ctx)
    detector_elapsed = time.perf_counter() - detector_started

    fusion_started = time.perf_counter()
    fused = fuse(signals, features, policy, model, review, analysis)
    score = fused["score"]
    decision = decide(score, fused["confidence"], policy)
    band = risk_band(score, policy)
    reasons = build_reasons(signals, policy)
    conformal_config = policy.get("conformal") or {}
    conformal = None
    if conformal_config.get("enabled", True) is not False:
        conformal = conformal_evaluate(
            score,
            model.get("conformal"),
            alpha=conformal_config.get("alpha"),
            min_calibration_size=int(conformal_config.get("minCalibrationSize", 100)),
        )
    if (
        decision == "remove"
        and conformal_config.get("vetoAutoRemove", True) is not False
        and conformal
        and "clean" in conformal["predictionSet"]
    ):
        decision = "escalate"
    contributions = feature_contributions(features, model)
    fusion_elapsed = time.perf_counter() - fusion_started

    safety = None
    safety_signal = next((signal for signal in signals if signal["code"] == "SAFETY_REVIEW"), None)
    if safety_signal and (policy.get("safety") or {}).get("enabled", True) is not False:
        decision = "escalate" if decision == "remove" else _decision_at_least(decision, "escalate")
        safety = {
            "routed": True,
            "categories": safety_signal["evidence"].get("categories", []),
            "styleSuppressed": (policy.get("safety") or {}).get("styleSuppression", True)
            and features.get("safety.present", 0) > 0,
        }

    provisional = features.get("media.present", 0) > 0 and features.get("media.provisional", 0) > 0
    total_elapsed = round((time.perf_counter() - started) * 1000, 3)

    triage = triage_analysis(
        {
            "score": score,
            "familyScores": fused["familyScores"],
            "dataCompleteness": fused["dataCompleteness"],
            "safety": safety,
            "conformal": conformal,
        },
        {"holdThreshold": policy["thresholds"]["hold"]},
    )

    result = {
        "reviewId": review.get("id"),
        "score": score,
        "band": band,
        "decision": decision,
        "confidence": fused["confidence"],
        "dataCompleteness": fused["dataCompleteness"],
        "signals": signals,
        "reasons": reasons,
        "familyScores": fused["familyScores"],
        "familyDetails": fused["familyDetails"],
        "modelScore": fused["modelScore"],
        "modelVersion": model.get("version"),
        "policyVersion": policy.get("version"),
        "provisional": provisional,
        "triage": triage,
        "evidence": {
            "logit": fused["evidenceLogit"],
            "applied": bool(model.get("evidence")) and float(policy.get("evidenceWeight", 0)) > 0,
            "contributions": fused["evidenceContributions"],
        },
        "timings": {
            "normalize": round(normalize_elapsed * 1000, 3),
            "features": round(feature_elapsed * 1000, 3),
            "detectors": round(detector_elapsed * 1000, 3),
            "fusion": round(fusion_elapsed * 1000, 3),
            "total": total_elapsed,
        },
    }
    if safety:
        result["safety"] = safety
    if conformal:
        result["conformal"] = conformal
    if contributions:
        result["contributions"] = contributions
    result["features"] = features
    return result
