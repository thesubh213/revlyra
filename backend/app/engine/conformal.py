"""Split conformal risk control (parity with scoring/conformal.ts).

Two empirical p-values are computed from labelled calibration scores:

    p_clean        = (1 + #{clean score >= s}) / (n_clean + 1)
    p_manipulation = (1 + #{attack score <= s}) / (n_attack + 1)

A label survives when its p-value exceeds alpha. Excluding ``clean`` therefore
happens with probability at most alpha on exchangeable clean traffic, which
bounds the false-positive rate without distributional assumptions.
"""

from __future__ import annotations


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return min(maximum, max(minimum, value))


def conformal_p_clean(score: float, clean_scores: list[float]) -> float:
    if not clean_scores:
        return 1.0
    at_least = sum(1 for value in clean_scores if value >= score)
    return (1 + at_least) / (len(clean_scores) + 1)


def conformal_p_manipulation(score: float, attack_scores: list[float]) -> float:
    if not attack_scores:
        return 1.0
    at_most = sum(1 for value in attack_scores if value <= score)
    return (1 + at_most) / (len(attack_scores) + 1)


def conformal_evaluate(
    score: float,
    artifact: dict | None,
    *,
    alpha: float | None = None,
    min_calibration_size: int = 50,
) -> dict | None:
    if not artifact:
        return None
    level = _clamp(float(alpha if alpha is not None else artifact.get("alpha", 0.1)), 0.001, 0.5)
    if int(artifact.get("calibrationSize", 0)) < min_calibration_size:
        return None

    clean = sorted(float(value) for value in artifact.get("cleanScores") or [])
    attacks = sorted(float(value) for value in artifact.get("attackScores") or [])
    if not clean or not attacks:
        return None

    p_clean = conformal_p_clean(score, clean)
    p_manipulation = conformal_p_manipulation(score, attacks)
    prediction_set: list[str] = []
    if p_clean > level:
        prediction_set.append("clean")
    if p_manipulation > level:
        prediction_set.append("manipulation")

    return {
        "alpha": level,
        "pClean": round(p_clean, 6),
        "pManipulation": round(p_manipulation, 6),
        "predictionSet": prediction_set,
        "abstain": len(prediction_set) == 2,
        "calibrationSize": int(artifact.get("calibrationSize", 0)),
        "version": artifact.get("version", "conformal"),
    }


def downsample_scores(scores: list[float], limit: int = 1001) -> list[float]:
    ordered = sorted(float(value) for value in scores if value == value)
    if len(ordered) <= limit:
        return ordered
    out: list[float] = []
    for index in range(limit):
        position = round((index / (limit - 1)) * (len(ordered) - 1))
        out.append(ordered[position])
    return out


def quantile(sorted_values: list[float], probability: float) -> float:
    if not sorted_values:
        return 0.0
    p = _clamp(probability, 0.0, 1.0)
    position = p * (len(sorted_values) - 1)
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = position - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight
