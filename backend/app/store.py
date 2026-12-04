"""SQLite persistence, demo seeding and dashboard aggregations."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .dataset.catalog import ALL_TYPES, TYPE_CATALOG
from .dataset.generator import generate_presentation_corpus
from .engine.pipeline import analyze_review

SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
    id TEXT PRIMARY KEY,
    item_id TEXT NOT NULL,
    item_name TEXT,
    item_category TEXT,
    reviewer_id TEXT NOT NULL,
    reviewer_name TEXT,
    rating REAL NOT NULL,
    title TEXT,
    text TEXT NOT NULL,
    submitted_at TEXT NOT NULL,
    verified_purchase INTEGER,
    reviewer_relationship TEXT,
    media_json TEXT,
    context_json TEXT,
    metadata_json TEXT,
    sample_type TEXT,
    expected_codes_json TEXT,
    ground_truth TEXT,
    split TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS analyses (
    review_id TEXT PRIMARY KEY REFERENCES reviews(id) ON DELETE CASCADE,
    score REAL NOT NULL,
    band TEXT NOT NULL,
    decision TEXT NOT NULL,
    confidence REAL,
    data_completeness REAL,
    model_score REAL,
    model_version TEXT,
    policy_version TEXT,
    signals_json TEXT,
    reasons_json TEXT,
    family_scores_json TEXT,
    family_details_json TEXT,
    safety_json TEXT,
    features_json TEXT,
    provisional INTEGER,
    timings_json TEXT,
    top_reason_code TEXT,
    reason_count INTEGER,
    signal_count INTEGER,
    has_safety INTEGER,
    human_status TEXT DEFAULT 'pending',
    human_note TEXT,
    human_actor TEXT,
    human_at TEXT
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    kind TEXT NOT NULL,
    review_id TEXT,
    actor TEXT,
    detail TEXT
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_analyses_score ON analyses(score);
CREATE INDEX IF NOT EXISTS idx_analyses_band ON analyses(band);
CREATE INDEX IF NOT EXISTS idx_analyses_decision ON analyses(decision);
CREATE INDEX IF NOT EXISTS idx_analyses_status ON analyses(human_status);
CREATE INDEX IF NOT EXISTS idx_reviews_submitted ON reviews(submitted_at);
CREATE INDEX IF NOT EXISTS idx_reviews_type ON reviews(sample_type);
CREATE INDEX IF NOT EXISTS idx_events_at ON events(at);
"""

