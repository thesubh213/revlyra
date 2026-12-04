"""HTTP API tests against a seeded temporary database."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.dataset.catalog import ALL_TYPES
from app.main import create_app


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["reviews"] > 0
    assert body["modelLoaded"] is True


def test_ui_is_served(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Revlyra" in response.text
    assert "Review integrity" in response.text
    assert "Triage" in response.text
    script = client.get("/app.js")
    assert script.status_code == 200
    styles = client.get("/styles.css")
    assert styles.status_code == 200


def test_meta(client):
    body = client.get("/api/meta").json()
    assert body["supportedTypes"] == len(ALL_TYPES)
    assert body["attackTypes"] + body["cleanTypes"] == body["supportedTypes"]
    assert body["model"]["featureCount"] > 40
    assert len(body["policies"]) >= 5
    assert body["reasonCodes"]
    assert body["model"]["kind"] in ("max-ensemble", "stack", "tree-ensemble")
    assert body["model"]["conformal"]["calibrationSize"] >= 100


def test_triage_queue_is_prioritised(client):
    body = client.get("/api/triage?limit=10").json()
    assert body["items"]
    priorities = [item["triage"]["priority"] for item in body["items"]]
    assert priorities == sorted(priorities, reverse=True)
    assert set(body["bands"]) == {"urgent", "review", "watch", "routine"}
    first = body["items"][0]
    assert "triage" in first and "band" in first["triage"]


def test_model_drift_report(client):
    body = client.get("/api/model/drift?limit=200").json()
    assert body["featuresMonitored"] > 0
    assert body["samples"] > 0
    assert isinstance(body["healthy"], bool)
    if body["alerts"]:
        assert body["alerts"][0]["severity"] in ("stable", "moderate", "major")


def test_type_coverage(client):
    body = client.get("/api/types").json()
    assert len(body["catalog"]) == len(ALL_TYPES)
    counts = {entry["type"]: entry["count"] for entry in body["types"]}
    for type_id in ALL_TYPES:
        assert counts[type_id] > 0, f"{type_id} missing from demo data"


def test_summary(client):
    body = client.get("/api/summary").json()
    totals = body["totals"]
    assert totals["reviews"] > 0
    assert totals["flagged"] <= totals["reviews"]
    assert sum(body["bands"].values()) == totals["reviews"]
    assert body["trend"]
    assert body["topReasons"]
    assert body["model"]["version"]
    assert body["model"]["evaluation"]["test"]["rocAuc"] >= 0.9


def test_reviews_list_and_filters(client):
    body = client.get("/api/reviews?limit=5").json()
    assert body["total"] > 0
    assert len(body["items"]) <= 5
    item = body["items"][0]
    assert {"id", "score", "band", "humanStatus", "safety", "familyScores"} <= set(item)
    assert isinstance(item["familyScores"], dict)

    high = client.get("/api/reviews?band=critical,high&limit=10").json()
    assert all(entry["band"] in {"critical", "high"} for entry in high["items"])

    safety = client.get("/api/reviews?safety=true&limit=10").json()
    assert all(entry["safety"] for entry in safety["items"])

    search = client.get("/api/reviews?q=drill&limit=10").json()
    assert search["total"] >= 1


def test_review_detail_and_status_workflow(client):
    listed = client.get("/api/reviews?limit=1").json()["items"][0]
    detail = client.get(f"/api/reviews/{listed['id']}").json()
    assert detail["review"]["id"] == listed["id"]
    assert "reasons" in detail["analysis"]
    assert "features" in detail["analysis"]
    assert detail["analysis"]["conformal"]["calibrationSize"] >= 100
    assert detail["analysis"]["triage"]["band"] in {"routine", "watch", "review", "urgent"}
    assert isinstance(detail["analysis"]["contributions"], list)
    assert detail["analysis"]["evidence"]["applied"] is True
    assert detail["state"]["humanStatus"] in {"pending", "approved", "escalated", "removed"}

    response = client.post(
        f"/api/reviews/{listed['id']}/status",
        json={"status": "approved", "note": "Checked by test", "actor": "pytest"},
    )
    assert response.status_code == 200
    updated = response.json()
    assert updated["state"]["humanStatus"] == "approved"
    assert updated["state"]["humanNote"] == "Checked by test"
    assert any(event["kind"] == "review.approved" for event in updated["events"])


def test_review_not_found(client):
    assert client.get("/api/reviews/does-not-exist").status_code == 404
    assert (
        client.post("/api/reviews/does-not-exist/status", json={"status": "approved"}).status_code
        == 404
    )


def test_analyze_duplicate(client):
    payload = {
        "review": {
            "itemId": "dupe-item",
            "reviewerId": "copier",
            "rating": 5,
            "text": "The 12mm chuck holds bits securely and the battery lasted four hours.",
            "submittedAt": "2026-11-17T10:00:00Z",
            "verifiedPurchase": False,
        },
        "context": {
            "reviewer": {
                "id": "copier",
                "accountCreatedAt": "2026-11-15T10:00:00Z",
                "totalReviews": 1,
                "reviewsLast24h": 6,
                "ratingDistribution": [0, 0, 0, 0, 1],
                "sharedDeviceCount": 4,
                "sharedSubnetCount": 22,
                "recentIntervalsSeconds": [8, 11, 14, 17, 20],
                "recentReviewTimestamps": ["2026-11-17T09:55:00Z"],
            },
            "item": {
                "id": "dupe-item",
                "totalReviews": 120,
                "averageRating": 4.1,
                "ratingDistribution": [6, 8, 16, 35, 55],
                "recentReviews24h": 2,
                "expectedReviewsPerDay": 3,
                "baselineDistribution": [0.05, 0.07, 0.13, 0.3, 0.45],
                "baselineMean": 4.1,
            },
            "corpus": {"totalReviews": 5000},
            "peer": {"medianReviewsPerDay": 0.6},
            "textMatches": [
                {
                    "reviewId": "original",
                    "reviewerId": "original-user",
                    "itemId": "dupe-item",
                    "similarity": 1,
                    "kind": "exact",
                }
            ],
        },
    }
    response = client.post("/api/analyze", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["score"] >= 0.75
    assert any(reason["code"] == "TEXT_EXACT_DUPLICATE_CROSS_ACCOUNT" for reason in body["reasons"])
    assert body["featureContributions"]["risk"] or body["featureContributions"]["protective"]


def test_analyze_safety_routing(client):
    response = client.post(
        "/api/analyze",
        json={
            "review": {
                "itemId": "hotel",
                "reviewerId": "guest",
                "rating": 1,
                "text": (
                    "Someone was attacked at knifepoint near the entrance and the hotel took two "
                    "hours to call the police. The paramedics arrived later."
                ),
                "submittedAt": "2026-11-17T10:00:00Z",
            }
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["safety"]["routed"] is True
    assert body["decision"] == "escalate"
    assert any(reason["code"] == "SAFETY_REVIEW" for reason in body["reasons"])


def test_analyze_validation_error(client):
    response = client.post(
        "/api/analyze",
        json={
            "review": {
                "itemId": "item",
                "reviewerId": "user",
                "rating": 9,
                "text": "x",
                "submittedAt": "2026-11-17T10:00:00Z",
            }
        },
    )
    assert response.status_code == 422


def test_dataset_endpoint(client):
    body = client.get("/api/dataset").json()
    assert body["stats"]["total"] > 0
    assert body["stats"]["attacks"] > 0
    assert body["stats"]["clean"] > 0
    assert len(body["coverage"]) == len(ALL_TYPES)
    # Datasets are generated locally and gitignored; a fresh checkout has no
    # manifest until scripts/train.py runs.
    manifest = body["manifest"]
    if manifest:
        assert manifest["sizes"]["test"] > 0


def test_dataset_generate_endpoint(tmp_path):
    application = create_app(db_path=tmp_path / "regen.db", seed=False)
    with TestClient(application) as isolated:
        response = isolated.post("/api/dataset/generate", json={"seed": 7, "reset": True})
        assert response.status_code == 200
        body = response.json()
        assert body["stats"]["reviews"] > 400
        assert len(body["coverage"]) == len(ALL_TYPES)
        assert all(entry["count"] > 0 for entry in body["coverage"])
        health = isolated.get("/api/health").json()
        assert health["reviews"] == body["stats"]["reviews"]


def test_model_endpoints(client):
    model = client.get("/api/model").json()
    assert model["featureCount"] > 40
    assert model["featureImportance"]
    assert model["metrics"]["rocAuc"] >= 0.9

    evaluation = client.get("/api/model/evaluation").json()
    assert evaluation["test"]["rocAuc"] >= 0.9
    assert evaluation["pipeline"]["trained"]["f1"] >= evaluation["pipeline"]["fallback"]["f1"]
    assert evaluation["integrity"]["failures"] == []
    assert evaluation["integrity"]["safety"]["autoRemoved"] == 0
