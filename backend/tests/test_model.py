"""Model artifact tests: shape, calibration and scoring consistency."""

from __future__ import annotations

import math

from app.engine.model import ARTIFACT_PATH, EVALUATION_PATH, calibrate, load_model, score_model
from app.engine.pipeline import analyze_review
from app.dataset.generator import generate_presentation_corpus


def test_artifact_exists_and_is_trained():
    assert ARTIFACT_PATH.exists()
    model = load_model()
    assert model["version"].startswith("2026.")
    assert len(model["weights"]) > 50
    assert model["calibration"]["kind"] == "isotonic"
    assert len(model["calibration"]["knots"]) >= 2
    assert all(math.isfinite(value) for value in model["weights"].values())
    assert model["metrics"]["trainSize"] >= 5000
    assert model["metrics"]["rocAuc"] >= 0.9


def test_calibration_is_monotonic():
    knots = sorted(load_model()["calibration"]["knots"], key=lambda knot: knot["x"])
    for previous, current in zip(knots, knots[1:]):
        assert current["x"] >= previous["x"]
        assert current["y"] >= previous["y"] - 1e-9


def test_calibration_clamps_outside_knots():
    model = load_model()
    knots = sorted(model["calibration"]["knots"], key=lambda knot: knot["x"])
    assert calibrate(0.0, model) == knots[0]["y"]
    assert calibrate(1.0, model) == knots[-1]["y"]


def test_score_model_responds_to_duplicate_feature():
    model = {
        "version": "test",
        "intercept": -3.0,
        "weights": {"text.exactDup": 3.0},
        "calibration": {"kind": "identity"},
    }
    positive = score_model({"text.exactDup": 1.0}, model)
    empty = score_model({}, model)
    assert positive > empty


def test_artifact_ships_ensemble_conformal_and_evidence():
    model = load_model()
    assert model["kind"] in ("max-ensemble", "stack", "tree-ensemble")
    assert model["trees"]["trees"]
    assert model["conformal"]["calibrationSize"] >= 100
    assert model["conformal"]["targetFpr"] <= 0.1
    assert model["evidence"]["codes"]
    assert model["featureStats"]


def test_pipeline_model_score_matches_manual_calibration():
    case = next(
        case
        for case in generate_presentation_corpus(per_type=2, seed=321)
        if case["ground_truth"] == "attack"
    )
    result = analyze_review(case["review"], case["analysis"])
    model = load_model()
    manual = calibrate(score_model(result["features"], model), model)
    assert abs(manual - result["modelScore"]) < 1e-9


def test_artifact_has_feature_stats_for_explanations():
    model = load_model()
    stats = model.get("featureStats") or {}
    assert stats
    for name in model["weights"]:
        assert name in stats, f"missing training stats for {name}"
        assert math.isfinite(stats[name]["mean"])
        assert stats[name]["scale"] > 0


def test_evaluation_artifacts_show_improvement():
    import json

    evaluation = json.loads(EVALUATION_PATH.read_text(encoding="utf-8"))
    assert evaluation["test"]["f1"] >= 0.9
    assert evaluation["test"]["falsePositiveRate"] <= 0.03
    assert evaluation["pipeline"]["trained"]["f1"] >= evaluation["pipeline"]["fallback"]["f1"]
    assert evaluation["improvement"]["f1"] > 0
    assert evaluation["perType"]
    assert evaluation["rocCurve"] and evaluation["prCurve"]
    assert evaluation["f1ConfidenceInterval95"]
