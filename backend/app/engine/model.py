"""Trained risk model artifact loading, scoring and calibration."""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

ARTIFACT_DIR = Path(__file__).resolve().parent.parent / "model" / "artifacts"
ARTIFACT_PATH = ARTIFACT_DIR / "revlyra-risk-v3.json"
LEGACY_ARTIFACT_PATH = ARTIFACT_DIR / "revlyra-risk-v2.json"
EVALUATION_PATH = ARTIFACT_DIR / "revlyra-risk-v3.evaluation.json"
TRAINING_REPORT_PATH = ARTIFACT_DIR / "revlyra-risk-v3.training.json"
CALIBRATION_PATH = ARTIFACT_DIR / "revlyra-calibration.json"

# Hand-tuned fallback (mirrors packages/core/src/model/baseline.json) so the
# service still starts before the first training run has been executed.
FALLBACK_MODEL = {
    "version": "2026.10.1-fallback",
    "featureSpecVersion": "1.0.0",
    "intercept": -3.05,
    "weights": {
        "text.exactDup": 3.2,
        "text.nearDup": 1.9,
        "text.templateMatch": 0.9,
        "text.templateCoverage": 0.8,
        "text.genericness": 0.5,
        "text.specificity": -0.8,
        "text.sentimentMismatch": 0.7,
        "text.promoDensity": 0.6,
        "text.llmStyle": 0.35,
        "text.obfuscation": 1.1,
        "beh.newAccount": 0.6,
        "beh.velocity": 1.2,
        "beh.ratingDeviation": 0.8,
        "beh.lowEntropy": 0.7,
        "beh.fiveStarRatio": 0.8,
        "beh.priorFlags": 1.6,
        "beh.unverified": 0.2,
        "beh.categoryHopping": 0.5,
        "temp.burst": 1.1,
        "temp.lowInterArrivalCv": 0.9,
        "temp.impossibleIntervals": 1.0,
        "temp.sync": 1.0,
        "temp.reviewWithinHourOfSignup": 0.5,
        "net.deviceReuse": 1.0,
        "net.subnetReuse": 0.4,
        "net.headless": 0.6,
        "net.datacenter": 0.3,
        "net.localeMismatch": 0.2,
        "media.exactReuse": 2.8,
        "media.nearReuse": 1.6,
        "media.exifStripped": 0.2,
        "media.editSoftware": 0.3,
        "media.timeMismatch": 0.5,
        "graph.campaign": 2.0,
        "rating.excessFiveStar": 0.8,
        "rating.chiSeverity": 0.7,
        "rating.bimodality": 0.5,
        "rating.meanShift": 0.5,
        "policy.incentive": 0.8,
    },
    "calibration": {"kind": "identity"},
    "metrics": {"note": 0, "calibrationStatus": 1},
}


def sigmoid(value: float) -> float:
    if value >= 0:
        z = math.exp(-value)
        return 1 / (1 + z)
    z = math.exp(value)
    return z / (1 + z)


def logit(probability: float) -> float:
    clamped = min(1 - 1e-9, max(1e-9, probability))
    return math.log(clamped / (1 - clamped))


def score_linear(features: dict[str, float], model: dict) -> float:
    value = float(model["intercept"])
    for name, weight in model["weights"].items():
        feature = features.get(name)
        if feature is None or not math.isfinite(float(feature)):
            continue
        value += float(weight) * float(feature)
    return sigmoid(value)


def evaluate_tree(tree: list[dict], values: list[float]) -> float:
    if not tree:
        return 0.0
    index = 0
    for _ in range(1024):
        node = tree[index]
        if node["feature"] < 0:
            return float(node["value"])
        index = node["left"] if values[node["feature"]] <= node["threshold"] else node["right"]
        if index < 0 or index >= len(tree):
            return 0.0
    return 0.0


def score_tree_ensemble(features: dict[str, float], ensemble: dict) -> float:
    values = [float(features.get(name, 0.0) or 0.0) for name in ensemble["features"]]
    raw = float(ensemble["init"])
    for tree in ensemble["trees"]:
        raw += float(ensemble["learningRate"]) * evaluate_tree(tree, values)
    return sigmoid(raw)


