"""
Certificate status, based on how much of its LIFETIME is left.

Why lifetime-based instead of "days left"?
  Our real certs live 24 hours, the synthetic ones 90 days. A rule like
  "warn at 30 days left" would flag every 24h cert as urgent from the moment
  it is issued. Comparing time left with the cert's TOTAL lifetime works for
  any length: ACME clients renew at about 2/3 of the lifetime, so once less
  than 1/3 (33%) is left the cert is overdue for renewal (warning), and with
  less than 10% left an outage is close (critical).

  expired   now >= not_after
  critical  less than 10% of the lifetime remains
  warning   less than 33% of the lifetime remains
  ok        otherwise

The SAME rule exists in SQL as cert_status() in db/schema.sql, because the
API filters and groups by status inside Postgres. tests/test_status_sql.py
proves the two give the same answer at every boundary. If you change one,
change both.

The comparisons multiply by whole numbers (remaining * 10 < lifetime) instead
of using 0.10 * lifetime, so there is no floating-point rounding: Python and
Postgres get exactly the same result at the boundary.
"""
from datetime import datetime, timezone

STATUSES = ("ok", "warning", "critical", "expired")


def classify(not_before: datetime, not_after: datetime, now: datetime | None = None) -> str:
    """Return 'ok', 'warning', 'critical' or 'expired'. `now` can be injected for tests."""
    if now is None:
        now = datetime.now(timezone.utc)
    # Naive datetimes (no timezone) are ambiguous: is 14:00 Chicago or UTC?
    # Refuse them instead of guessing.
    for value in (not_before, not_after, now):
        if value.tzinfo is None:
            raise ValueError("datetimes must be timezone-aware (UTC)")

    if now >= not_after:
        return "expired"
    remaining = not_after - now
    lifetime = not_after - not_before
    if remaining * 100 < lifetime * 10:      # less than 10% left
        return "critical"
    if remaining * 100 < lifetime * 33:      # less than 33% left
        return "warning"
    return "ok"
