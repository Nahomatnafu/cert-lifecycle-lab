"""Drift detection (Step 6): the endpoint_drift query and GET /endpoints/drift.

The query tests build tiny scenarios INSIDE one transaction and roll it back
at the end, so nothing is left in the lab inventory. Each scenario gets its own
endpoint, and we only look at the drift rows for those endpoints.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.db import connect
from app.queries import QUERIES

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
H = timedelta(hours=1)


@pytest.fixture
def cur(db_available):
    conn = connect()
    try:
        with conn.cursor() as cur:
            yield cur
    finally:
        conn.rollback()          # undo every test row
        conn.close()


def make_endpoint(cur, name):
    cur.execute("INSERT INTO services (name, team, environment) VALUES (%s, 'test', 'dev') RETURNING id",
                (f"drift-test-{name}",))
    cur.execute("INSERT INTO endpoints (service_id, hostname, port) VALUES (%s, %s, 443) RETURNING id",
                (cur.fetchone()[0], f"{name}.drift-test.invalid"))
    return cur.fetchone()[0]


def make_cert(cur, label):
    cur.execute(
        """INSERT INTO certificates (common_name, issuer, serial_number, fingerprint_sha256,
                                     not_before, not_after, is_synthetic)
           VALUES (%s, 'test', %s, %s, %s, %s, TRUE) RETURNING id""",
        (label, label, f"drift-test-{label}", T0, T0 + 24 * H))
    return cur.fetchone()[0]


def issue(cur, endpoint_id, cert_id, at):
    cur.execute("INSERT INTO issuances (endpoint_id, certificate_id, issued_at, method) "
                "VALUES (%s, %s, %s, 'synthetic')", (endpoint_id, cert_id, at))


def observe(cur, endpoint_id, cert_id, at, ok=True):
    cur.execute("INSERT INTO observations (endpoint_id, certificate_id, observed_at, scan_ok) "
                "VALUES (%s, %s, %s, %s)", (endpoint_id, cert_id, at, ok))


def drifting(cur, endpoint_ids):
    cur.execute(QUERIES["endpoint_drift"])
    cols = [d.name for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    return {r["endpoint_id"]: r for r in rows if r["endpoint_id"] in endpoint_ids}


def test_renewed_but_not_deployed_is_drift(cur):
    ep = make_endpoint(cur, "notdeployed")
    old, new = make_cert(cur, "nd-old"), make_cert(cur, "nd-new")
    issue(cur, ep, old, T0)
    issue(cur, ep, new, T0 + 16 * H)          # renewed...
    observe(cur, ep, old, T0 + 17 * H)        # ...but the server still serves the old one
    rows = drifting(cur, {ep})
    assert ep in rows
    assert rows[ep]["issued_cert_id"] == new and rows[ep]["served_cert_id"] == old


def test_fresh_renewal_not_yet_scanned_is_not_drift(cur):
    ep = make_endpoint(cur, "fresh")
    old, new = make_cert(cur, "fr-old"), make_cert(cur, "fr-new")
    issue(cur, ep, old, T0)
    observe(cur, ep, old, T0 + 15 * H)        # last scan BEFORE the renewal
    issue(cur, ep, new, T0 + 16 * H)
    assert drifting(cur, {ep}) == {}


def test_serving_what_was_issued_is_not_drift(cur):
    ep = make_endpoint(cur, "match")
    c = make_cert(cur, "m-1")
    issue(cur, ep, c, T0)
    observe(cur, ep, c, T0 + H)
    assert drifting(cur, {ep}) == {}


def test_failed_scans_are_ignored(cur):
    # Newest scan failed (no cert); the newest SUCCESSFUL one decides.
    ep = make_endpoint(cur, "failedscan")
    old, new = make_cert(cur, "fs-old"), make_cert(cur, "fs-new")
    issue(cur, ep, old, T0)
    issue(cur, ep, new, T0 + 16 * H)
    observe(cur, ep, old, T0 + 17 * H)               # old cert still served
    observe(cur, ep, None, T0 + 18 * H, ok=False)    # then a failed scan
    assert ep in drifting(cur, {ep})


def test_deploying_fixes_drift(cur):
    ep = make_endpoint(cur, "fixed")
    old, new = make_cert(cur, "fx-old"), make_cert(cur, "fx-new")
    issue(cur, ep, old, T0)
    issue(cur, ep, new, T0 + 16 * H)
    observe(cur, ep, old, T0 + 17 * H)
    assert ep in drifting(cur, {ep})
    observe(cur, ep, new, T0 + 18 * H)               # deployed + rescanned
    assert drifting(cur, {ep}) == {}


def test_drift_endpoint_shape(db_available, client):
    r = client.get("/endpoints/drift")
    assert r.status_code == 200
    for item in r.json():
        assert item["issued_cert_id"] != item["served_cert_id"]
        assert item["observed_at"] > item["issued_at"]
