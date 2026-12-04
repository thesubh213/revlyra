from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_TEMP_DIR = Path(tempfile.mkdtemp(prefix="revlyra-tests-"))
os.environ["REVLYRA_BACKEND_DB"] = str(_TEMP_DIR / "default.db")
os.environ["REVLYRA_BACKEND_SEED"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from app.dataset.generator import generate_presentation_corpus  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture(scope="session")
def app():
    database = _TEMP_DIR / "app.db"
    application = create_app(db_path=database, seed=False)
    cases = generate_presentation_corpus(per_type=2, seed=1234)
    application.state.store.seed_demo_data(cases=cases, reset=True, seed=1234)
    return application


@pytest.fixture(scope="session")
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def store(app):
    return app.state.store
