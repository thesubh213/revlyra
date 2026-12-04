"""Compare the stack, its linear base, tree base, and hand model on both corpora."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.dataset.generator import generate_corpus  # noqa: E402
from app.engine.features import extract_features  # noqa: E402
from app.engine.model import (  # noqa: E402
    FALLBACK_MODEL,
    load_model,
    score_linear,
    score_model,
    score_tree_ensemble,
)
from app.engine.normalize import normalize_review  # noqa: E402

model = load_model()
HERE = Path(__file__).resolve().parent


def metrics(labels: np.ndarray, scores: np.ndarray) -> str:
    recall = float(np.mean(scores[labels == 1] >= 0.75))
    fpr = float(np.mean(scores[labels == 0] >= 0.75))
    return f"recall={recall:.4f} fpr={fpr:.4f}"


cases = generate_corpus(4500, seed=2029, split="test")
features = []
labels = []
for case in cases:
    normalized = normalize_review(case["review"]["text"])
    features.append(extract_features(case["review"], normalized, case["analysis"]))
    labels.append(case["label"])
y = np.asarray(labels)
print("backend")
for name, fn in (
    ("stack", lambda f: score_model(f, model)),
    ("linear", lambda f: score_linear(f, model)),
    ("trees", lambda f: score_tree_ensemble(f, model["trees"])),
    ("hand", lambda f: score_linear(f, FALLBACK_MODEL)),
):
    print(f"  {name:8} {metrics(y, np.asarray([fn(f) for f in features]))}")

research_cases = json.loads((HERE / "corpus-cases.json").read_text(encoding="utf-8"))
research = json.loads((HERE / "corpus-py.json").read_text(encoding="utf-8"))
ry = np.asarray([1 if case["fake"] else 0 for case in research_cases])
rfeatures = [row["features"] for row in research]
print("research")
for name, fn in (
    ("stack", lambda f: score_model(f, model)),
    ("linear", lambda f: score_linear(f, model)),
    ("trees", lambda f: score_tree_ensemble(f, model["trees"])),
    ("hand", lambda f: score_linear(f, FALLBACK_MODEL)),
):
    print(f"  {name:8} {metrics(ry, np.asarray([fn(f) for f in rfeatures]))}")
