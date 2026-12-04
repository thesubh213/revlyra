"""Evaluate max/logit-average ensembles of the linear and tree base models."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.dataset.generator import generate_corpus  # noqa: E402
from app.engine.features import extract_features  # noqa: E402
from app.engine.model import load_model, score_linear, score_tree_ensemble  # noqa: E402
from app.engine.normalize import normalize_review  # noqa: E402

model = load_model()
HERE = Path(__file__).resolve().parent


def report(name: str, labels: np.ndarray, linear: np.ndarray, trees: np.ndarray) -> None:
    print(f"\n{name}")
    for label, values in (
        ("linear", linear),
        ("trees", trees),
        ("max", np.maximum(linear, trees)),
        ("avg-logit", 1 / (1 + np.exp(-((np.log(linear / (1 - linear)) + np.log(trees / (1 - trees))) / 2)))),
    ):
        recall = float(np.mean(values[labels == 1] >= 0.75))
        fpr = float(np.mean(values[labels == 0] >= 0.75))
        print(f"  {label:10} recall={recall:.4f} fpr={fpr:.4f}")


cases = generate_corpus(4500, seed=2029, split="test")
features = []
labels = []
for case in cases:
    normalized = normalize_review(case["review"]["text"])
    features.append(extract_features(case["review"], normalized, case["analysis"]))
    labels.append(case["label"])
y = np.asarray(labels)
linear = np.asarray([score_linear(row, model) for row in features])
trees = np.asarray([score_tree_ensemble(row, model["trees"]) for row in features])
report("backend", y, linear, trees)

research_cases = json.loads((HERE / "corpus-cases.json").read_text(encoding="utf-8"))
research = json.loads((HERE / "corpus-py.json").read_text(encoding="utf-8"))
ry = np.asarray([1 if case["fake"] else 0 for case in research_cases])
rlinear = np.asarray([score_linear(row["features"], model) for row in research])
rtrees = np.asarray([score_tree_ensemble(row["features"], model["trees"]) for row in research])
report("research", ry, rlinear, rtrees)
