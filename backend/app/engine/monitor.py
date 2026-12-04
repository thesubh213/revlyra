"""Feature drift monitoring (parity with model/monitor.ts).

PSI and an approximate KS distance are computed against reference quantile
bins stored in the model artifact. Standard PSI thresholds: <0.10 stable,
0.10-0.25 moderate, >=0.25 major.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone


def _bucket(value: float, edges: list[float]) -> int:
    low, high = 0, len(edges) - 1
    while low < high:
        mid = (low + high) // 2
        if value < edges[mid]:
            high = mid
        else:
            low = mid + 1
    return max(0, min(len(edges) - 2, low - 1))


def _severity(psi: float) -> str:
    if psi >= 0.25:
        return "major"
    if psi >= 0.1:
        return "moderate"
    return "stable"


def audit_feature_drift(
    batch: list[dict[str, float]],
    reference: dict[str, dict] | None,
    *,
    top: int = 8,
    min_samples: int = 30,
) -> dict:
    alerts: list[dict] = []
    if not reference or len(batch) < min_samples:
        return {
            "healthy": True,
            "featuresMonitored": 0,
            "maxPsi": 0.0,
            "maxKs": 0.0,
            "alerts": [],
            "generatedAt": datetime.now(timezone.utc).isoformat(),
        }

    for feature, stat in reference.items():
        quantiles = stat.get("quantiles") or []
        if len(quantiles) < 2:
            continue
        edges = sorted({float(value) for value in quantiles})
        if len(edges) < 2:
            continue
        current = [
            float(row[feature])
            for row in batch
            if feature in row and math.isfinite(float(row[feature]))
        ]
        if len(current) < min_samples:
            continue

        buckets = len(edges) - 1
        counts = [0] * buckets
        for value in current:
            counts[_bucket(value, edges)] += 1
        expected = 1.0 / buckets
        psi = 0.0
        for count in counts:
            actual = max(1e-6, count / len(current))
            psi += (actual - expected) * math.log(actual / expected)
        psi = round(max(0.0, psi), 4)

        ks = 0.0
        for index in range(buckets + 1):
            edge = edges[min(index, len(edges) - 1)]
            ref_cdf = index / buckets
            cur_cdf = sum(1 for value in current if value <= edge) / len(current)
            ks = max(ks, abs(ref_cdf - cur_cdf))

        current_mean = sum(current) / len(current)
        reference_mean = float(stat.get("mean", 0.0))
        delta = current_mean - reference_mean
        alerts.append(
            {
                "feature": feature,
                "psi": psi,
                "ks": round(ks, 4),
                "severity": _severity(psi),
                "direction": "stable" if abs(delta) <= 1e-9 else ("up" if delta > 0 else "down"),
                "referenceMean": round(reference_mean, 4),
                "currentMean": round(current_mean, 4),
            }
        )

    alerts.sort(key=lambda item: (item["psi"], item["ks"]), reverse=True)
    top_alerts = alerts[:top]
    return {
        "healthy": all(alert["severity"] != "major" for alert in top_alerts),
        "featuresMonitored": len(alerts),
        "maxPsi": top_alerts[0]["psi"] if top_alerts else 0.0,
        "maxKs": max((alert["ks"] for alert in top_alerts), default=0.0),
        "alerts": top_alerts,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
    }
