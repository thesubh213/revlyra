"""Fixture coverage: every supported type emits its reason codes."""

from __future__ import annotations

import random

import pytest

from app.dataset.catalog import ALL_TYPES, CLEAN_TYPES, TYPE_CATALOG
from app.dataset.generator import generate_corpus, generate_presentation_corpus, generate_type
from app.engine.pipeline import analyze_review


def test_presentation_corpus_covers_every_type():
    cases = generate_presentation_corpus(seed=404)
    types = {case["type"] for case in cases}
    assert types == set(ALL_TYPES)
    assert len(cases) > 400
    attack_rate = sum(case["label"] for case in cases) / len(cases)
    assert 0.25 <= attack_rate <= 0.5


def test_training_corpus_has_label_balance_and_every_type():
    cases = generate_corpus(3000, seed=11, split="train")
    types = {case["type"] for case in cases}
    assert types == set(ALL_TYPES)
    attack_rate = sum(case["label"] for case in cases) / len(cases)
    assert 0.3 <= attack_rate <= 0.6


@pytest.mark.parametrize("type_id", ALL_TYPES)
def test_type_emits_expected_codes(type_id):
    expected = TYPE_CATALOG[type_id]["expected_codes"]
    cases = generate_type(random.Random(9000 + ALL_TYPES.index(type_id)), "test", type_id, 20, 0)
    typed_cases = [case for case in cases if case["type"] == type_id]
    assert typed_cases, f"{type_id} generated no typed cases"
    results = [analyze_review(case["review"], case["analysis"]) for case in typed_cases]

    if expected:
        emitted = {signal["code"] for result in results for signal in result["signals"]}
        missing = [code for code in expected if code not in emitted]
        assert not missing, f"{type_id} never emitted: {missing}"
        hit_cases = sum(
            1 for result in results if any(signal["code"] in expected for signal in result["signals"])
        )
        assert hit_cases / len(results) >= 0.8, f"{type_id} only {hit_cases}/{len(results)} hit"
    else:
        for result in results:
            assert result["decision"] != "remove", f"clean type {type_id} was auto-removed"


def test_clean_types_are_not_mass_flagged():
    cases = generate_corpus(2500, seed=21, split="validation", types=CLEAN_TYPES)
    flagged = 0
    for case in cases:
        result = analyze_review(case["review"], case["analysis"])
        if result["score"] >= 0.75:
            flagged += 1
    assert flagged / len(cases) < 0.08


def test_attack_types_are_flagged_majority():
    attack_types = [
        type_id for type_id, meta in TYPE_CATALOG.items() if meta["ground_truth"] == "attack"
    ]
    cases = generate_corpus(2500, seed=22, split="test", types=attack_types)
    flagged = 0
    for case in cases:
        result = analyze_review(case["review"], case["analysis"])
        if result["score"] >= 0.75:
            flagged += 1
    assert flagged / len(cases) >= 0.8
