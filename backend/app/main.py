"""
Inventory API (Step 4): read-only views over the certificate inventory,
plus one protected action, POST /scan.

Run in Docker:  docker compose up -d api   ->  http://127.0.0.1:8000/docs
Run locally:    cd backend && ../.venv/bin/uvicorn app.main:app --port 8000
"""
import os
import secrets
from datetime import datetime, timezone
from typing import Iterator, Literal

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row
from pydantic import BaseModel

from app import scanner
from app.db import connect
from app.queries import QUERIES
from app.status import STATUSES, classify

app = FastAPI(
    title="Cert Lifecycle Lab API",
    description="Inventory of PUBLIC certificate metadata. No private keys are stored or served.",
    version="0.1.0",
)

# Step 7: CORS (Cross-Origin Resource Sharing) lets the dashboard's JavaScript,
# served from http://localhost:3000, read responses from this API on port 8000.
# Browsers block that by default ("same-origin policy"); these headers relax it
# for exactly two origins, GET only, no cookies or auth headers.
# CORS is NOT access control: it only tells BROWSERS what to allow. curl, scripts
# and attackers ignore it. The real controls are the 127.0.0.1-only port binding
# and the API key on POST /scan.
DASHBOARD_ORIGINS = ["http://127.0.0.1:3000", "http://localhost:3000"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=DASHBOARD_ORIGINS,   # exact matches, no "*"
    allow_methods=["GET"],             # so a browser page can't trigger POST /scan
    allow_headers=[],                  # nothing beyond the basic safe headers (no X-API-Key)
    allow_credentials=False,           # no cookies
)

# The allowed status values, as a type. FastAPI rejects anything else with 422.
Status = Literal["ok", "warning", "critical", "expired"]


# ---------- Response models (Pydantic) ----------
# These describe exactly what each endpoint returns. FastAPI checks the output
# against them and drops any extra fields, and /docs is generated from them.

class Certificate(BaseModel):
    id: int
    common_name: str
    sans: list[str] | None
    issuer: str
    serial_number: str
    fingerprint_sha256: str
    key_type: str | None
    not_before: datetime
    not_after: datetime
    is_synthetic: bool
    team: str | None          # None = no issuance recorded yet
    hostname: str | None
    port: int | None
    status: Status


class CertificatePage(BaseModel):
    total: int                # rows matching the filters, across all pages
    limit: int
    offset: int
    items: list[Certificate]


class LifecycleEvent(BaseModel):
    id: int
    event: str
    occurred_at: datetime
    details: str | None
    hostname: str | None
    port: int | None


class CertificateDetail(Certificate):
    events: list[LifecycleEvent]


class TeamStatusCount(BaseModel):
    team: str
    status: Status
    count: int


class Summary(BaseModel):
    generated_at: datetime
    by_status: dict[str, int]
    by_team: list[TeamStatusCount]


class DriftItem(BaseModel):
    endpoint_id: int
    hostname: str
    port: int
    team: str
    issued_cert_id: int       # what we last issued for this endpoint...
    issued_serial: str
    issued_at: datetime
    served_cert_id: int       # ...vs. what the latest successful scan saw
    served_serial: str
    observed_at: datetime
    served_not_after: datetime
    is_synthetic: bool


class ScanResult(BaseModel):
    host: str
    port: int
    ok: bool                  # True only if the cert was read AND verified
    serial: str | None
    verify: str               # "ok" or the reason, e.g. "certificate has expired"


# ---------- Dependencies ----------
# A dependency is a function FastAPI calls for us before the endpoint runs;
# the endpoint receives its result as a parameter ("dependency injection").

def get_conn() -> Iterator[psycopg.Connection]:
    """One DB connection per request, always closed afterwards (even on errors)."""
    try:
        conn = connect()
    except psycopg.OperationalError:
        # Don't leak hosts, users or error text from the driver.
        raise HTTPException(status_code=503, detail="database unavailable")
    try:
        conn.row_factory = dict_row      # rows come back as dicts: row["not_after"]
        yield conn                       # the endpoint runs here
    finally:
        conn.close()


