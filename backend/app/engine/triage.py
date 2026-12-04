"""Human-review triage (parity with scoring/triage.ts).

Ranks the moderation queue by information value: proximity to the policy
boundary, score uncertainty, cross-family disagreement, missing context,
conformal abstention and safety routing.
"""

from __future__ import annotations

import math


def _clamp(value: float, minimum: float = 0.0, maximum: float = 1.0) -> float:
    return min(maximum, max(minimum, value))


def binary_entropy(probability: float) -> float:
    p = _clamp(probability, 1e-9, 1 - 1e-9)
    return -(p * math.log2(p) + (1 - p) * math.log2(1 - p))


def family_disagreement(family_scores: dict[str, float]) -> float:
    values = sorted(
        (float(value) if math.isfinite(float(value)) else 0.0 for value in family_scores.values()),
        reverse=True,
    )
    if len(values) < 2:
        return 0.0
    top, second = values[0], values[1]
    if top <= 0:
        return 0.0
    return _clamp((top - second) / top) * _clamp(top / 0.5)


def triage_analysis(result: dict, options: dict | None = None) -> dict:
    options = options or {}
    hold = float(options.get("holdThreshold", 0.75))
    score = _clamp(float(result.get("score", 0.0)))
    distance = abs(score - hold)
    sigma = 0.09
    near_boundary = distance <= 0.12
    boundary = math.exp(-(distance * distance) / (2 * sigma * sigma))
    uncertainty = binary_entropy(score)
    disagreement = family_disagreement(result.get("familyScores") or {})
    incompleteness = 1 - _clamp(float(result.get("dataCompleteness", 1.0)))
    abstain = (result.get("conformal") or {}).get("abstain") is True
    safety = (result.get("safety") or {}).get("routed") is True

    raw = (
        float(options.get("boundaryWeight", 0.3)) * boundary
        + float(options.get("uncertaintyWeight", 0.2)) * _clamp(uncertainty)
        + float(options.get("disagreementWeight", 0.2)) * disagreement
        + float(options.get("incompletenessWeight", 0.15)) * incompleteness
        + float(options.get("abstainBoost", 0.15)) * (1.0 if abstain else 0.0)
        + float(options.get("safetyBoost", 0.5)) * (1.0 if safety else 0.0)
    )
    priority = round(_clamp(raw), 4)
    band = (
        "urgent"
        if safety or priority >= 0.72
        else "review"
        if priority >= 0.5
        else "watch"
        if priority >= 0.3
        else "routine"
    )

    reasons: list[str] = []
    if safety:
        reasons.append("SAFETY_ROUTED")
    if abstain:
        reasons.append("CONFORMAL_ABSTAIN")
    if near_boundary:
        reasons.append("NEAR_DECISION_BOUNDARY")
    if disagreement >= 0.5:
        reasons.append("FAMILIES_DISAGREE")
    if incompleteness >= 0.4:
        reasons.append("INCOMPLETE_CONTEXT")
    if _clamp(uncertainty) >= 0.85 and not near_boundary:
        reasons.append("MODEL_UNCERTAIN")

    return {
        "priority": priority,
        "band": band,
        "reasons": reasons,
        "nearBoundary": near_boundary,
        "uncertainty": round(_clamp(uncertainty), 4),
        "familyDisagreement": round(disagreement, 4),
    }
