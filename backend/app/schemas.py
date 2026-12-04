"""Request/response models for the management API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class MediaIn(BaseModel):
    url: str | None = None
    sha256: str | None = None
    dhash: str | None = None
    phash: str | None = None
    width: int | None = None
    height: int | None = None
    mime: str | None = None
    exif: dict | None = None
    capturedAt: str | None = None


class ReviewIn(BaseModel):
    id: str | None = None
    itemId: str
    reviewerId: str
    rating: float
    text: str
    submittedAt: str
    title: str | None = None
    language: str | None = None
    verifiedPurchase: bool | None = None
    reviewerRelationship: Literal[
        "customer", "employee", "former_employee", "owner", "contractor", "family", "competitor", "other"
    ] | None = None
    media: list[MediaIn] | None = None
    context: dict | None = None
    metadata: dict | None = None


class AnalyzeRequest(BaseModel):
    review: ReviewIn
    context: dict | None = Field(
        default=None,
        description="AnalysisContext: reviewer, item, corpus, textMatches, mediaMatches, campaign, semantic, peer.",
    )
    policy: str | None = Field(default="balanced", description="Policy preset name.")
    now: str | None = None


class StatusUpdate(BaseModel):
    status: Literal["pending", "approved", "escalated", "removed"]
    note: str | None = None
    actor: str | None = "console.user"


class DatasetGenerateRequest(BaseModel):
    seed: int = 404
    reset: bool = True