def score_model(features: dict[str, float], model: dict) -> float:
    kind = model.get("kind", "linear")
    if kind == "tree-ensemble" and model.get("trees"):
        return score_tree_ensemble(features, model["trees"])
    if kind == "max-ensemble" and model.get("trees"):
        return max(score_linear(features, model), score_tree_ensemble(features, model["trees"]))
    if kind == "stack" and model.get("trees") and model.get("stack"):
        stack = model["stack"]
        linear = score_linear(features, model)
        tree = score_tree_ensemble(features, model["trees"])
        stacked = (
            float(stack["intercept"])
            + float(stack["linearWeight"]) * logit(linear)
            + float(stack["treeWeight"]) * logit(tree)
        )
        return sigmoid(stacked)
    return score_linear(features, model)


def feature_contributions(features: dict[str, float], model: dict, limit: int = 8) -> list[dict]:
    stats = model.get("featureStats") or {}
    contributions = []
    for name, weight in model.get("weights", {}).items():
        value = features.get(name)
        if value is None or not math.isfinite(float(value)) or float(weight) == 0:
            continue
        mean = float((stats.get(name) or {}).get("mean", 0.0))
        contribution = float(weight) * (float(value) - mean)
        if not math.isfinite(contribution):
            continue
        contributions.append(
            {
                "feature": name,
                "value": round(float(value), 6),
                "weight": round(float(weight), 6),
                "mean": round(mean, 6),
                "contribution": round(contribution, 6),
                "direction": "risk" if contribution >= 0 else "protective",
            }
        )
    contributions.sort(key=lambda item: abs(item["contribution"]), reverse=True)
    return contributions[:limit]


def calibrate(probability: float, model: dict) -> float:
    calibration = model.get("calibration") or {"kind": "identity"}
    knots = calibration.get("knots") or []
    if calibration.get("kind") == "identity" or not knots:
        return probability
    knots = sorted(knots, key=lambda knot: knot["x"])
    if probability <= knots[0]["x"]:
        return float(knots[0]["y"])
    last = knots[-1]
    if probability >= last["x"]:
        return float(last["y"])
    for index in range(1, len(knots)):
        left = knots[index - 1]
        right = knots[index]
        if probability <= right["x"]:
            span = float(right["x"]) - float(left["x"])
            if span <= 0:
                return float(right["y"])
            t = (probability - float(left["x"])) / span
            return float(left["y"]) + t * (float(right["y"]) - float(left["y"]))
    return probability


@lru_cache(maxsize=1)
def load_model() -> dict:
    if ARTIFACT_PATH.exists():
        return json.loads(ARTIFACT_PATH.read_text(encoding="utf-8"))
    if LEGACY_ARTIFACT_PATH.exists():
        return json.loads(LEGACY_ARTIFACT_PATH.read_text(encoding="utf-8"))
    model = dict(FALLBACK_MODEL)
    if CALIBRATION_PATH.exists():
        calibration = json.loads(CALIBRATION_PATH.read_text(encoding="utf-8"))
        for key in ("evidence", "featureStats", "conformal"):
            if calibration.get(key):
                model[key] = calibration[key]
    return model


def model_info() -> dict:
    model = load_model()
    report = {}
    if TRAINING_REPORT_PATH.exists():
        report = json.loads(TRAINING_REPORT_PATH.read_text(encoding="utf-8"))
    return {
        "version": model.get("version"),
        "featureSpecVersion": model.get("featureSpecVersion"),
        "algorithm": model.get("algorithm", "logistic-regression"),
        "kind": model.get("kind", "linear"),
        "trainedAt": model.get("trainedAt"),
        "intercept": model.get("intercept"),
        "featureCount": len(model.get("weights", {})),
        "calibration": model.get("calibration", {"kind": "identity"}),
        "conformal": {
            key: value
            for key, value in (model.get("conformal") or {}).items()
            if key not in ("cleanScores", "attackScores")
        },
        "evidence": {
            "version": (model.get("evidence") or {}).get("version"),
            "codes": len((model.get("evidence") or {}).get("codes") or {}),
        },
        "ensemble": {
            "trees": len((model.get("trees") or {}).get("trees") or []),
            "stack": model.get("stack"),
        },
        "metrics": model.get("metrics", {}),
        "training": report.get("summary", {}),
        "artifactPath": str(ARTIFACT_PATH),
        "isFallback": not ARTIFACT_PATH.exists() and not LEGACY_ARTIFACT_PATH.exists(),
    }


def reload_model() -> dict:
    load_model.cache_clear()
    return load_model()
