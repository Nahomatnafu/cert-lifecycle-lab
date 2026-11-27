"""Prove the SQL cert_status() function and app/status.py agree.

The API filters and groups by status in Postgres, but /certificates/{id}
uses Python. If the two ever disagreed, a cert could be "warning" in one
place and "ok" in another. This runs the SAME boundary cases through both.
"""
import pytest

from app.db import connect
from app.queries import QUERIES
from app.status import classify
from test_status import CASES, NOT_AFTER, NOT_BEFORE


@pytest.mark.parametrize("remaining, expected", CASES, ids=[f"{r} left->{e}" for r, e in CASES])
def test_sql_matches_python(db_available, remaining, expected):
    now = NOT_AFTER - remaining
    params = {"not_before": NOT_BEFORE, "not_after": NOT_AFTER, "now": now}
    with connect() as conn:
        sql_status = conn.execute(QUERIES["status_check"], params).fetchone()[0]
    assert sql_status == classify(NOT_BEFORE, NOT_AFTER, now) == expected
