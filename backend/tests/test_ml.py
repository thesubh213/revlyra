"""Tests for conformal risk control, evidence fusion, triage and evasion."""

from __future__ import annotations

from app.engine.conformal import conformal_evaluate, downsample_scores
from app.engine.evidence import evidence_logit, fit_evidence_artifact
from app.engine.normalize import normalize_review
from app.engine.triage import triage_analysis


def test_conformal_excludes_clean_for_high_score():
    artifact = {
        "version": "test",
        "alpha": 0.05,
        "targetFpr": 0.05,
        "calibrationSize": 200,
        "cleanQuantile": 0.4,
        "attackQuantile": 0.6,
        "cleanScores": [index / 200 for index in range(100)],
        "attackScores": [0.5 + index / 200 for index in range(100)],
    }
    result = conformal_evaluate(0.9, artifact)
    assert result is not None
    assert result["predictionSet"] == ["manipulation"]
    assert result["pClean"] <= result["alpha"]
    assert result["abstain"] is False


def test_conformal_abstains_when_classes_overlap():
    artifact = {
        "version": "test",
        "alpha": 0.05,
        "targetFpr": 0.05,
        "calibrationSize": 200,
        "cleanQuantile": 0.5,
        "attackQuantile": 0.5,
        "cleanScores": [index / 100 for index in range(100)],
        "attackScores": [index / 100 for index in range(100)],
    }
    result = conformal_evaluate(0.5, artifact)
    assert result is not None
    assert result["abstain"] is True
    assert set(result["predictionSet"]) == {"clean", "manipulation"}


def test_conformal_rejects_undersized_calibration():
    assert conformal_evaluate(0.5, None) is None
    assert (
        conformal_evaluate(
            0.5,
            {
                "alpha": 0.05,
                "calibrationSize": 10,
                "cleanScores": [0.1],
                "attackScores": [0.9],
            },
        )
        is None
    )


def test_evidence_shrinks_rare_codes_and_caps_total():
    observations = [
        *({"codes": ["TEXT_EXACT_DUPLICATE_CROSS_ACCOUNT"], "label": 1} for _ in range(60)),
        *({"codes": ["TEXT_GENERIC"], "label": 0} for _ in range(40)),
        *({"codes": ["TEXT_EVASION_ATTEMPT"], "label": 1} for _ in range(5)),
    ]
    artifact = fit_evidence_artifact(observations, min_support=10)
    assert artifact["codes"]["TEXT_EXACT_DUPLICATE_CROSS_ACCOUNT"]["llr"] > 0
    assert artifact["codes"]["TEXT_GENERIC"]["llr"] < 0
    assert "TEXT_EVASION_ATTEMPT" not in artifact["codes"]

    signals = [
        {
            "code": "TEXT_EXACT_DUPLICATE_CROSS_ACCOUNT",
            "family": "content",
            "confidence": 0.9,
            "severity": 0.9,
        }
    ]
    total, contributions = evidence_logit(signals, artifact)
    assert 0 < total <= 6
    assert contributions[0]["code"] == "TEXT_EXACT_DUPLICATE_CROSS_ACCOUNT"


def test_triage_prioritises_boundary_and_safety():
    base = {
        "familyScores": {
            "content": 0.2,
            "behaviour": 0.1,
            "temporal": 0,
            "media": 0,
            "network": 0,
            "graph": 0,
            "rating": 0,
            "policy": 0,
        },
        "dataCompleteness": 0.9,
    }
    near = triage_analysis({**base, "score": 0.75})
    far = triage_analysis({**base, "score": 0.2})
    assert near["priority"] > far["priority"]
    assert "NEAR_DECISION_BOUNDARY" in near["reasons"]
    urgent = triage_analysis(
        {**base, "score": 0.5, "safety": {"routed": True, "categories": ["assault"]}}
    )
    assert urgent["band"] == "urgent"


def test_evasion_features_cover_new_patterns():
    leet = normalize_review("Th1s pr0duct is aw3s0me and w0rks gr8")
    assert leet.stats["leetTokens"] >= 2
    assert leet.stats["evasionScore"] >= 0.4
    spaced = normalize_review("g r e a t product")
    assert spaced.stats["spacedLetterRuns"] == 1
    bidi = normalize_review("\u202ebest product ever\u202c")
    assert bidi.stats["bidiControls"] >= 1
    clean = normalize_review("I bought the mp3 player and a 12mm drill bit in 2024.")
    assert clean.stats["leetTokens"] == 0
    assert clean.stats["evasionScore"] < 0.2


def test_downsample_preserves_range():
    values = [index / 1000 for index in range(2000)]
    sampled = downsample_scores(values, 101)
    assert len(sampled) == 101
    assert sampled[0] == 0
    assert sampled[-1] == values[-1]
