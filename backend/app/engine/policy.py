"""Policy presets and decision thresholds (parity with core policy presets)."""

from __future__ import annotations

from copy import deepcopy

SIGNAL_FAMILIES = (
    "content",
    "behaviour",
    "temporal",
    "media",
    "network",
    "graph",
    "rating",
    "policy",
)

BASE_POLICY = {
    "id": "balanced",
    "version": "1.2.0",
    "familyWeights": {
        "content": 2.8,
        "behaviour": 2.2,
        "temporal": 1.7,
        "media": 2.4,
        "network": 0.7,
        "graph": 2.1,
        "rating": 1.1,
        "policy": 0.9,
    },
    "modelWeight": 1.1,
    "evidenceWeight": 0.2,
    "intercept": -3.3,
    "thresholds": {
        "label": 0.3,
        "downrank": 0.55,
        "hold": 0.75,
        "remove": 0.95,
        "escalate": 0.85,
    },
    "hardFlagFloor": 0.82,
    "minConfidenceForRemove": 0.6,
    "autoRemove": False,
    "safety": {"enabled": True, "styleSuppression": True},
    "conformal": {"enabled": True, "alpha": 0.05, "vetoAutoRemove": True, "minCalibrationSize": 100},
    "integrity": {
        "recencyHalfLifeDays": 120,
        "verifiedBoost": 1.15,
        "unverifiedFactor": 0.9,
        "ensureCritical": True,
    },
    "disabledDetectors": [],
    "disabledFamilies": [],
}


def _merge(base: dict, override: dict) -> dict:
    result = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key].update(value)
        else:
            result[key] = value
    return result


PRESETS = {
    "balanced": _merge(BASE_POLICY, {}),
    "strict": _merge(
        BASE_POLICY,
        {
            "id": "strict",
            "familyWeights": {"content": 3.1, "graph": 2.5, "media": 2.7},
            "intercept": -2.9,
            "thresholds": {"label": 0.2, "downrank": 0.4, "hold": 0.6, "remove": 0.9, "escalate": 0.72},
        },
    ),
    "lenient": _merge(
        BASE_POLICY,
        {
            "id": "lenient",
            "familyWeights": {"content": 2.4, "graph": 1.6, "network": 0.4},
            "intercept": -3.8,
            "thresholds": {
                "label": 0.4,
                "downrank": 0.65,
                "hold": 0.82,
                "remove": 0.97,
                "escalate": 0.9,
            },
        },
    ),
    "marketplace": _merge(
        BASE_POLICY,
        {
            "id": "marketplace",
            "familyWeights": {"content": 3.0, "media": 2.7, "graph": 2.4, "rating": 1.3},
        },
    ),
    "local-business": _merge(
        BASE_POLICY,
        {
            "id": "local-business",
            "familyWeights": {
                "content": 2.5,
                "behaviour": 2.4,
                "temporal": 2.1,
                "network": 0.5,
                "media": 1.8,
                "policy": 1.2,
            },
        },
    ),
    "app-store": _merge(
        BASE_POLICY,
        {"id": "app-store", "familyWeights": {"content": 2.9, "graph": 2.2, "temporal": 1.9}},
    ),
    "travel": _merge(
        BASE_POLICY,
        {"id": "travel", "familyWeights": {"media": 2.9, "temporal": 2.1, "content": 2.6, "policy": 1.1}},
    ),
}


def get_policy(name_or_policy: str | dict | None = None) -> dict:
    if isinstance(name_or_policy, dict):
        return name_or_policy
    name = name_or_policy or "balanced"
    if name not in PRESETS:
        raise ValueError(f"Unknown policy preset '{name}'. Available: {', '.join(PRESETS)}")
    return deepcopy(PRESETS[name])


def list_policies() -> list[str]:
    return list(PRESETS)