ALLOWED_STATUSES = {"pending", "approved", "escalated", "removed"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(timezone.utc)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _stable_int(value: str) -> int:
    return int(hashlib.sha256(value.encode("utf-8")).hexdigest()[:8], 16)


class Store:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connection(self):
        connection = sqlite3.connect(self.db_path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def init_schema(self) -> None:
        with self.connection() as connection:
            connection.executescript(SCHEMA)

    # ------------------------------------------------------------------
    # seeding
    # ------------------------------------------------------------------

    def is_seeded(self) -> bool:
        with self.connection() as connection:
            row = connection.execute("SELECT COUNT(*) AS count FROM reviews").fetchone()
            return row is not None and row["count"] > 0

    def load_presentation_cases(self, seed: int = 404) -> list[dict]:
        presentation_path = Path(__file__).resolve().parent.parent / "artifacts" / "datasets" / "presentation.json"
        if presentation_path.exists():
            try:
                return json.loads(presentation_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                pass
        return generate_presentation_corpus(seed=seed)

    def seed_demo_data(self, cases: list[dict] | None = None, *, reset: bool = False, seed: int = 404) -> dict:
        if cases is None:
            cases = self.load_presentation_cases(seed=seed)
        with self.connection() as connection:
            if reset:
                connection.executescript(
                    "DELETE FROM analyses; DELETE FROM events; DELETE FROM reviews; DELETE FROM meta;"
                )
            elif connection.execute("SELECT COUNT(*) AS count FROM reviews").fetchone()["count"] > 0:
                return self.stats()

            created_at = _now()
            seeded_statuses = Counter()
            seeded_events = 0
            for case in cases:
                review = case["review"]
                analysis = analyze_review(review, case.get("analysis") or {})
                status = self._demo_status(case, analysis)
                seeded_statuses[status] += 1
                human_at = None
                human_actor = None
                human_note = None
                if status != "pending":
                    submitted = _parse_iso(review.get("submittedAt"))
                    handled = submitted + timedelta(days=1, hours=_stable_int(case["id"]) % 12)
                    human_at = handled.isoformat()
                    human_actor = "demo.ops"
                    human_note = {
                        "approved": "Cleared after review.",
                        "removed": "Removed after human review.",
                        "escalated": "Escalated to the trust and safety team.",
                    }.get(status, "Reviewed.")
                media = review.get("media")
                connection.execute(
                    """
                    INSERT INTO reviews (
                        id, item_id, item_name, item_category, reviewer_id, reviewer_name,
                        rating, title, text, submitted_at, verified_purchase, reviewer_relationship,
                        media_json, context_json, metadata_json, sample_type, expected_codes_json,
                        ground_truth, split, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        review["id"],
                        review["itemId"],
                        review.get("itemName"),
                        review.get("itemCategory"),
                        review["reviewerId"],
                        review.get("reviewerName"),
                        float(review["rating"]),
                        review.get("title"),
                        review["text"],
                        review["submittedAt"],
                        1 if review.get("verifiedPurchase") else 0,
                        review.get("reviewerRelationship"),
                        json.dumps(media) if media else None,
                        json.dumps(review.get("context")) if review.get("context") else None,
                        json.dumps(review.get("metadata")) if review.get("metadata") else None,
                        case.get("type"),
                        json.dumps(case.get("expected_codes") or []),
                        case.get("ground_truth"),
                        case.get("split", "presentation"),
                        created_at,
                    ),
                )
                reasons = analysis.get("reasons") or []
                signals = analysis.get("signals") or []
                top_reason = reasons[0] if reasons else None
                connection.execute(
                    """
                    INSERT INTO analyses (
                        review_id, score, band, decision, confidence, data_completeness, model_score,
                        model_version, policy_version, signals_json, reasons_json, family_scores_json,
                        family_details_json, safety_json, features_json, provisional, timings_json,
                        top_reason_code, reason_count, signal_count, has_safety, human_status,
                        human_note, human_actor, human_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        review["id"],
                        analysis["score"],
                        analysis["band"],
                        analysis["decision"],
                        analysis["confidence"],
                        analysis["dataCompleteness"],
                        analysis["modelScore"],
                        analysis["modelVersion"],
                        analysis["policyVersion"],
                        json.dumps(signals),
                        json.dumps(reasons),
                        json.dumps(analysis["familyScores"]),
                        json.dumps(analysis["familyDetails"]),
                        json.dumps(analysis.get("safety")) if analysis.get("safety") else None,
                        json.dumps(analysis.get("features") or {}),
                        1 if analysis.get("provisional") else 0,
                        json.dumps(analysis.get("timings") or {}),
                        top_reason["code"] if top_reason else None,
                        len(reasons),
                        len(signals),
                        1 if analysis.get("safety", {}).get("routed") else 0,
                        status,
                        human_note,
                        human_actor,
                        human_at,
                    ),
                )
                if status != "pending":
                    connection.execute(
                        "INSERT INTO events (at, kind, review_id, actor, detail) VALUES (?, ?, ?, ?, ?)",
                        (
                            human_at or created_at,
                            f"review.{status}",
                            review["id"],
                            human_actor,
                            human_note,
                        ),
                    )
                    seeded_events += 1

            connection.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('seeded_at', ?)",
                (created_at,),
            )
            connection.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('seed', ?)",
                (str(seed),),
            )
            connection.execute(
                "INSERT INTO events (at, kind, review_id, actor, detail) VALUES (?, ?, ?, ?, ?)",
                (
                    created_at,
                    "dataset.seeded",
                    None,
                    "system",
                    f"Loaded {len(cases)} demo reviews covering {len({case['type'] for case in cases})} types.",
                ),
            )
        return self.stats()

    def _demo_status(self, case: dict, analysis: dict) -> str:
        marker = _stable_int(case["id"]) % 100
        if analysis.get("safety", {}).get("routed"):
            return "pending"
        if case.get("ground_truth") == "clean":
            return "approved" if marker < 82 else "pending"
        if analysis["score"] >= 0.85 and marker < 10:
            return "removed"
        if marker < 22:
            return "escalated"
        if analysis["score"] < 0.9 and marker < 30:
            return "approved"
        return "pending"

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------

    def stats(self) -> dict:
        with self.connection() as connection:
            reviews = connection.execute("SELECT COUNT(*) AS count FROM reviews").fetchone()["count"]
            analyses = connection.execute("SELECT COUNT(*) AS count FROM analyses").fetchone()["count"]
            seeded = connection.execute("SELECT value FROM meta WHERE key = 'seeded_at'").fetchone()
            model = connection.execute(
                "SELECT model_version, COUNT(*) AS count FROM analyses GROUP BY model_version ORDER BY count DESC LIMIT 1"
            ).fetchone()
        return {
            "reviews": reviews,
            "analyses": analyses,
            "seededAt": seeded["value"] if seeded else None,
            "modelVersion": model["model_version"] if model else None,
        }

    def list_reviews(
        self,
        *,
        q: str | None = None,
        band: str | None = None,
        decision: str | None = None,
        status: str | None = None,
        sample_type: str | None = None,
        safety: bool | None = None,
        min_score: float | None = None,
        sort: str = "risk_desc",
        limit: int = 40,
        offset: int = 0,
    ) -> dict:
        clauses = ["1 = 1"]
        params: list = []
        if q:
            like = f"%{q.strip()}%"
            clauses.append(
                "(r.text LIKE ? OR r.item_name LIKE ? OR r.reviewer_name LIKE ? OR r.id LIKE ?)"
            )
            params.extend([like, like, like, like])
        if band:
            bands = [value for value in band.split(",") if value]
            if bands:
                clauses.append(f"a.band IN ({','.join('?' for _ in bands)})")
                params.extend(bands)
        if decision:
            decisions = [value for value in decision.split(",") if value]
            if decisions:
                clauses.append(f"a.decision IN ({','.join('?' for _ in decisions)})")
                params.extend(decisions)
        if status:
            statuses = [value for value in status.split(",") if value]
            if statuses:
                clauses.append(f"a.human_status IN ({','.join('?' for _ in statuses)})")
                params.extend(statuses)
        if sample_type:
            clauses.append("r.sample_type = ?")
            params.append(sample_type)
        if safety is not None:
            clauses.append("a.has_safety = ?")
            params.append(1 if safety else 0)
        if min_score is not None:
            clauses.append("a.score >= ?")
            params.append(min_score)

        order = {
            "risk_desc": "a.score DESC, r.submitted_at DESC",
            "risk_asc": "a.score ASC, r.submitted_at DESC",
            "recent": "r.submitted_at DESC",
            "oldest": "r.submitted_at ASC",
            "rating": "r.rating DESC, r.submitted_at DESC",
        }.get(sort, "a.score DESC, r.submitted_at DESC")

        where = " AND ".join(clauses)
        with self.connection() as connection:
            total = connection.execute(
                f"SELECT COUNT(*) AS count FROM reviews r JOIN analyses a ON a.review_id = r.id WHERE {where}",
                params,
            ).fetchone()["count"]
            rows = connection.execute(
                f"""
                SELECT r.*, a.score, a.band, a.decision, a.confidence, a.human_status,
                       a.top_reason_code, a.reason_count, a.signal_count, a.has_safety, a.safety_json,
                       a.family_scores_json
                FROM reviews r JOIN analyses a ON a.review_id = r.id
                WHERE {where}
                ORDER BY {order}
                LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()
        return {"total": total, "limit": limit, "offset": offset, "items": [self._card(row) for row in rows]}

    def triage_candidates(self, limit: int = 200) -> list[dict]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT r.id, r.item_id, r.item_name, r.reviewer_name, r.rating, r.title, r.text,
                       r.submitted_at, r.sample_type, r.ground_truth,
                       a.score, a.band, a.decision, a.confidence, a.data_completeness,
                       a.family_scores_json, a.has_safety, a.safety_json, a.human_status
                FROM reviews r JOIN analyses a ON a.review_id = r.id
                WHERE a.human_status = 'pending'
                ORDER BY a.score DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        items = []
        for row in rows:
            safety = json.loads(row["safety_json"]) if row["safety_json"] else None
            items.append(
                {
                    "id": row["id"],
                    "itemId": row["item_id"],
                    "itemName": row["item_name"],
                    "reviewerName": row["reviewer_name"],
                    "rating": row["rating"],
                    "title": row["title"],
                    "snippet": (row["text"][:160] + "…") if len(row["text"]) > 160 else row["text"],
                    "submittedAt": row["submitted_at"],
                    "sampleType": row["sample_type"],
                    "groundTruth": row["ground_truth"],
                    "score": round(row["score"], 4),
                    "band": row["band"],
                    "decision": row["decision"],
                    "confidence": round(row["confidence"] or 0, 4),
                    "dataCompleteness": round(row["data_completeness"] or 0, 4),
                    "familyScores": json.loads(row["family_scores_json"] or "{}"),
                    "safety": bool(row["has_safety"]),
                    "safetyCategories": safety.get("categories", []) if safety else [],
                    "humanStatus": row["human_status"],
                }
            )
        return items

    def feature_rows(self, limit: int = 500) -> list[dict[str, float]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT a.features_json
                FROM analyses a JOIN reviews r ON r.id = a.review_id
                WHERE a.features_json IS NOT NULL
                ORDER BY r.submitted_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [json.loads(row["features_json"]) for row in rows if row["features_json"]]

    def _card(self, row: sqlite3.Row) -> dict:
        safety = json.loads(row["safety_json"]) if row["safety_json"] else None
        family_scores = json.loads(row["family_scores_json"] or "{}")
        return {
            "id": row["id"],
            "itemId": row["item_id"],
            "itemName": row["item_name"],
            "itemCategory": row["item_category"],
            "reviewerName": row["reviewer_name"],
            "rating": row["rating"],
            "title": row["title"],
            "snippet": (row["text"][:180] + "…") if len(row["text"]) > 180 else row["text"],
            "submittedAt": row["submitted_at"],
            "verifiedPurchase": bool(row["verified_purchase"]),
            "score": round(row["score"], 4),
            "band": row["band"],
            "decision": row["decision"],
            "confidence": round(row["confidence"] or 0, 4),
            "topReason": row["top_reason_code"],
            "reasonCount": row["reason_count"],
            "signalCount": row["signal_count"],
            "familyScores": family_scores,
            "safety": bool(row["has_safety"]),
            "safetyCategories": safety.get("categories", []) if safety else [],
            "humanStatus": row["human_status"],
            "sampleType": row["sample_type"],
            "groundTruth": row["ground_truth"],
        }

    def get_review(self, review_id: str) -> dict | None:
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT r.*, a.* FROM reviews r JOIN analyses a ON a.review_id = r.id
                WHERE r.id = ?
                """,
                (review_id,),
            ).fetchone()
            if row is None:
                return None
            events = connection.execute(
                "SELECT * FROM events WHERE review_id = ? ORDER BY at DESC LIMIT 20",
                (review_id,),
            ).fetchall()
        return {
            "review": {
                "id": row["id"],
                "itemId": row["item_id"],
                "itemName": row["item_name"],
                "itemCategory": row["item_category"],
                "reviewerId": row["reviewer_id"],
                "reviewerName": row["reviewer_name"],
                "rating": row["rating"],
                "title": row["title"],
                "text": row["text"],
                "submittedAt": row["submitted_at"],
                "verifiedPurchase": bool(row["verified_purchase"]),
                "reviewerRelationship": row["reviewer_relationship"],
                "media": json.loads(row["media_json"]) if row["media_json"] else [],
                "context": json.loads(row["context_json"]) if row["context_json"] else None,
                "metadata": json.loads(row["metadata_json"]) if row["metadata_json"] else None,
                "sampleType": row["sample_type"],
                "expectedCodes": json.loads(row["expected_codes_json"]) if row["expected_codes_json"] else [],
                "groundTruth": row["ground_truth"],
                "split": row["split"],
            },
            "analysis": {
                "reviewId": row["review_id"],
                "score": row["score"],
                "band": row["band"],
                "decision": row["decision"],
                "confidence": row["confidence"],
                "dataCompleteness": row["data_completeness"],
                "modelScore": row["model_score"],
                "modelVersion": row["model_version"],
                "policyVersion": row["policy_version"],
                "signals": json.loads(row["signals_json"] or "[]"),
                "reasons": json.loads(row["reasons_json"] or "[]"),
                "familyScores": json.loads(row["family_scores_json"] or "{}"),
                "familyDetails": json.loads(row["family_details_json"] or "{}"),
                "safety": json.loads(row["safety_json"]) if row["safety_json"] else None,
                "provisional": bool(row["provisional"]),
                "timings": json.loads(row["timings_json"] or "{}"),
                "features": json.loads(row["features_json"] or "{}"),
            },
            "state": {
                "humanStatus": row["human_status"],
                "humanNote": row["human_note"],
                "humanActor": row["human_actor"],
                "humanAt": row["human_at"],
            },
            "events": [dict(event) for event in events],
        }

    def summary(self) -> dict:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT a.score, a.band, a.decision, a.confidence, a.human_status, a.has_safety,
                       a.reasons_json, a.family_scores_json, a.signal_count, a.reason_count,
                       r.submitted_at, r.sample_type, r.ground_truth, r.item_name, r.reviewer_name,
                       r.rating, r.text, r.id
                FROM analyses a JOIN reviews r ON r.id = a.review_id
                """
            ).fetchall()
            recent_rows = connection.execute(
                """
                SELECT r.*, a.score, a.band, a.decision, a.confidence, a.human_status,
                       a.top_reason_code, a.reason_count, a.signal_count, a.has_safety, a.safety_json,
                       a.family_scores_json
                FROM reviews r JOIN analyses a ON a.review_id = r.id
                ORDER BY r.submitted_at DESC LIMIT 8
                """
            ).fetchall()
            events = connection.execute(
                "SELECT e.*, r.reviewer_name, r.item_name FROM events e LEFT JOIN reviews r ON r.id = e.review_id ORDER BY e.at DESC LIMIT 10"
            ).fetchall()

        total = len(rows)
        flagged = sum(1 for row in rows if row["score"] >= 0.55)
        escalated = sum(1 for row in rows if row["decision"] == "escalate")
        safety = sum(1 for row in rows if row["has_safety"])
        pending = sum(1 for row in rows if row["human_status"] == "pending")
        cleared = sum(1 for row in rows if row["human_status"] == "approved")
        removed = sum(1 for row in rows if row["human_status"] == "removed")
        average = sum(row["score"] for row in rows) / max(1, total)

        bands = Counter(row["band"] for row in rows)
        decisions = Counter(row["decision"] for row in rows)
        statuses = Counter(row["human_status"] for row in rows)
        types = Counter(row["sample_type"] for row in rows)

        reason_counts: Counter[str] = Counter()
        reason_contributions: defaultdict[str, float] = defaultdict(float)
        reason_family: dict[str, str] = {}
        for row in rows:
            for reason in json.loads(row["reasons_json"] or "[]"):
                reason_counts[reason["code"]] += 1
                reason_contributions[reason["code"]] += reason.get("contribution", 0)
                reason_family.setdefault(reason["code"], reason.get("family", "content"))
        top_reasons = [
            {
                "code": code,
                "count": count,
                "family": reason_family.get(code, "content"),
                "totalContribution": round(reason_contributions[code], 2),
            }
            for code, count in reason_counts.most_common(8)
        ]

        family_totals: defaultdict[str, dict] = defaultdict(lambda: {"signals": 0, "score": 0.0, "reviews": 0})
        for row in rows:
            scores = json.loads(row["family_scores_json"] or "{}")
            for family, value in scores.items():
                if value > 0:
                    family_totals[family]["reviews"] += 1
                family_totals[family]["score"] += value
        families = {
            family: {
                "reviews": data["reviews"],
                "averageScore": round(data["score"] / max(1, total), 4),
            }
            for family, data in family_totals.items()
        }

        dates = sorted({row["submitted_at"][:10] for row in rows})
        end_date = _parse_iso(dates[-1] if dates else None).date()
        trend_days = []
        for offset in range(13, -1, -1):
            day = end_date - timedelta(days=offset)
            day_rows = [row for row in rows if row["submitted_at"][:10] == day.isoformat()]
            trend_days.append(
                {
                    "date": day.isoformat(),
                    "total": len(day_rows),
                    "flagged": sum(1 for row in day_rows if row["score"] >= 0.55),
                    "safety": sum(1 for row in day_rows if row["has_safety"]),
                }
            )

        last_week = trend_days[-7:]
        previous_week = trend_days[:7]
        last_total = sum(day["total"] for day in last_week)
        previous_total = sum(day["total"] for day in previous_week)
        last_flagged = sum(day["flagged"] for day in last_week)
        previous_flagged = sum(day["flagged"] for day in previous_week)

        return {
            "totals": {
                "reviews": total,
                "flagged": flagged,
                "flaggedRate": round(flagged / max(1, total), 4),
                "escalated": escalated,
                "safety": safety,
                "pending": pending,
                "cleared": cleared,
                "removed": removed,
                "averageScore": round(average, 4),
                "cleanRate": round(1 - flagged / max(1, total), 4),
                "last7Days": last_total,
                "previous7Days": previous_total,
                "flaggedLast7Days": last_flagged,
                "flaggedPrevious7Days": previous_flagged,
            },
            "bands": {band: bands.get(band, 0) for band in ("low", "medium", "high", "critical")},
            "decisions": {decision: decisions.get(decision, 0) for decision in ("allow", "label", "downrank", "hold", "escalate", "remove")},
            "statuses": {status: statuses.get(status, 0) for status in ("pending", "approved", "escalated", "removed")},
            "families": families,
            "topReasons": top_reasons,
            "trend": trend_days,
            "typeCoverage": [{"type": type_id, "count": types.get(type_id, 0)} for type_id in ALL_TYPES],
            "recent": [self._card(row) for row in recent_rows],
            "activity": [
                {
                    "at": event["at"],
                    "kind": event["kind"],
                    "reviewId": event["review_id"],
                    "actor": event["actor"],
                    "detail": event["detail"],
                    "reviewerName": event["reviewer_name"],
                    "itemName": event["item_name"],
                }
                for event in events
            ],
        }

    def type_coverage(self) -> list[dict]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT r.sample_type AS type, COUNT(*) AS count,
                       AVG(a.score) AS average_score,
                       SUM(CASE WHEN a.human_status = 'pending' THEN 1 ELSE 0 END) AS pending
                FROM reviews r JOIN analyses a ON a.review_id = r.id
                GROUP BY r.sample_type
                """
            ).fetchall()
        counts = {row["type"]: row for row in rows}
        result = []
        for type_id in ALL_TYPES:
            meta = TYPE_CATALOG[type_id]
            row = counts.get(type_id)
            result.append(
                {
                    "type": type_id,
                    "label": meta["label"],
                    "description": meta["description"],
                    "groundTruth": meta["ground_truth"],
                    "family": meta["family"],
                    "strength": meta["strength"],
                    "expectedCodes": meta["expected_codes"],
                    "count": row["count"] if row else 0,
                    "averageScore": round(row["average_score"], 4) if row else 0,
                    "pending": row["pending"] if row else 0,
                }
            )
        return result

    def dataset_stats(self) -> dict:
        with self.connection() as connection:
            total = connection.execute("SELECT COUNT(*) AS count FROM reviews").fetchone()["count"]
            by_truth = connection.execute(
                "SELECT ground_truth, COUNT(*) AS count FROM reviews GROUP BY ground_truth"
            ).fetchall()
            by_split = connection.execute(
                "SELECT split, COUNT(*) AS count FROM reviews GROUP BY split"
            ).fetchall()
            seeded = connection.execute("SELECT value FROM meta WHERE key = 'seeded_at'").fetchone()
        truth = {row["ground_truth"] or "unknown": row["count"] for row in by_truth}
        return {
            "total": total,
            "attacks": truth.get("attack", 0),
            "clean": truth.get("clean", 0),
            "attackRate": round(truth.get("attack", 0) / max(1, total), 4),
            "splits": {row["split"] or "unknown": row["count"] for row in by_split},
            "seededAt": seeded["value"] if seeded else None,
        }

    def update_status(self, review_id: str, status: str, note: str | None, actor: str | None) -> dict | None:
        if status not in ALLOWED_STATUSES:
            raise ValueError(f"status must be one of {sorted(ALLOWED_STATUSES)}")
        with self.connection() as connection:
            row = connection.execute("SELECT review_id FROM analyses WHERE review_id = ?", (review_id,)).fetchone()
            if row is None:
                return None
            at = _now()
            connection.execute(
                "UPDATE analyses SET human_status = ?, human_note = ?, human_actor = ?, human_at = ? WHERE review_id = ?",
                (status, note, actor or "console.user", at, review_id),
            )
            connection.execute(
                "INSERT INTO events (at, kind, review_id, actor, detail) VALUES (?, ?, ?, ?, ?)",
                (at, f"review.{status}", review_id, actor or "console.user", note or ""),
            )
        return self.get_review(review_id)
