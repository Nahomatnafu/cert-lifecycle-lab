"""Pure unit tests for app/status.py: no database, a fixed `now`.

Every test uses a 100-hour certificate, so 10% of the lifetime is exactly
10 hours and 33% is exactly 33 hours: the boundaries are easy to read.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.status import classify

NOT_BEFORE = datetime(2026, 1, 1, tzinfo=timezone.utc)
LIFETIME = timedelta(hours=100)
NOT_AFTER = NOT_BEFORE + LIFETIME
SECOND = timedelta(seconds=1)


def status_with_left(remaining: timedelta) -> str:
    """Status when `remaining` time is left before NOT_AFTER."""
    return classify(NOT_BEFORE, NOT_AFTER, now=NOT_AFTER - remaining)


# (time left, expected status). Each boundary is tested on both sides.
CASES = [
    (LIFETIME,                        "ok"),        # just issued
    (timedelta(hours=33) + SECOND,    "ok"),        # just over 33% left
    (timedelta(hours=33),             "ok"),        # exactly 33%: not LESS than 33%
    (timedelta(hours=33) - SECOND,    "warning"),   # just under 33%
    (timedelta(hours=10) + SECOND,    "warning"),   # just over 10%
    (timedelta(hours=10),             "warning"),   # exactly 10%: not LESS than 10%
    (timedelta(hours=10) - SECOND,    "critical"),  # just under 10%
    (SECOND,                          "critical"),  # 1 second before not_after
    (timedelta(0),                    "expired"),   # exactly at not_after
    (-SECOND,                         "expired"),   # 1 second after
    (-timedelta(days=30),             "expired"),   # long expired
]


@pytest.mark.parametrize("remaining, expected", CASES, ids=[f"{r} left->{e}" for r, e in CASES])
def test_boundaries(remaining, expected):
    assert status_with_left(remaining) == expected


def test_24h_cert_is_ok_right_after_issuance():
    # The reason for lifetime-based status: a fresh 24h cert must be "ok",
    # even though it has far less than 30 days left.
    nb = datetime(2026, 11, 26, 20, 3, 41, tzinfo=timezone.utc)
    na = nb + timedelta(hours=24)
    assert classify(nb, na, now=nb + timedelta(minutes=5)) == "ok"
    assert classify(nb, na, now=nb + timedelta(hours=17)) == "warning"   # past 2/3: renew now
    assert classify(nb, na, now=nb + timedelta(hours=22)) == "critical"


def test_naive_datetimes_are_rejected():
    naive = datetime(2026, 1, 1)
    with pytest.raises(ValueError):
        classify(naive, naive + LIFETIME, now=naive)


def test_default_now_is_current_time():
    # Without `now`, a cert that expired in 2020 is expired today.
    old = datetime(2020, 1, 1, tzinfo=timezone.utc)
    assert classify(old, old + LIFETIME) == "expired"
