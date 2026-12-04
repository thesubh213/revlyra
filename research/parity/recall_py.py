"""Print per-attack recall for the research corpus using Python runtime scores."""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
cases = json.loads((HERE / "corpus-cases.json").read_text(encoding="utf-8"))
scores = json.loads((HERE / "corpus-py.json").read_text(encoding="utf-8"))
agg: dict[str, list[int]] = {}
tp = 0
fn = 0
for case, row in zip(cases, scores):
    if not case["fake"]:
        continue
    attack = case["attack"] or "none"
    bucket = agg.setdefault(attack, [0, 0])
    bucket[1] += 1
    if row["score"] >= 0.75:
        bucket[0] += 1
        tp += 1
    else:
        fn += 1
print("recall", round(tp / max(1, tp + fn), 4))
for attack, (caught, total) in sorted(agg.items()):
    print(f"{attack:22} {caught}/{total} {caught / total:.3f}")
