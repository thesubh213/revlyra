"""Inspect generated fixtures against the detector suite.

Usage:
    python scripts/inspect_types.py [--per-type 3]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.dataset.catalog import ALL_TYPES, TYPE_CATALOG  # noqa: E402
from app.dataset.generator import generate_presentation_corpus  # noqa: E402
from app.engine.pipeline import analyze_review  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--per-type", type=int, default=3)
    args = parser.parse_args()

    cases = generate_presentation_corpus(per_type=args.per_type, seed=77)
    results: dict[str, list[dict]] = {name: [] for name in ALL_TYPES}
    for case in cases:
        result = analyze_review(case["review"], case["analysis"])
        results[case["type"]].append(
            {
                "score": round(result["score"], 3),
                "decision": result["decision"],
                "codes": [signal["code"] for signal in result["signals"]],
                "expected": case["expected_codes"],
            }
        )

    missing: list[str] = []
    print(f"{'type':32} {'n':>3} {'flag%':>6} {'avg':>6}  missed expected codes")
    print("-" * 100)
    for type_id in ALL_TYPES:
        rows = results[type_id]
        if not rows:
            continue
        flagged = sum(1 for row in rows if row["decision"] in ("hold", "escalate", "remove"))
        average = sum(row["score"] for row in rows) / len(rows)
        expected = TYPE_CATALOG[type_id]["expected_codes"]
        seen = {code for row in rows for code in row["codes"]}
        emitted = [code for code in expected if code in seen]
        never = [code for code in expected if code not in seen]
        if never:
            missing.append(f"{type_id}: {', '.join(never)}")
        print(
            f"{type_id:32} {len(rows):>3} {flagged / len(rows):>6.0%} {average:>6.3f}  "
            f"{('missing ' + ', '.join(never)) if never else 'ok'}"
        )

    print()
    if missing:
        print("MISSING CODES:")
        for line in missing:
            print(" -", line)
        return 1
    print("All expected codes emitted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
