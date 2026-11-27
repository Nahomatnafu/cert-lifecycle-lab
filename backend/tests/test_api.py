"""API tests with FastAPI's TestClient (calls the app in-process, no server).

DB-backed tests read the real lab inventory and are skipped if it's down.
The /scan tests never use the real key: monkeypatch sets a fake one for the
duration of a single test, then restores the environment.
None of these tests runs a real scan (that would write observations).
"""
import pytest

TEST_KEY = "test-key-not-the-real-one"


# ----- /health -----

def test_health(db_available, client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "db": "ok"}     # nothing else, e.g. no host names


# ----- /certificates -----

def test_certificates_default_page(db_available, client):
    r = client.get("/certificates")
    assert r.status_code == 200
    body = r.json()
    assert body["limit"] == 50 and body["offset"] == 0
    assert len(body["items"]) <= 50
    assert body["total"] >= len(body["items"])


def test_certificates_pagination_does_not_overlap(db_available, client):
    page1 = client.get("/certificates?limit=5&offset=0").json()["items"]
    page2 = client.get("/certificates?limit=5&offset=5").json()["items"]
    assert len(page1) == 5 and len(page2) == 5
    assert not {c["id"] for c in page1} & {c["id"] for c in page2}


def test_limit_cap(db_available, client):
    assert client.get("/certificates?limit=100").status_code == 200
    assert client.get("/certificates?limit=101").status_code == 422
    assert client.get("/certificates?limit=0").status_code == 422


def test_invalid_status_is_422(db_available, client):
    assert client.get("/certificates?status=bogus").status_code == 422


def test_status_filter(db_available, client):
    r = client.get("/certificates?status=expired&limit=10")
    assert r.status_code == 200
    assert all(c["status"] == "expired" for c in r.json()["items"])


def test_team_filter(db_available, client):
    items = client.get("/certificates?team=payments&limit=10").json()["items"]
    assert items and all(c["team"] == "payments" for c in items)


def test_sql_injection_attempt_is_just_a_string(db_available, client):
    # The value goes in as a parameter, so it simply matches no team.
    r = client.get("/certificates", params={"team": "x' OR '1'='1"})
    assert r.status_code == 200 and r.json()["total"] == 0


# ----- /certificates/{id} -----

def test_unknown_id_is_404(db_available, client):
    r = client.get("/certificates/999999")
    assert r.status_code == 404
    assert r.json() == {"detail": "certificate not found"}


def test_certificate_detail_has_events(db_available, client):
    first = client.get("/certificates?team=payments&limit=1").json()["items"][0]
    r = client.get(f"/certificates/{first['id']}")
    assert r.status_code == 200
    detail = r.json()
    assert detail["id"] == first["id"]
    assert detail["status"] == first["status"]         # Python and SQL agree
    times = [e["occurred_at"] for e in detail["events"]]
    assert times == sorted(times, reverse=True)        # newest first


# ----- /certificates/expiring -----

def test_expiring_validates_days(db_available, client):
    assert client.get("/certificates/expiring?days=0").status_code == 422
    assert client.get("/certificates/expiring?days=366").status_code == 422


def test_expiring_excludes_expired(db_available, client):
    r = client.get("/certificates/expiring?days=7")
    assert r.status_code == 200
    assert all(c["status"] != "expired" for c in r.json())


# ----- /analytics/summary -----

def test_summary_counts_add_up(db_available, client):
    body = client.get("/analytics/summary").json()
    assert set(body["by_status"]) == {"ok", "warning", "critical", "expired"}
    assert sum(body["by_status"].values()) == sum(t["count"] for t in body["by_team"])


# ----- POST /scan (no DB needed: these are refused before any connection) -----

def test_scan_without_key_is_401(client, monkeypatch):
    monkeypatch.setenv("API_KEY", TEST_KEY)
    r = client.post("/scan")
    assert r.status_code == 401
    assert r.json() == {"detail": "invalid or missing API key"}


def test_scan_with_wrong_key_is_401(client, monkeypatch):
    monkeypatch.setenv("API_KEY", TEST_KEY)
    r = client.post("/scan", headers={"X-API-Key": "wrong"})
    assert r.status_code == 401
    assert r.json() == {"detail": "invalid or missing API key"}   # same message: no hints


def test_scan_with_non_ascii_key_is_401_not_500(client, monkeypatch):
    monkeypatch.setenv("API_KEY", TEST_KEY)
    r = client.post("/scan", headers={"X-API-Key": "clé".encode("latin-1")})   # raw bytes, as a real client could send
    assert r.status_code == 401


def test_scan_fails_closed_without_server_key(client, monkeypatch):
    monkeypatch.setenv("API_KEY", "")        # unset/empty on the server
    r = client.post("/scan", headers={"X-API-Key": ""})
    assert r.status_code == 503              # refused even with an "empty" key


def test_scan_ignores_hostname_in_request(client, monkeypatch):
    # There is no way to pass a host: the endpoint takes no body or query.
    # A wrong key is refused before anything else is looked at.
    monkeypatch.setenv("API_KEY", TEST_KEY)
    r = client.post("/scan?host=evil.example", json={"host": "evil.example"},
                    headers={"X-API-Key": "wrong"})
    assert r.status_code == 401
