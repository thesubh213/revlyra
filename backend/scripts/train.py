"""Train the Revlyra risk model and export production artifacts.

Pipeline:
  1. generate large labeled corpora (train / validation / held-out test)
  2. extract the same features the runtime uses
  3. select L2 strength + class weighting on validation PR-AUC
  4. fit gradient-boosted trees, a logistic stack for diagnostics, and the
     deployed max-union of both bases
  5. fit isotonic calibration on validation predictions
  6. fit per-code evidence LLRs with Beta shrinkage
  7. fit split-conformal quantiles on validation pipeline scores
  8. tune the decision threshold under a false-positive-rate budget
  9. evaluate once on the untouched test split (model, engine, hard slice,
     conformal coverage) and compare to the hand-tuned fallback
 10. write model, evaluation, calibration and dataset artifacts (v3 + TS
     baseline calibration)

Usage:
    python scripts/train.py
    python scripts/train.py --train-size 40000 --val-size 5000 --test-size 5000
    python scripts/train.py --quick
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import platform
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import sklearn
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    log_loss,
    precision_recall_curve,
    roc_auc_score,
    roc_curve,
)
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.dataset.catalog import ALL_TYPES, TYPE_CATALOG  # noqa: E402
from app.dataset.generator import (  # noqa: E402
    generate_corpus,
    generate_presentation_corpus,
    summarize_types,
)
from app.engine.detectors import run_detectors  # noqa: E402
from app.engine.evidence import fit_evidence_artifact  # noqa: E402
from app.engine.features import extract_features  # noqa: E402
from app.engine.model import FALLBACK_MODEL, calibrate, score_model  # noqa: E402
from app.engine.normalize import normalize_review  # noqa: E402
from app.engine.pipeline import analyze_review, get_policy  # noqa: E402

ARTIFACT_DIR = ROOT / "app" / "model" / "artifacts"
DATASET_DIR = ROOT / "artifacts" / "datasets"
CORE_MODEL_DIR = ROOT.parent / "packages" / "core" / "src" / "model"
MODEL_VERSION = "2026.12.1"
FEATURE_SPEC_VERSION = "1.3.0"
EXCLUDED_FEATURES = {
    # Time-relative to the training clock; drifts by construction.
    "temp.submittedAgeDays",
    # Language detection is a heuristic and differs slightly between the TS and
    # Python normalizers. Its confidence is nearly constant in the corpus, so a
    # learned coefficient becomes huge and makes the shared artifact brittle.
    "meta.languageConfidence",
}


def log(message: str) -> None:
    print(message, flush=True)


def write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n")


def build_matrix(cases: list[dict], feature_names: list[str] | None = None) -> tuple[np.ndarray, np.ndarray, list[str], list[dict]]:
    rows: list[list[float]] = []
    labels: list[int] = []
    raw_features: list[dict] = []
    discovered: set[str] = set()
    for case in cases:
        normalized = normalize_review(case["review"]["text"])
        features = extract_features(case["review"], normalized, case["analysis"])
        raw_features.append(features)
        discovered.update(features)
        labels.append(case["label"])
    names = feature_names or sorted(name for name in discovered if name not in EXCLUDED_FEATURES)
    for features in raw_features:
        rows.append([float(features.get(name, 0.0)) for name in names])
    return np.asarray(rows, dtype=np.float64), np.asarray(labels, dtype=np.int64), names, raw_features


def threshold_stats(y_true: np.ndarray, probabilities: np.ndarray, threshold: float) -> dict:
    predictions = probabilities >= threshold
    tp = int(np.sum(predictions & (y_true == 1)))
    fp = int(np.sum(predictions & (y_true == 0)))
    tn = int(np.sum(~predictions & (y_true == 0)))
    fn = int(np.sum(~predictions & (y_true == 1)))
    precision = tp / max(1, tp + fp)
    recall = tp / max(1, tp + fn)
    f1 = 2 * precision * recall / max(1e-9, precision + recall)
    fpr = fp / max(1, fp + tn)
    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "fpr": fpr,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
    }


def compute_metrics(y_true: np.ndarray, probabilities: np.ndarray, threshold: float) -> dict:
    stats = threshold_stats(y_true, probabilities, threshold)
    tp, fp, tn, fn = stats["tp"], stats["fp"], stats["tn"], stats["fn"]
    precision, recall, f1 = stats["precision"], stats["recall"], stats["f1"]
    fpr, fnr = stats["fpr"], fn / max(1, fn + tp)
    accuracy = (tp + tn) / max(1, len(y_true))

    ece = 0.0
    bin_edges = np.linspace(0.0, 1.0, 11)
    for index in range(10):
        lower, upper = bin_edges[index], bin_edges[index + 1]
        mask = (probabilities >= lower) & (probabilities < upper if index < 9 else probabilities <= upper)
        if not np.any(mask):
            continue
        confidence = float(np.mean(probabilities[mask]))
        frequency = float(np.mean(y_true[mask]))
        ece += (int(np.sum(mask)) / len(y_true)) * abs(confidence - frequency)

    return {
        "threshold": round(float(threshold), 4),
        "accuracy": round(accuracy, 4),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "falsePositiveRate": round(fpr, 4),
        "falseNegativeRate": round(fnr, 4),
        "truePositives": tp,
        "falsePositives": fp,
        "trueNegatives": tn,
        "falseNegatives": fn,
        "rocAuc": round(float(roc_auc_score(y_true, probabilities)), 4),
        "prAuc": round(float(average_precision_score(y_true, probabilities)), 4),
        "brier": round(float(brier_score_loss(y_true, probabilities)), 4),
        "logLoss": round(float(log_loss(y_true, np.clip(probabilities, 1e-9, 1 - 1e-9))), 4),
        "ece": round(float(ece), 4),
    }


def tune_threshold(y_true: np.ndarray, probabilities: np.ndarray, max_fpr: float = 0.02) -> tuple[float, dict]:
    best = {"f1": -1.0, "threshold": 0.5, "precision": 0.0, "recall": 0.0, "fpr": 1.0}
    fallback = None
    for threshold in np.linspace(0.02, 0.98, 193):
        stats = threshold_stats(y_true, probabilities, float(threshold))
        if stats["fpr"] <= max_fpr and stats["f1"] > best["f1"]:
            best = {
                "f1": round(stats["f1"], 4),
                "threshold": float(threshold),
                "precision": round(stats["precision"], 4),
                "recall": round(stats["recall"], 4),
                "fpr": round(stats["fpr"], 4),
            }
        if fallback is None or stats["f1"] > fallback["f1"]:
            fallback = {
                "f1": round(stats["f1"], 4),
                "threshold": float(threshold),
                "precision": round(stats["precision"], 4),
                "recall": round(stats["recall"], 4),
                "fpr": round(stats["fpr"], 4),
            }
    chosen = best if best["f1"] >= 0 else (fallback or {"threshold": 0.5})
    return float(chosen["threshold"]), chosen


def isotonic_knots(probabilities: np.ndarray, y_true: np.ndarray, limit: int = 64) -> list[dict]:
    iso = IsotonicRegression(y_min=0.0005, y_max=0.9995, out_of_bounds="clip")
    iso.fit(probabilities, y_true)
    x_values = np.asarray(getattr(iso, "X_thresholds_", []), dtype=float)
    y_values = np.asarray(getattr(iso, "y_thresholds_", []), dtype=float)
    if len(x_values) == 0:
        grid = np.linspace(0.001, 0.999, limit)
        return [{"x": round(float(value), 6), "y": round(float(iso.predict([value])[0]), 6)} for value in grid]
    if len(x_values) > limit:
        indices = np.linspace(0, len(x_values) - 1, limit).round().astype(int)
        x_values = x_values[indices]
        y_values = y_values[indices]
    knots = [
        {"x": round(float(x), 6), "y": round(float(y), 6)}
        for x, y in zip(x_values, y_values)
    ]
    # Guard against float rounding creating a non-monotonic pair.
    for index in range(1, len(knots)):
        knots[index]["y"] = max(knots[index]["y"], knots[index - 1]["y"])
    return knots


def threshold_sweep(y_true: np.ndarray, probabilities: np.ndarray) -> list[dict]:
    points = []
    for threshold in np.linspace(0.05, 0.95, 19):
        metrics = compute_metrics(y_true, probabilities, float(threshold))
        points.append(
            {
                "threshold": round(float(threshold), 2),
                "precision": metrics["precision"],
                "recall": metrics["recall"],
                "f1": metrics["f1"],
                "fpr": metrics["falsePositiveRate"],
            }
        )
    return points


def curve_points(x_values: np.ndarray, y_values: np.ndarray, limit: int = 80) -> list[list[float]]:
    if len(x_values) > limit:
        indices = np.linspace(0, len(x_values) - 1, limit).round().astype(int)
        x_values = x_values[indices]
        y_values = y_values[indices]
    return [[round(float(x), 4), round(float(y), 4)] for x, y in zip(x_values, y_values)]


def calibration_curve(y_true: np.ndarray, probabilities: np.ndarray) -> list[dict]:
    points = []
    for index in range(10):
        lower, upper = index / 10, (index + 1) / 10
        mask = (probabilities >= lower) & (probabilities < upper if index < 9 else probabilities <= upper)
        if not np.any(mask):
            continue
        points.append(
            {
                "bin": f"{lower:.1f}-{upper:.1f}",
                "count": int(np.sum(mask)),
                "meanPredicted": round(float(np.mean(probabilities[mask])), 4),
                "observed": round(float(np.mean(y_true[mask])), 4),
            }
        )
    return points


def per_type_metrics(cases: list[dict], probabilities: np.ndarray, threshold: float) -> dict:
    groups: dict[str, dict] = {}
    for case, probability in zip(cases, probabilities):
        entry = groups.setdefault(
            case["type"],
            {"support": 0, "flagged": 0, "scores": [], "groundTruth": TYPE_CATALOG[case["type"]]["ground_truth"]},
        )
        entry["support"] += 1
        entry["scores"].append(float(probability))
        if probability >= threshold:
            entry["flagged"] += 1
    result = {}
    for type_id in ALL_TYPES:
        entry = groups.get(type_id)
        if not entry:
            continue
        result[type_id] = {
            "label": TYPE_CATALOG[type_id]["label"],
            "groundTruth": entry["groundTruth"],
            "support": entry["support"],
            "flagged": entry["flagged"],
            "flagRate": round(entry["flagged"] / max(1, entry["support"]), 4),
            "meanScore": round(float(np.mean(entry["scores"])), 4),
            "expectedCodes": TYPE_CATALOG[type_id]["expected_codes"],
        }
    return result


def integrity_check(cases: list[dict], per_type: int = 25) -> dict:
    """Verify every supported type still emits its expected reason codes.

    Runs the full pipeline (normalization + detectors) on a deterministic sample
    from the held-out split. This is about explainability coverage, not score.
    """
    sample: dict[str, list[dict]] = {}
    for case in cases:
        bucket = sample.setdefault(case["type"], [])
        if len(bucket) < per_type:
            bucket.append(case)
    rows = []
    failures = []
    safety = {"total": 0, "routed": 0, "autoRemoved": 0}
    for type_id in ALL_TYPES:
        expected = TYPE_CATALOG[type_id]["expected_codes"]
        bucket = sample.get(type_id, [])
        matched = 0
        code_hits = {code: 0 for code in expected}
        for case in bucket:
            result = analyze_review(case["review"], case["analysis"])
            codes = {signal["code"] for signal in result["signals"]}
            if not expected or any(code in codes for code in expected):
                matched += 1
            else:
                failures.append({"type": type_id, "reason": "no expected code", "reviewId": case["id"]})
            for code in expected:
                if code in codes:
                    code_hits[code] += 1
            if "SAFETY_REVIEW" in codes:
                safety["total"] += 1
                if result.get("safety", {}).get("routed"):
                    safety["routed"] += 1
                if result["decision"] == "remove":
                    safety["autoRemoved"] += 1
        for code, hits in code_hits.items():
            if hits == 0:
                failures.append({"type": type_id, "reason": f"code never emitted: {code}", "reviewId": None})
        if bucket and matched / len(bucket) < 0.9:
            failures.append(
                {
                    "type": type_id,
                    "reason": f"match rate {matched}/{len(bucket)} below 90%",
                    "reviewId": None,
                }
            )
        rows.append(
            {
                "type": type_id,
                "samples": len(bucket),
                "matched": matched,
                "expectedCodes": expected,
                "codeHits": code_hits,
            }
        )
    return {"types": rows, "failures": failures, "safety": safety}


def pipeline_evaluation(cases: list[dict], model: dict, threshold: float = 0.75) -> tuple[dict, dict]:
    """Score the entire engine (detectors + fusion + model) on held-out cases."""
    probabilities = []
    for case in cases:
        result = analyze_review(case["review"], case["analysis"], {"model": model})
        probabilities.append(result["score"])
    values = np.asarray(probabilities)
    labels = np.asarray([case["label"] for case in cases], dtype=np.int64)
    return compute_metrics(labels, values, threshold), per_type_metrics(cases, values, threshold)


def f1_confidence_interval(
    y_true: np.ndarray, probabilities: np.ndarray, threshold: float, iterations: int = 200, seed: int = 7
) -> list[float]:
    rng = np.random.default_rng(seed)
    values = []
    for _ in range(iterations):
        indices = rng.integers(0, len(y_true), len(y_true))
        sample_true = y_true[indices]
        if sample_true.min() == sample_true.max():
            continue
        values.append(threshold_stats(sample_true, probabilities[indices], threshold)["f1"])
    if not values:
        return []
    return [round(float(np.percentile(values, 2.5)), 4), round(float(np.percentile(values, 97.5)), 4)]


def raw_model_from_standardized(model: LogisticRegression, scaler: StandardScaler, names: list[str]) -> tuple[float, dict[str, float]]:
    coefficients = model.coef_[0]
    scale = np.where(scaler.scale_ == 0, 1.0, scaler.scale_)
    raw_weights = coefficients / scale
    raw_intercept = float(model.intercept_[0] - np.sum(coefficients * scaler.mean_ / scale))
    weights = {
        name: round(float(weight), 6)
        for name, weight in zip(names, raw_weights)
        if abs(float(weight)) > 1e-7
    }
    return round(raw_intercept, 6), weights


def _logit(probability: float) -> float:
    clamped = min(1 - 1e-9, max(1e-9, float(probability)))
    return math.log(clamped / (1 - clamped))


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1 / (1 + math.exp(-value))
    z = math.exp(value)
    return z / (1 + z)


def export_tree_ensemble(model: GradientBoostingClassifier, names: list[str]) -> dict:
    """Flatten sklearn regression trees into a portable JSON ensemble."""
    trees: list[list[dict]] = []
    for estimator in model.estimators_[:, 0]:
        tree = estimator.tree_
        nodes: list[dict] = []
        for index in range(tree.node_count):
            left = int(tree.children_left[index])
            right = int(tree.children_right[index])
            if left == -1:
                nodes.append(
                    {
                        "feature": -1,
                        "threshold": 0.0,
                        "left": -1,
                        "right": -1,
                        "value": round(float(tree.value[index][0][0]), 8),
                    }
                )
            else:
                nodes.append(
                    {
                        "feature": int(tree.feature[index]),
                        "threshold": round(float(tree.threshold[index]), 8),
                        "left": left,
                        "right": right,
                        "value": 0.0,
                    }
                )
        trees.append(nodes)
    return {
        "learningRate": float(model.learning_rate),
        "init": 0.0,
        "features": list(names),
        "trees": trees,
    }


def score_exported_tree_ensemble(features: list[float], ensemble: dict) -> float:
    raw = float(ensemble["init"])
    for tree in ensemble["trees"]:
        index = 0
        for _ in range(1024):
            node = tree[index]
            if node["feature"] < 0:
                raw += float(ensemble["learningRate"]) * float(node["value"])
                break
            index = (
                node["left"]
                if features[node["feature"]] <= node["threshold"]
                else node["right"]
            )
    return _sigmoid(raw)


def verify_tree_export(
    model: GradientBoostingClassifier, ensemble: dict, X: np.ndarray, sample: int = 200
) -> float:
    expected = model.predict_proba(X[:sample])[:, 1]
    actual = np.asarray([score_exported_tree_ensemble(list(row), ensemble) for row in X[:sample]])
    return float(np.max(np.abs(expected - actual)))


def fit_stack(
    linear: LogisticRegression,
    trees: GradientBoostingClassifier,
    scaler: StandardScaler,
    X_val_scaled: np.ndarray,
    X_val_raw: np.ndarray,
    y_val: np.ndarray,
    X_test_scaled: np.ndarray,
    X_test_raw: np.ndarray,
) -> tuple[dict, np.ndarray, np.ndarray, dict]:
    """Fit a logistic meta-learner over the two base-model logits."""
    linear_val = linear.predict_proba(X_val_scaled)[:, 1]
    tree_val = trees.predict_proba(X_val_raw)[:, 1]
    meta = LogisticRegression(C=1.0, max_iter=2000, solver="lbfgs")
    meta_features = np.column_stack(
        [
            np.log(np.clip(linear_val, 1e-9, 1 - 1e-9) / (1 - np.clip(linear_val, 1e-9, 1 - 1e-9))),
            np.log(np.clip(tree_val, 1e-9, 1 - 1e-9) / (1 - np.clip(tree_val, 1e-9, 1 - 1e-9))),
        ]
    )
    meta.fit(meta_features, y_val)
    stack = {
        "intercept": round(float(meta.intercept_[0]), 6),
        "linearWeight": round(float(meta.coef_[0][0]), 6),
        "treeWeight": round(float(meta.coef_[0][1]), 6),
    }

    linear_test = linear.predict_proba(X_test_scaled)[:, 1]
    tree_test = trees.predict_proba(X_test_raw)[:, 1]
    stacked_val = np.asarray(
        [
            _sigmoid(
                stack["intercept"]
                + stack["linearWeight"] * _logit(p_linear)
                + stack["treeWeight"] * _logit(p_tree)
            )
            for p_linear, p_tree in zip(linear_val, tree_val)
        ]
    )
    stacked_test = np.asarray(
        [
            _sigmoid(
                stack["intercept"]
                + stack["linearWeight"] * _logit(p_linear)
                + stack["treeWeight"] * _logit(p_tree)
            )
            for p_linear, p_tree in zip(linear_test, tree_test)
        ]
    )
    diagnostics = {
        "stack": stack,
        "linearValPrAuc": round(float(average_precision_score(y_val, linear_val)), 4),
        "treeValPrAuc": round(float(average_precision_score(y_val, tree_val)), 4),
        "stackValPrAuc": round(float(average_precision_score(y_val, stacked_val)), 4),
    }
    return stack, stacked_val, stacked_test, diagnostics


def feature_statistics(X: np.ndarray, names: list[str]) -> dict:
    levels = np.linspace(0, 100, 11)
    quantiles = np.percentile(X, levels, axis=0)
    stats = {}
    for column, name in enumerate(names):
        scale = float(np.std(X[:, column]))
        stats[name] = {
            "mean": round(float(np.mean(X[:, column])), 6),
            "scale": round(scale if scale > 0 else 1.0, 6),
            "quantiles": [round(float(value), 6) for value in quantiles[:, column]],
        }
    return stats


def make_conformal_artifact(
    scores: np.ndarray,
    labels: np.ndarray,
    *,
    alpha: float = 0.05,
    version: str,
) -> dict:
    clean = np.sort(scores[labels == 0])
    attacks = np.sort(scores[labels == 1])
    if len(clean) == 0 or len(attacks) == 0:
        raise ValueError("conformal calibration needs both classes")

    def down(sample: np.ndarray, limit: int = 1001) -> list[float]:
        if len(sample) <= limit:
            return [round(float(value), 6) for value in sample]
        indices = np.linspace(0, len(sample) - 1, limit).round().astype(int)
        return [round(float(value), 6) for value in sample[indices]]

    clean_index = min(len(clean) - 1, int(math.ceil((len(clean) + 1) * (1 - alpha))) - 1)
    attack_index = min(len(attacks) - 1, max(0, int(math.ceil((len(attacks) + 1) * alpha)) - 1))
    return {
        "version": version,
        "alpha": alpha,
        "targetFpr": alpha,
        "calibrationSize": int(len(scores)),
        "cleanQuantile": round(float(clean[clean_index]), 6),
        "attackQuantile": round(float(attacks[attack_index]), 6),
        "cleanScores": down(clean),
        "attackScores": down(attacks),
    }


def conformal_diagnostics(
    scores: np.ndarray, labels: np.ndarray, artifact: dict, names: list[str]
) -> dict:
    clean = np.sort(scores[labels == 0])
    attacks = np.sort(scores[labels == 1])
    alpha = float(artifact["alpha"])
    p_clean = (1 + (len(clean) - np.searchsorted(clean, scores, side="left"))) / (len(clean) + 1)
    p_manip = (1 + np.searchsorted(attacks, scores, side="right")) / (len(attacks) + 1)
    abstain = (p_clean > alpha) & (p_manip > alpha)
    result = {
        "alpha": alpha,
        "cleanQuantile": artifact["cleanQuantile"],
        "attackQuantile": artifact["attackQuantile"],
        "falsePositiveRate": round(float(np.mean(clean >= artifact["cleanQuantile"])), 4),
        "recall": round(float(np.mean(attacks >= artifact["cleanQuantile"])), 4),
        "abstainRate": round(float(np.mean(abstain)), 4),
        "abstainRateClean": round(float(np.mean(abstain[labels == 0])), 4),
        "abstainRateAttack": round(float(np.mean(abstain[labels == 1])), 4),
    }
    for index, name in enumerate(names):
        mask = labels == index
        if np.any(mask):
            result[f"abstainRate_{name}"] = round(float(np.mean(abstain[mask])), 4)
    return result


def hard_slice_metrics(cases: list[dict], scores: np.ndarray, threshold: float) -> dict:
    hard = np.asarray([bool(case.get("hard")) for case in cases])
    labels = np.asarray([case["label"] for case in cases], dtype=np.int64)
    clean = labels == 0
    hard_attacks = hard & (labels == 1)
    result = {
        "hardCases": int(np.sum(hard_attacks)),
        "hardAttackRecall": round(float(np.mean(scores[hard_attacks] >= threshold)), 4)
        if np.any(hard_attacks)
        else None,
        "cleanFalsePositiveRate": round(float(np.mean(scores[clean] >= threshold)), 4),
        "hardAttackMeanScore": round(float(np.mean(scores[hard_attacks])), 4)
        if np.any(hard_attacks)
        else None,
    }
    per_type = {}
    for type_id in ALL_TYPES:
        mask = np.asarray([case["type"] == type_id for case in cases])
        if np.any(mask):
            per_type[type_id] = round(float(np.mean(scores[mask] >= threshold)), 4)
    result["perTypeRecall"] = per_type
    return result


def collect_evidence_observations(cases: list[dict], limit: int = 6000) -> list[dict]:
    policy = get_policy("balanced")
    step = max(1, len(cases) // limit)
    observations = []
    for case in cases[::step]:
        normalized = normalize_review(case["review"]["text"])
        features = extract_features(case["review"], normalized, case["analysis"])
        signals = run_detectors(
            {
                "review": case["review"],
                "analysis": case["analysis"],
                "features": features,
                "normalized": normalized,
                "policy": policy,
            }
        )
        observations.append({"codes": [signal["code"] for signal in signals], "label": case["label"]})
    return observations


def pipeline_scores(cases: list[dict], model: dict) -> np.ndarray:
    return np.asarray(
        [analyze_review(case["review"], case["analysis"], {"model": model})["score"] for case in cases]
    )



def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--train-size", type=int, default=32000)
    parser.add_argument("--val-size", type=int, default=4500)
    parser.add_argument("--test-size", type=int, default=4500)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--max-fpr", type=float, default=0.02)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    if args.quick:
        args.train_size, args.val_size, args.test_size = 5000, 900, 900

    started = time.time()
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    DATASET_DIR.mkdir(parents=True, exist_ok=True)

    log("Generating corpora...")
    train_cases = generate_corpus(args.train_size, seed=args.seed + 1, split="train")
    val_cases = generate_corpus(args.val_size, seed=args.seed + 2, split="validation")
    test_cases = generate_corpus(args.test_size, seed=args.seed + 3, split="test")
    for name, cases in (("train", train_cases), ("validation", val_cases), ("test", test_cases)):
        positives = sum(case["label"] for case in cases)
        log(f"  {name:10} {len(cases):>6} cases, {positives / max(1, len(cases)):.1%} attacks")

    log("Extracting features...")
    X_train, y_train, feature_names, _ = build_matrix(train_cases)
    X_val, y_val, _, val_features = build_matrix(val_cases, feature_names)
    X_test, y_test, _, test_features = build_matrix(test_cases, feature_names)
    log(f"  {len(feature_names)} features, train matrix {X_train.shape}")

    scaler = StandardScaler()
    X_train_scaled = scaler.fit_transform(X_train)
    X_val_scaled = scaler.transform(X_val)
    X_test_scaled = scaler.transform(X_test)

    log("Selecting regularization and class weighting...")
    candidates = []
    for class_weight in (None, "balanced"):
        for c_value in (0.03, 0.1, 0.3, 1.0, 3.0):
            model = LogisticRegression(
                C=c_value,
                class_weight=class_weight,
                max_iter=3000,
                solver="lbfgs",
                random_state=args.seed % 2**32,
            )
            model.fit(X_train_scaled, y_train)
            probabilities = model.predict_proba(X_val_scaled)[:, 1]
            pr_auc = float(average_precision_score(y_val, probabilities))
            roc_auc = float(roc_auc_score(y_val, probabilities))
            threshold, tuning = tune_threshold(y_val, probabilities, args.max_fpr)
            candidates.append(
                {
                    "C": c_value,
                    "classWeight": class_weight or "none",
                    "prAuc": round(pr_auc, 4),
                    "rocAuc": round(roc_auc, 4),
                    "bestF1": tuning["f1"],
                    "threshold": round(threshold, 4),
                    "fpr": tuning["fpr"],
                    "_model": model,
                    "_threshold": threshold,
                }
            )
            log(
                f"  C={c_value:<4} weights={str(class_weight):8} "
                f"val PR-AUC={pr_auc:.4f} ROC-AUC={roc_auc:.4f} F1={tuning['f1']:.4f} FPR={tuning['fpr']:.4f}"
            )

    best = max(candidates, key=lambda item: (item["prAuc"], item["rocAuc"], item["bestF1"]))
    log(f"Selected C={best['C']} classWeight={best['classWeight']} (val PR-AUC {best['prAuc']})")

    model: LogisticRegression = best["_model"]
    linear_val_raw = model.predict_proba(X_val_scaled)[:, 1]
    linear_test_raw = model.predict_proba(X_test_scaled)[:, 1]

    log("Training gradient-boosted trees...")
    trees_model = GradientBoostingClassifier(
        n_estimators=150,
        max_depth=3,
        learning_rate=0.06,
        subsample=0.9,
        min_samples_leaf=20,
        init="zero",
        random_state=args.seed % 2**32,
    )
    trees_model.fit(X_train, y_train)
    tree_val_raw = trees_model.predict_proba(X_val)[:, 1]
    tree_test_raw = trees_model.predict_proba(X_test)[:, 1]
    log(
        f"  tree val PR-AUC={average_precision_score(y_val, tree_val_raw):.4f} "
        f"(linear {average_precision_score(y_val, linear_val_raw):.4f})"
    )
    tree_ensemble = export_tree_ensemble(trees_model, feature_names)
    parity = verify_tree_export(trees_model, tree_ensemble, X_val, sample=300)
    log(f"  exported {len(tree_ensemble['trees'])} trees, max parity error {parity:.2e}")
    if parity > 1e-5:
        raise SystemExit("tree export parity check failed")

    log("Fitting stack diagnostics and max-union...")
    stack, stacked_val_raw, stacked_test_raw, stack_diagnostics = fit_stack(
        model, trees_model, scaler, X_val_scaled, X_val, y_val, X_test_scaled, X_test
    )
    log(
        f"  stack weights linear={stack['linearWeight']} tree={stack['treeWeight']} "
        f"val PR-AUC={stack_diagnostics['stackValPrAuc']}"
    )

    max_val_raw = np.maximum(linear_val_raw, tree_val_raw)
    max_test_raw = np.maximum(linear_test_raw, tree_test_raw)
    stack_diagnostics["maxValPrAuc"] = round(float(average_precision_score(y_val, max_val_raw)), 4)
    log(
        f"  max-union val PR-AUC={stack_diagnostics['maxValPrAuc']} "
        f"(stack {stack_diagnostics['stackValPrAuc']}, linear {stack_diagnostics['linearValPrAuc']}, "
        f"trees {stack_diagnostics['treeValPrAuc']})"
    )

    # Union ensemble: either base may miss a pattern the other catches (the
    # linear model is stronger on some context combinations, the trees on
    # others). Taking the maximum is a conservative fusion; isotonic
    # calibration and the threshold budget restore probability semantics.
    final_val_raw = max_val_raw
    final_test_raw = max_test_raw
    model_kind = "max-ensemble"
    log(f"  selected base: {model_kind}")

    log("Fitting isotonic calibration on validation predictions...")
    knots = isotonic_knots(final_val_raw, y_val)
    calibration_model = {"calibration": {"kind": "isotonic", "knots": knots}}
    val_calibrated = np.asarray([calibrate(float(value), calibration_model) for value in final_val_raw])
    test_calibrated = np.asarray([calibrate(float(value), calibration_model) for value in final_test_raw])

    threshold, tuning = tune_threshold(y_val, val_calibrated, args.max_fpr)
    log(f"Calibrated threshold {threshold:.3f} (val F1 {tuning['f1']}, FPR {tuning['fpr']})")

    test_metrics = compute_metrics(y_test, test_calibrated, threshold)
    log(
        f"Held-out test: F1={test_metrics['f1']} recall={test_metrics['recall']} "
        f"precision={test_metrics['precision']} FPR={test_metrics['falsePositiveRate']} "
        f"ROC-AUC={test_metrics['rocAuc']} PR-AUC={test_metrics['prAuc']}"
    )

    log("Evaluating the hand-tuned fallback artifact on the same test split...")
    baseline_test_raw = np.asarray([score_model(features, FALLBACK_MODEL) for features in test_features])
    baseline_val_raw = np.asarray([score_model(features, FALLBACK_MODEL) for features in val_features])
    baseline_threshold, baseline_tuning = tune_threshold(y_val, baseline_val_raw, args.max_fpr)
    baseline_metrics = compute_metrics(y_test, baseline_test_raw, baseline_threshold)
    log(
        f"  fallback: F1={baseline_metrics['f1']} recall={baseline_metrics['recall']} "
        f"precision={baseline_metrics['precision']} FPR={baseline_metrics['falsePositiveRate']} "
        f"ROC-AUC={baseline_metrics['rocAuc']} PR-AUC={baseline_metrics['prAuc']}"
    )

    log("Running reason-code integrity checks...")
    integrity = integrity_check(test_cases)
    log(f"  integrity failures: {len(integrity['failures'])}")

    raw_intercept, raw_weights = raw_model_from_standardized(model, scaler, feature_names)
    feature_importance = sorted(
        (
            {
                "name": name,
                "weight": raw_weights.get(name, 0.0),
                "standardizedWeight": round(float(coefficient), 4),
                "family": name.split(".", 1)[0],
                "direction": "risk" if coefficient > 0 else "protective",
            }
            for name, coefficient in zip(feature_names, model.coef_[0])
        ),
        key=lambda item: abs(item["standardizedWeight"]),
        reverse=True,
    )

    log("Fitting learned evidence weights...")
    evidence = fit_evidence_artifact(
        collect_evidence_observations(train_cases),
        version="evidence-2026.12",
        min_support=30,
    )
    log(f"  {len(evidence['codes'])} reason codes with support >= 30")
    feature_stats = feature_statistics(X_train, feature_names)

    confusion = {
        "truePositives": test_metrics["truePositives"],
        "falsePositives": test_metrics["falsePositives"],
        "trueNegatives": test_metrics["trueNegatives"],
        "falseNegatives": test_metrics["falseNegatives"],
    }
    fpr_curve, tpr_curve, _ = roc_curve(y_test, test_calibrated)
    precision_curve, recall_curve, _ = precision_recall_curve(y_test, test_calibrated)

    artifact = {
        "version": MODEL_VERSION,
        "featureSpecVersion": FEATURE_SPEC_VERSION,
        "kind": model_kind,
        "algorithm": "max-union-logistic-gradient-boosting",
        "trainedAt": datetime.now(timezone.utc).isoformat(),
        "intercept": raw_intercept,
        "weights": raw_weights,
        "trees": tree_ensemble,
        "stack": stack,
        "calibration": {"kind": "isotonic", "knots": knots},
        "featureStats": feature_stats,
        "evidence": evidence,
        "metrics": {
            **{key: value for key, value in test_metrics.items() if key not in ("threshold",)},
            "calibrationStatus": round(1 - float(test_metrics["ece"]), 4),
            "threshold": round(threshold, 4),
            "trainSize": len(train_cases),
            "validationSize": len(val_cases),
            "testSize": len(test_cases),
        },
        "featureImportance": feature_importance,
        "training": {
            "seed": args.seed,
            "selectedC": best["C"],
            "classWeight": best["classWeight"],
            "maxFpr": args.max_fpr,
            "features": len(feature_names),
            "treeEstimators": len(tree_ensemble["trees"]),
            "stack": stack,
            "treeExportParity": parity,
        },
    }

    log("Calibrating split conformal risk control on validation predictions...")
    trained_val_scores = pipeline_scores(val_cases, artifact)
    artifact["conformal"] = make_conformal_artifact(
        trained_val_scores,
        y_val,
        alpha=0.05,
        version="conformal-2026.12",
    )
    baseline_model = {
        **FALLBACK_MODEL,
        "evidence": evidence,
        "featureStats": feature_stats,
    }
    baseline_val_scores = pipeline_scores(val_cases, baseline_model)
    baseline_conformal = make_conformal_artifact(
        baseline_val_scores,
        y_val,
        alpha=0.05,
        version="conformal-2026.12-baseline",
    )
    log(
        f"  trained cleanQuantile={artifact['conformal']['cleanQuantile']:.3f} "
        f"baseline cleanQuantile={baseline_conformal['cleanQuantile']:.3f}"
    )

    dataset_summary = {
        "train": len(train_cases),
        "validation": len(val_cases),
        "test": len(test_cases),
        "attackRate": {
            "train": round(sum(case["label"] for case in train_cases) / len(train_cases), 4),
            "validation": round(sum(case["label"] for case in val_cases) / len(val_cases), 4),
            "test": round(sum(case["label"] for case in test_cases) / len(test_cases), 4),
        },
        "types": {name: len([case for case in train_cases if case["type"] == name]) for name in ALL_TYPES},
        "testTypes": summarize_types(test_cases),
    }

    log("Evaluating the full engine (detectors + fusion) on the held-out split...")
    pipeline_trained, pipeline_per_type = pipeline_evaluation(test_cases, artifact)
    pipeline_fallback, _ = pipeline_evaluation(test_cases, baseline_model)
    log(
        f"  pipeline: F1={pipeline_trained['f1']} recall={pipeline_trained['recall']} "
        f"precision={pipeline_trained['precision']} FPR={pipeline_trained['falsePositiveRate']} "
        f"(fallback F1={pipeline_fallback['f1']})"
    )

    trained_test_scores = pipeline_scores(test_cases, artifact)
    fallback_test_scores = pipeline_scores(test_cases, baseline_model)
    hard_trained = hard_slice_metrics(test_cases, trained_test_scores, 0.75)
    hard_fallback = hard_slice_metrics(test_cases, fallback_test_scores, 0.75)
    conformal_test = conformal_diagnostics(
        trained_test_scores, y_test, artifact["conformal"], ["clean", "manipulation"]
    )
    log(
        f"  conformal: FPR {conformal_test['falsePositiveRate']:.2%}, "
        f"recall {conformal_test['recall']:.2%}, abstain {conformal_test['abstainRate']:.2%}; "
        f"hard-attack recall {hard_trained['hardAttackRecall']}"
    )

    improvement = {
        "f1": round(test_metrics["f1"] - baseline_metrics["f1"], 4),
        "recall": round(test_metrics["recall"] - baseline_metrics["recall"], 4),
        "precision": round(test_metrics["precision"] - baseline_metrics["precision"], 4),
        "falsePositiveRate": round(test_metrics["falsePositiveRate"] - baseline_metrics["falsePositiveRate"], 4),
        "rocAuc": round(test_metrics["rocAuc"] - baseline_metrics["rocAuc"], 4),
        "prAuc": round(test_metrics["prAuc"] - baseline_metrics["prAuc"], 4),
    }

    per_type = per_type_metrics(test_cases, test_calibrated, threshold)
    sweep = threshold_sweep(y_test, test_calibrated)
    calibration_points = calibration_curve(y_test, test_calibrated)

    evaluation = {
        "modelVersion": MODEL_VERSION,
        "featureSpecVersion": FEATURE_SPEC_VERSION,
        "generatedAt": artifact["trainedAt"],
        "algorithm": artifact["algorithm"],
        "threshold": round(threshold, 4),
        "test": test_metrics,
        "validation": compute_metrics(y_val, val_calibrated, threshold),
        "baseline": {
            "modelVersion": FALLBACK_MODEL["version"],
            "threshold": round(baseline_threshold, 4),
            "metrics": baseline_metrics,
        },
        "improvement": improvement,
        "ensemble": stack_diagnostics,
        "hardSlice": {
            "threshold": 0.75,
            "trained": hard_trained,
            "fallback": hard_fallback,
        },
        "conformal": conformal_test,
        "evidence": {
            "version": evidence["version"],
            "codes": len(evidence["codes"]),
            "topCodes": [
                {"code": code, **stat}
                for code, stat in sorted(
                    evidence["codes"].items(), key=lambda item: abs(item[1]["llr"]), reverse=True
                )[:10]
            ],
        },
        "pipeline": {
            "threshold": 0.75,
            "trained": pipeline_trained,
            "fallback": pipeline_fallback,
            "improvement": {
                "f1": round(pipeline_trained["f1"] - pipeline_fallback["f1"], 4),
                "recall": round(pipeline_trained["recall"] - pipeline_fallback["recall"], 4),
                "precision": round(pipeline_trained["precision"] - pipeline_fallback["precision"], 4),
                "falsePositiveRate": round(
                    pipeline_trained["falsePositiveRate"] - pipeline_fallback["falsePositiveRate"], 4
                ),
                "rocAuc": round(pipeline_trained["rocAuc"] - pipeline_fallback["rocAuc"], 4),
                "prAuc": round(pipeline_trained["prAuc"] - pipeline_fallback["prAuc"], 4),
            },
            "perType": pipeline_per_type,
        },
        "perType": per_type,
        "confusion": confusion,
        "rocCurve": curve_points(fpr_curve, tpr_curve),
        "prCurve": curve_points(recall_curve, precision_curve),
        "calibrationCurve": calibration_points,
        "thresholdSweep": sweep,
        "f1ConfidenceInterval95": f1_confidence_interval(y_test, test_calibrated, threshold),
        "dataset": dataset_summary,
        "integrity": integrity,
        "selection": {
            "candidates": [
                {key: value for key, value in candidate.items() if not key.startswith("_")}
                for candidate in candidates
            ],
            "selected": {"C": best["C"], "classWeight": best["classWeight"]},
            "validationTuning": tuning,
        },
        "environment": {
            "python": platform.python_version(),
            "sklearn": sklearn.__version__,
            "numpy": np.__version__,
            "generatedInSeconds": round(time.time() - started, 1),
        },
    }

    report = {
        "summary": {
            "modelVersion": MODEL_VERSION,
            "featureSpecVersion": FEATURE_SPEC_VERSION,
            "trainedAt": artifact["trainedAt"],
            "algorithm": artifact["algorithm"],
            "modelKind": model_kind,
            "features": len(feature_names),
            "trainSize": len(train_cases),
            "validationSize": len(val_cases),
            "testSize": len(test_cases),
            "selectedC": best["C"],
            "classWeight": best["classWeight"],
            "threshold": round(threshold, 4),
            "testF1": test_metrics["f1"],
            "testRecall": test_metrics["recall"],
            "testPrecision": test_metrics["precision"],
            "testFpr": test_metrics["falsePositiveRate"],
            "testRocAuc": test_metrics["rocAuc"],
            "testPrAuc": test_metrics["prAuc"],
            "baselineF1": baseline_metrics["f1"],
            "baselineFpr": baseline_metrics["falsePositiveRate"],
            "pipelineF1": pipeline_trained["f1"],
            "pipelineRecall": pipeline_trained["recall"],
            "pipelinePrecision": pipeline_trained["precision"],
            "pipelineFpr": pipeline_trained["falsePositiveRate"],
            "pipelineBaselineF1": pipeline_fallback["f1"],
            "pipelineBaselineRecall": pipeline_fallback["recall"],
            "pipelineBaselineFpr": pipeline_fallback["falsePositiveRate"],
            "hardAttackRecall": hard_trained["hardAttackRecall"],
            "conformalFpr": conformal_test["falsePositiveRate"],
            "conformalRecall": conformal_test["recall"],
            "conformalAbstainRate": conformal_test["abstainRate"],
            "integrityFailures": len(integrity["failures"]),
            "coverageTypes": len([row for row in integrity["types"] if row["samples"] > 0]),
            "generatedInSeconds": round(time.time() - started, 1),
        },
        "evaluation": evaluation,
        "featureImportance": feature_importance,
        "featureNames": feature_names,
    }

    log("Writing artifacts...")
    calibration_payload = {
        "generatedAt": artifact["trainedAt"],
        "modelVersion": MODEL_VERSION,
        "featureSpecVersion": FEATURE_SPEC_VERSION,
        "evidence": evidence,
        "featureStats": feature_stats,
        "conformal": baseline_conformal,
    }
    write_json(ARTIFACT_DIR / "revlyra-risk-v3.json", artifact)
    write_json(ARTIFACT_DIR / "revlyra-risk-v3.training.json", report)
    write_json(ARTIFACT_DIR / "revlyra-risk-v3.evaluation.json", evaluation)
    write_json(ARTIFACT_DIR / "revlyra-calibration.json", calibration_payload)
    CORE_MODEL_DIR.mkdir(parents=True, exist_ok=True)
    write_json(CORE_MODEL_DIR / "trained.json", artifact)
    write_json(CORE_MODEL_DIR / "calibration.json", calibration_payload)

    presentation = generate_presentation_corpus(seed=args.seed + 4)
    write_json(DATASET_DIR / "presentation.json", presentation)
    with gzip.open(DATASET_DIR / "test.json.gz", "wt", encoding="utf-8") as handle:
        json.dump(test_cases, handle)
    manifest = {
        "generatedAt": artifact["trainedAt"],
        "seeds": {
            "train": args.seed + 1,
            "validation": args.seed + 2,
            "test": args.seed + 3,
            "presentation": args.seed + 4,
        },
        "sizes": {
            "train": len(train_cases),
            "validation": len(val_cases),
            "test": len(test_cases),
            "presentation": len(presentation),
        },
        "presentationTypes": summarize_types(presentation),
        "presentationAttackRate": round(
            sum(case["label"] for case in presentation) / max(1, len(presentation)), 4
        ),
    }
    write_json(DATASET_DIR / "manifest.json", manifest)

    log("")
    log("=" * 72)
    log(f"Model {MODEL_VERSION} trained in {time.time() - started:.1f}s")
    log(f"  features            {len(feature_names)}")
    log(f"  train/val/test      {len(train_cases)}/{len(val_cases)}/{len(test_cases)}")
    log(f"  threshold           {threshold:.3f} (FPR budget {args.max_fpr:.0%})")
    log(
        f"  test F1 / recall    {test_metrics['f1']:.4f} / {test_metrics['recall']:.4f} "
        f"(fallback {baseline_metrics['f1']:.4f} / {baseline_metrics['recall']:.4f})"
    )
    log(f"  test ROC-AUC        {test_metrics['rocAuc']:.4f} (fallback {baseline_metrics['rocAuc']:.4f})")
    log(f"  test FPR            {test_metrics['falsePositiveRate']:.4f} (fallback {baseline_metrics['falsePositiveRate']:.4f})")
    log(
        f"  pipeline F1         {pipeline_trained['f1']:.4f} (fallback {pipeline_fallback['f1']:.4f}), "
        f"recall {pipeline_trained['recall']:.4f}, FPR {pipeline_trained['falsePositiveRate']:.4f}"
    )
    log(f"  artifacts           {ARTIFACT_DIR}")
    log("=" * 72)
    return 0 if not integrity["failures"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
