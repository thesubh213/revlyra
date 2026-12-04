"""Backend configuration (environment driven, safe defaults for local demo)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
ARTIFACT_DIR = Path(__file__).resolve().parent / "model" / "artifacts"
DATASET_DIR = BASE_DIR / "artifacts" / "datasets"


@dataclass
class Settings:
    db_path: Path = field(
        default_factory=lambda: Path(os.environ.get("REVLYRA_BACKEND_DB", BASE_DIR / "var" / "revlyra.db"))
    )
    seed_on_start: bool = field(
        default_factory=lambda: os.environ.get("REVLYRA_BACKEND_SEED", "1") not in {"0", "false", "no"}
    )
    auto_seed_size: int = field(
        default_factory=lambda: int(os.environ.get("REVLYRA_BACKEND_DEMO_SEED", "404"))
    )
    api_prefix: str = "/api"
    title: str = "Revlyra Review Integrity API"
    version: str = "0.3.0"


settings = Settings()
