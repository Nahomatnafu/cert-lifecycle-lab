"""CORS (Step 7): the dashboard origins may GET; nothing else is allowed.

Preflight = the OPTIONS request a browser sends first to ask "may I?".
These tests need no database: the CORS middleware answers preflights itself.
"""
import pytest

DASHBOARD = "http://localhost:3000"


@pytest.mark.parametrize("origin", ["http://127.0.0.1:3000", "http://localhost:3000"])
def test_dashboard_origins_may_get(client, origin):
    r = client.options("/certificates", headers={
        "Origin": origin, "Access-Control-Request-Method": "GET"})
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == origin   # exact origin, not "*"


def test_other_origin_is_not_allowed(client):
    r = client.options("/certificates", headers={
        "Origin": "http://evil.example", "Access-Control-Request-Method": "GET"})
    assert r.status_code == 400
    assert "access-control-allow-origin" not in r.headers


def test_post_is_not_allowed_from_the_dashboard(client):
    # A browser page can't even ask to POST /scan (with or without a key).
    r = client.options("/scan", headers={
        "Origin": DASHBOARD, "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "x-api-key"})
    assert r.status_code == 400


def test_simple_get_carries_the_header(db_available, client):
    r = client.get("/health", headers={"Origin": DASHBOARD})
    assert r.headers["access-control-allow-origin"] == DASHBOARD


def test_cors_is_not_security(client, monkeypatch):
    # A non-browser client ignores CORS entirely; the API key is what stops it.
    monkeypatch.setenv("API_KEY", "test-key-not-the-real-one")
    r = client.post("/scan", headers={"Origin": "http://evil.example"})
    assert r.status_code == 401
