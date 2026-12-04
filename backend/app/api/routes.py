"""HTTP API for the review-integrity management console."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request

from ..dataset.catalog import ALL_TYPES, ATTACK_TYPES, CLEAN_TYPES, TYPE_CATALOG
from ..dataset.generator import generate_presentation_corpus
from ..config import DATASET_DIR
from ..engine.codes import CODE_DESCRIPTIONS, CODES, SIGNAL_FAMILIES
from ..engine.conformal import conformal_evaluate
from ..engine.evidence import evidence_logit
from ..engine.model import (
    ARTIFACT_PATH,
    EVALUATION_PATH,
    TRAINING_REPORT_PATH,
    feature_contributions,
    load_model,
    model_info,
)
from ..engine.monitor import audit_feature_drift
from ..engine.pipeline import ReviewValidationError, analyze_review
from ..engine.policy import get_policy, list_policies
from ..engine.triage import triage_analysis
from ..schemas import AnalyzeRequest, DatasetGenerateRequest, StatusUpdate
from ..store import Store

router = APIRouter(prefix="/api")
STARTED_AT = datetime.now(timezone.utc)


def _store(request: Request) -> Store:
    return request.app.state.store


def _read_json(path):
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


@router.get("/health")
def health(request: Request) -> dict:
    store = _store(request)
    stats = store.stats()
    model = load_model()
    return {
        "status": "ok",
        "version": request.app.version,
        "uptimeSeconds": round((datetime.now(timezone.utc) - STARTED_AT).total_seconds(), 1),
        "database": str(store.db_path),
        "reviews": stats["reviews"],
        "modelVersion": model.get("version"),
        "modelLoaded": ARTIFACT_PATH.exists(),
        "artifactPath": str(ARTIFACT_PATH),
    }


@router.get("/meta")
def meta(request: Request) -> dict:
    store = _store(request)
    return {
        "name": request.app.title,
        "version": request.app.version,
        "supportedTypes": len(ALL_TYPES),
        "attackTypes": len(ATTACK_TYPES),
        "cleanTypes": len(CLEAN_TYPES),
        "families": list(SIGNAL_FAMILIES),
        "policies": list_policies(),
        "model": model_info(),
        "dataset": store.dataset_stats(),
        "reasonCodes": [
            {"code": code, "family": family, "description": CODE_DESCRIPTIONS.get(code, "")}
            for code, family in CODES.items()
        ],
    }


@router.get("/summary")
def summary(request: Request) -> dict:
    store = _store(request)
    payload = store.summary()
    evaluation = _read_json(EVALUATION_PATH) or {}
    payload["model"] = {
        **model_info(),
        "evaluation": {
            "test": evaluation.get("test"),
            "pipeline": {
                "trained": (evaluation.get("pipeline") or {}).get("trained"),
                "fallback": (evaluation.get("pipeline") or {}).get("fallback"),
            },
            "improvement": evaluation.get("improvement"),
            "pipelineImprovement": (evaluation.get("pipeline") or {}).get("improvement"),
            "f1ConfidenceInterval95": evaluation.get("f1ConfidenceInterval95"),
            "generatedAt": evaluation.get("generatedAt"),
        },
    }
    payload["dataset"] = store.dataset_stats()
    return payload


@router.get("/reviews")
def reviews(
    request: Request,
    q: str | None = None,
    band: str | None = None,
    decision: str | None = None,
    status: str | None = None,
    sampleType: str | None = None,
    safety: bool | None = None,
    minScore: float | None = Query(default=None, ge=0, le=1),
    sort: str = "risk_desc",
    limit: int = Query(default=40, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return _store(request).list_reviews(
        q=q,
        band=band,
        decision=decision,
        status=status,
        sample_type=sampleType,
        safety=safety,
        min_score=minScore,
        sort=sort,
        limit=limit,
        offset=offset,
    )


@router.get("/reviews/{review_id}")
def review_detail(request: Request, review_id: str) -> dict:
    detail = _store(request).get_review(review_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    analysis = detail["analysis"]
    model = load_model()
    policy = get_policy("balanced")
    conformal = conformal_evaluate(
        analysis["score"],
        model.get("conformal"),
        alpha=(policy.get("conformal") or {}).get("alpha"),
        min_calibration_size=int((policy.get("conformal") or {}).get("minCalibrationSize", 100)),
    )
    if conformal:
        analysis["conformal"] = conformal
    evidence, evidence_contributions = evidence_logit(analysis.get("signals") or [], model.get("evidence"))
    analysis["evidence"] = {
        "logit": evidence,
        "applied": bool(model.get("evidence")) and float(policy.get("evidenceWeight", 0)) > 0,
        "contributions": evidence_contributions,
    }
    triage = triage_analysis(
        {
            "score": analysis["score"],
            "familyScores": analysis.get("familyScores") or {},
            "dataCompleteness": analysis.get("dataCompleteness", 0),
            "safety": analysis.get("safety"),
            "conformal": conformal,
        },
        {"holdThreshold": policy["thresholds"]["hold"]},
    )
    analysis["triage"] = triage
    contributions = feature_contributions(analysis.get("features") or {}, model)
    if contributions:
        analysis["contributions"] = contributions
    return detail


@router.post("/reviews/{review_id}/status")
def review_status(request: Request, review_id: str, payload: StatusUpdate) -> dict:
    try:
        detail = _store(request).update_status(review_id, payload.status, payload.note, payload.actor)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    if detail is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    return detail


@router.post("/analyze")
def analyze(payload: AnalyzeRequest) -> dict:
    review = payload.review.model_dump(exclude_none=True)
    try:
        result = analyze_review(
            review,
            payload.context or {},
            {"policy": payload.policy, "now": payload.now},
        )
    except ReviewValidationError as error:
        raise HTTPException(
            status_code=422, detail={"message": str(error), "code": getattr(error, "code", None), **error.details}
        ) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    contributions = result.get("contributions") or []
    result["featureContributions"] = {
        "risk": [item for item in contributions if item["contribution"] > 0][:8],
        "protective": [item for item in contributions if item["contribution"] < 0][:5],
    }
    return result


@router.get("/types")
def types(request: Request) -> dict:
    return {
        "types": [
            {**entry, "expectedCodes": entry["expectedCodes"]}
            for entry in _store(request).type_coverage()
        ],
        "catalog": [
            {
                "type": type_id,
                "label": TYPE_CATALOG[type_id]["label"],
                "description": TYPE_CATALOG[type_id]["description"],
                "groundTruth": TYPE_CATALOG[type_id]["ground_truth"],
                "family": TYPE_CATALOG[type_id]["family"],
                "strength": TYPE_CATALOG[type_id]["strength"],
                "expectedCodes": TYPE_CATALOG[type_id]["expected_codes"],
            }
            for type_id in ALL_TYPES
        ],
    }


@router.get("/model")
def model_detail() -> dict:
    info = model_info()
    report = _read_json(TRAINING_REPORT_PATH) or {}
    info["featureImportance"] = (report.get("featureImportance") or [])[:40]
    info["featureNames"] = report.get("featureNames") or []
    info["evaluationSummary"] = (report.get("summary") or {})
    return info


@router.get("/model/evaluation")
def model_evaluation() -> dict:
    evaluation = _read_json(EVALUATION_PATH)
    if evaluation is None:
        raise HTTPException(status_code=404, detail="No evaluation artifact. Run scripts/train.py first.")
    return evaluation


@router.get("/model/drift")
def model_drift(
    request: Request, limit: int = Query(default=500, ge=30, le=2000)
) -> dict:
    model = load_model()
    batch = _store(request).feature_rows(limit)
    report = audit_feature_drift(batch, model.get("featureStats"))
    report["modelVersion"] = model.get("version")
    report["samples"] = len(batch)
    return report


@router.get("/triage")
def triage(request: Request, limit: int = Query(default=40, ge=1, le=200)) -> dict:
    store = _store(request)
    items = []
    for candidate in store.triage_candidates(limit * 4):
        safety = (
            {"routed": True, "categories": candidate["safetyCategories"]}
            if candidate["safety"]
            else None
        )
        result = triage_analysis(
            {
                "score": candidate["score"],
                "familyScores": candidate["familyScores"],
                "dataCompleteness": candidate["dataCompleteness"],
                "safety": safety,
            }
        )
        items.append({**candidate, "triage": result})
    items.sort(key=lambda item: (item["triage"]["priority"], item["score"]), reverse=True)
    return {
        "items": items[:limit],
        "total": len(items),
        "bands": {
            band: sum(1 for item in items if item["triage"]["band"] == band)
            for band in ("urgent", "review", "watch", "routine")
        },
    }


@router.get("/dataset")
def dataset(request: Request) -> dict:
    store = _store(request)
    manifest = _read_json(DATASET_DIR / "manifest.json") or {}
    return {
        "stats": store.dataset_stats(),
        "manifest": manifest,
        "coverage": store.type_coverage(),
    }


@router.get("/dataset/coverage")
def dataset_coverage(request: Request) -> dict:
    return {"coverage": _store(request).type_coverage()}


@router.post("/dataset/generate")
def dataset_generate(request: Request, payload: DatasetGenerateRequest) -> dict:
    store = _store(request)
    cases = generate_presentation_corpus(seed=payload.seed)
    stats = store.seed_demo_data(cases=cases, reset=payload.reset, seed=payload.seed)
    return {"stats": stats, "coverage": store.type_coverage()}


@router.get("/activity")
def activity(request: Request) -> dict:
    return {"activity": _store(request).summary()["activity"]}
