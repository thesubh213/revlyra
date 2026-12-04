"""Learned evidence fusion (parity with scoring/evidence.ts).

Per-reason-code log-likelihood ratios are learned from labelled data with
Beta(1,1) smoothing. At inference they are weighted by detector confidence and
summed in log-odds space, then blended with family fusion by
``policy.evidenceWeight``.
"""

from __future__ import annotations

import math

EVIDENCE_LLR_MIN = -2.0
EVIDENCE_LLR_MAX = 5.0
EVIDENCE_TOTAL_MIN = -3.0
EVIDENCE_TOTAL_MAX = 6.0

NON_SCORING_CODES = {"SAFETY_REVIEW", "DETECTOR_ERROR", "TEXT_PROMPT_INJECTION"}


def clamp(value: float, minimum: float, maximum: float) -> float:
    return min(maximum, max(minimum, value))


def evidence_contribution(signal: dict, artifact: dict | None) -> dict | None:
    if not artifact:
        return None
    code = signal.get("code")
    if code in NON_SCORING_CODES:
        return None
    stat = (artifact.get("codes") or {}).get(code)
    if not stat:
        return None
    llr = clamp(float(stat.get("llr", 0.0)), EVIDENCE_LLR_MIN, EVIDENCE_LLR_MAX)
    hard_boost = 1.25 if signal.get("hard") is True else 1.0
    weight = clamp(float(signal.get("confidence", 0.0)), 0.0, 1.0) * hard_boost
    return {
        "code": code,
        "family": signal.get("family"),
        "llr": round(llr, 4),
        "weight": round(weight, 4),
        "contribution": round(llr * weight, 4),
    }


def evidence_logit(signals: list[dict], artifact: dict | None) -> tuple[float, list[dict]]:
    if not artifact:
        return 0.0, []
    contributions: list[dict] = []
    total = 0.0
    for signal in signals:
        contribution = evidence_contribution(signal, artifact)
        if not contribution:
            continue
        contributions.append(contribution)
        total += contribution["contribution"]
    contributions.sort(key=lambda item: item["contribution"], reverse=True)
    return round(clamp(total, EVIDENCE_TOTAL_MIN, EVIDENCE_TOTAL_MAX), 4), contributions


def fit_evidence_artifact(
    observations: list[dict],
    *,
    version: str = "evidence-v1",
    prior: float | None = None,
    min_support: int = 25,
) -> dict:
    """Fit per-code LLRs from binary labels and observed reason codes."""
    positives = sum(1 for entry in observations if entry["label"] == 1)
    negatives = len(observations) - positives
    if prior is None:
        prior = math.log(positives / negatives) if positives > 0 and negatives > 0 else 0.0

    counts: dict[str, dict[str, int]] = {}
    for observation in observations:
        for code in set(observation["codes"]):
            bucket = counts.setdefault(code, {"positives": 0, "negatives": 0})
            if observation["label"] == 1:
                bucket["positives"] += 1
            else:
                bucket["negatives"] += 1

    codes: dict[str, dict] = {}
    for code, bucket in counts.items():
        support = bucket["positives"] + bucket["negatives"]
        if support < min_support:
            continue
        with_code = (bucket["positives"] + 1) / (positives + 2)
        without_code = (bucket["negatives"] + 1) / (negatives + 2)
        llr = math.log(with_code / without_code)
        codes[code] = {
            "llr": round(clamp(llr, EVIDENCE_LLR_MIN, EVIDENCE_LLR_MAX), 4),
            "support": support,
            "precision": round((bucket["positives"] + 1) / (support + 2), 4),
        }

    return {
        "version": version,
        "prior": round(prior, 4),
        "codes": codes,
    }
