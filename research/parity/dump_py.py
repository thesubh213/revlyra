"""Dump Python-engine features for the shared parity cases."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.engine.features import extract_features  # noqa: E402
from app.engine.normalize import normalize_review  # noqa: E402
from app.engine.pipeline import analyze_review  # noqa: E402

CASES = Path(__file__).resolve().parent / "cases.json"
OUT = Path(__file__).resolve().parent / "py.json"

cases = json.loads(CASES.read_text(encoding="utf-8"))
out = []
for entry in cases:
    normalized = normalize_review(entry["review"]["text"])
    features = extract_features(entry["review"], normalized, entry["context"])
    result = analyze_review(entry["review"], entry["context"])
    out.append(
        {
            "name": entry["name"],
            "features": features,
            "modelScore": result["modelScore"],
            "score": result["score"],
        }
    )
OUT.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8", newline="\n")
print(f"wrote {len(out)} Python cases")
