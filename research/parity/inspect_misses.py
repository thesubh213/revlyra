"""Inspect research-corpus misses for the trained and hand-tuned models."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.engine.model import FALLBACK_MODEL, score_model  # noqa: E402
from app.engine.pipeline import analyze_review  # noqa: E402

HERE = Path(__file__).resolve().parent
cases = json.loads((HERE / "corpus-cases.json").read_text(encoding="utf-8"))
for case in cases:
    if not case["fake"]:
        continue
    result = analyze_review(case["review"], case["context"])
    if result["score"] >= 0.5:
        continue
    hand = score_model(result["features"], FALLBACK_MODEL)
    codes = [s["code"] for s in result["signals"]]
    print(
        f"{case['attack']:22} score={result['score']:.4f} model={result['modelScore']:.4f} "
        f"hand={hand:.4f} codes={codes}"
    )
