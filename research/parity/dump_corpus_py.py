"""Dump Python-engine features for the full synthetic parity corpus."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.engine.features import extract_features  # noqa: E402
from app.engine.normalize import normalize_review  # noqa: E402
from app.engine.pipeline import analyze_review  # noqa: E402

HERE = Path(__file__).resolve().parent
cases = json.loads((HERE / "corpus-cases.json").read_text(encoding="utf-8"))
out = []
for entry in cases:
    normalized = normalize_review(entry["review"]["text"])
    result = analyze_review(entry["review"], entry["context"])
    out.append(
        {
            "name": entry["name"],
            "features": extract_features(entry["review"], normalized, entry["context"]),
            "modelScore": result["modelScore"],
            "score": result["score"],
            "decision": result["decision"],
        }
    )
(HERE / "corpus-py.json").write_text(
    json.dumps(out, indent=2) + "\n", encoding="utf-8", newline="\n"
)
print(f"wrote {len(out)} Python corpus cases")
