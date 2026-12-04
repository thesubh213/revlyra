"""FastAPI application factory and uvicorn entry point."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .api.routes import router
from .config import STATIC_DIR, settings
from .store import Store


def create_app(db_path: Path | str | None = None, *, seed: bool | None = None) -> FastAPI:
    app = FastAPI(
        title=settings.title,
        version=settings.version,
        description=(
            "Review integrity management API: calibrated manipulation risk, "
            "reason codes, safety routing, dataset coverage and model evaluation."
        ),
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    store = Store(db_path or settings.db_path)
    app.state.store = store

    should_seed = settings.seed_on_start if seed is None else seed
    if should_seed and not store.is_seeded():
        store.seed_demo_data(seed=settings.auto_seed_size)

    app.include_router(router)

    if STATIC_DIR.exists():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="ui")

    return app


app = create_app()