def now_utc() -> datetime:
    """The single clock for a request, passed into every query as %(now)s."""
    return datetime.now(timezone.utc)


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """Allow the request only if the X-API-Key header matches API_KEY.

    Fail closed: if the server has no API_KEY configured, nobody gets in.
    secrets.compare_digest takes the same time whether the first or the last
    character differs, so an attacker can't guess the key one character at a
    time by timing responses (a timing attack). Plain == stops at the first
    difference.
    """
    expected = os.environ.get("API_KEY", "")
    if not expected:
        raise HTTPException(status_code=503, detail="scan is disabled on this server")
    supplied = x_api_key or ""
    # Compare bytes: compare_digest refuses non-ASCII str, and a client could send that.
    if not secrets.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="invalid or missing API key")


# ---------- Endpoints ----------

@app.get("/health")
def health():
    """API is up and the DB answers SELECT 1. Never reveals connection details."""
    try:
        with connect() as conn:
            conn.execute(QUERIES["health"])
    except psycopg.Error:
        return JSONResponse(status_code=503, content={"status": "degraded", "db": "unreachable"})
    return {"status": "ok", "db": "ok"}


@app.get("/certificates", response_model=CertificatePage)
def list_certificates(
    team: str | None = Query(default=None, max_length=64),
    status: Status | None = None,
    limit: int = Query(default=50, ge=1, le=100),     # > 100 is rejected with 422
    offset: int = Query(default=0, ge=0),
    conn: psycopg.Connection = Depends(get_conn),
    now: datetime = Depends(now_utc),
):
    """Paginated inventory, soonest expiry first. Filter by team and/or status."""
    params = {"team": team, "status": status, "now": now, "limit": limit, "offset": offset}
    total = conn.execute(QUERIES["count_certificates"], params).fetchone()["total"]
    items = conn.execute(QUERIES["list_certificates"], params).fetchall()
    return {"total": total, "limit": limit, "offset": offset, "items": items}


# Declared BEFORE /certificates/{cert_id}: FastAPI matches routes in order, and
# "expiring" would otherwise be tried as a cert_id (and fail as "not an int").
@app.get("/certificates/expiring", response_model=list[Certificate])
def expiring_certificates(
    days: int = Query(default=30, ge=1, le=365),
    conn: psycopg.Connection = Depends(get_conn),
    now: datetime = Depends(now_utc),
):
    """Certificates not yet expired whose not_after is within `days` days."""
    return conn.execute(QUERIES["expiring_certificates"], {"now": now, "days": days}).fetchall()


@app.get("/certificates/{cert_id}", response_model=CertificateDetail)
def get_certificate(
    cert_id: int = Path(ge=1, le=2_147_483_647),     # Postgres INT range
    conn: psycopg.Connection = Depends(get_conn),
    now: datetime = Depends(now_utc),
):
    """One certificate plus its lifecycle events (newest first)."""
    cert = conn.execute(QUERIES["get_certificate"], {"id": cert_id}).fetchone()
    if cert is None:
        raise HTTPException(status_code=404, detail="certificate not found")
    cert["status"] = classify(cert["not_before"], cert["not_after"], now)
    cert["events"] = conn.execute(QUERIES["list_events"], {"id": cert_id}).fetchall()
    return cert


@app.get("/analytics/summary", response_model=Summary)
def summary(conn: psycopg.Connection = Depends(get_conn), now: datetime = Depends(now_utc)):
    """Counts by status, and by (team, status)."""
    by_status = {s: 0 for s in STATUSES}              # show zeros too
    for row in conn.execute(QUERIES["summary_by_status"], {"now": now}):
        by_status[row["status"]] = row["count"]
    by_team = conn.execute(QUERIES["summary_by_team"], {"now": now}).fetchall()
    return {"generated_at": now, "by_status": by_status, "by_team": by_team}


@app.get("/endpoints/drift", response_model=list[DriftItem])
def endpoint_drift(conn: psycopg.Connection = Depends(get_conn)):
    """Endpoints serving a different cert than the one last issued for them.

    Empty list = every endpoint serves what we issued (as of its latest scan).
    """
    return conn.execute(QUERIES["endpoint_drift"]).fetchall()


@app.post("/scan", response_model=list[ScanResult], dependencies=[Depends(require_api_key)])
def scan():
    """Run the scanner on the ALLOWLISTED hosts only. Takes no hostname from the request.

    The key check (a route dependency) runs first, so an unauthenticated caller
    never even causes a DB connection.
    """
    try:
        with connect() as conn, conn.cursor() as cur:   # commits on success
            results = scanner.scan_all(cur)
    except psycopg.OperationalError:
        raise HTTPException(status_code=503, detail="database unavailable")
    return [{k: r[k] for k in ("host", "port", "ok", "serial", "verify")} for r in results]
