"""Grid-search a blend between the trained stack and the hand-tuned model."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.dataset.generator import generate_corpus  # noqa: E402
from app.engine.features import extract_features  # noqa: E402
from app.engine.model import FALLBACK_MODEL, load_model, score_model  # noqa: E402
from app.engine.normalize import normalize_review  # noqa: E402

model = load_model()
HERE = Path(__file__).resolve().parent


def sigmoid(value: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-value))


def logit(values: np.ndarray) -> np.ndarray:
    clipped = np.clip(values, 1e-9, 1 - 1e-9)
    return np.log(clipped / (1 - clipped))


def evaluate(name: str, labels: np.ndarray, p_stack: np.ndarray, p_hand: np.ndarray) -> None:
    print(f"\n{name}: attacks={int(labels.sum())} clean={int((1 - labels).sum())}")
    for weight in (0.0, 0.25, 0.5, 0.75, 1.0):
        blended = sigmoid(weight * logit(p_stack) + (1 - weight) * logit(p_hand))
        recall = float(np.mean(blended[labels == 1] >= 0.75))
        fpr = float(np.mean(blended[labels == 0] >= 0.75))
        print(f"  w_stack={weight:.2f} recall={recall:.4f} fpr={fpr:.4f}")
    best = np.maximum(p_stack, p_hand)
    print(
        f"  max         recall={float(np.mean(best[labels == 1] >= 0.75)):.4f} "
        f"fpr={float(np.mean(best[labels == 0] >= 0.75)):.4f}"
    )


# Backend held-out-style test corpus
cases = generate_corpus(4500, seed=2029, split="test")
features = []
labels = []
for case in cases:
    normalized = normalize_review(case["review"]["text"])
    features.append(extract_features(case["review"], normalized, case["analysis"]))
    labels.append(case["label"])
y = np.asarray(labels)
p_stack = np.asarray([score_model(row, model) for row in features])
p_hand = np.asarray([score_model(row, FALLBACK_MODEL) for row in features])
evaluate("backend test", y, p_stack, p_hand)

# Research corpus
research_cases = json.loads((HERE / "corpus-cases.json").read_text(encoding="utf-8"))
research = json.loads((HERE / "corpus-py.json").read_text(encoding="utf-8"))
ry = np.asarray([1 if case["fake"] else 0 for case in research_cases])
rp_stack = np.asarray([row["score"] for row in research])
rp_hand = np.asarray([score_model(row["features"], FALLBACK_MODEL) for row in research])
evaluate("research corpus", ry, rp_stack, rp_hand)
