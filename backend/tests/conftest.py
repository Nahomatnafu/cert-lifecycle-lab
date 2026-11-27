"""Shared test fixtures.

DB-backed tests use the real lab database (settings from .env, host 127.0.0.1).
If it isn't reachable, those tests are SKIPPED with a clear reason instead of
failing; the pure unit tests (test_status.py) still run.
"""
import psycopg
import pytest
from fastapi.testclient import TestClient

from app.db import connect
from app.main import app


@pytest.fixture(scope="session")
def db_available():
    try:
        with connect() as conn:
            conn.execute("SELECT 1")
    except (psycopg.OperationalError, KeyError) as err:   # KeyError: no .env settings
        pytest.skip(f"lab database not reachable ({type(err).__name__}); is `docker compose up -d db` running?")


@pytest.fixture
def client():
    return TestClient(app)
