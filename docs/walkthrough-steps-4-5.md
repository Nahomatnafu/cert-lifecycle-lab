# Walkthrough: Steps 4 and 5

Plain-English tour of the inventory API (Step 4) and ACME issuance + renewal (Step 5), written so I can explain every part out loud.

---

## The big picture

Step 3 gave me an inventory: Postgres knows which certificates exist and what each endpoint actually serves. Step 4 puts an **API** (a program other programs call over HTTP to get data) in front of that inventory. Step 5 replaces the hand-issued certificate with one issued automatically over **ACME**, renews it, and proves the scanner sees the change.

```
                       Docker network (containers talk by name)
 ┌────────────────────────────────────────────────────────────────────────────┐
 │                                                                            │
 │  ① ACME client (acme service, step-cli)                                    │
 │     "I want a cert for web.lab.local"  ──── new-order ────▶  ② step-ca    │
 │                                                            (ca:9000, ACME) │
 │     writes token file ──▶ ./acme-webroot                         │         │
 │                               │                                  │         │
 │                               ▼                                  │         │
 │  ③ nginx (web.lab.local:80)  serves  /.well-known/acme-challenge/<token>   │
 │                               ▲                                  │         │
 │                               └──── http-01: CA fetches token ───┘         │
 │                                                                            │
 │     CA checks token ✔ → signs cert → client saves cert + NEW key           │
 │                               │                                            │
 │                               ▼                                            │
 │  ④ ./pki/acme-out (staging) ── checks: chain ok, key matches ──▶ ./pki     │
 │                                                                   │        │
 │  ⑤ nginx -t && nginx -s reload  ◀── cp into place (same inode) ───┘        │
 │     (web.lab.local:443 now serves the new cert)                            │
 │                               │                                            │
 │  ⑥ scanner ── reads served cert, then verifies it against root_ca.crt     │
 │                               │                                            │
 │  ⑦ Postgres: certificates, observations (served),                          │
 │              issuances + lifecycle_events (issued/renewed, deployed)       │
 │                               │                                            │
 │  ⑧ FastAPI (api:8000) ── SQL queries ──▶ JSON                              │
 │                                                                            │
 └──────────────────────────────────────────────────┬─────────────────────────┘
                                                    │ 127.0.0.1 only
                                   laptop: curl http://127.0.0.1:8000/...
                                           curl --cacert pki/root_ca.crt https://web.lab.local:8443
```

---

## Step 4: the inventory API

### `backend/app/queries.sql`: the SQL, by name
**What:** every query the API runs, each under a `-- name: something` line.
**Why:** SQL stays readable and testable in psql; Python only supplies values. No **ORM** (a library that writes SQL for you from Python classes) to learn or debug.
**Lines that matter:**
```sql
WHERE (%(team)s::text IS NULL OR s.team = %(team)s::text)
```
An optional filter: if `team` is `None`, the first half is true and the filter is off. The value is a **placeholder** (`%(team)s`): psycopg sends it separately from the SQL, so input like `x' OR '1'='1` is just a string that matches nothing. That's what prevents **SQL injection** (tricking a program into running attacker-written SQL).
```sql
LEFT JOIN LATERAL (SELECT i.endpoint_id FROM issuances i WHERE i.certificate_id = c.id
                   ORDER BY i.issued_at DESC, i.id DESC LIMIT 1) li ON TRUE
```
"For each certificate, find its latest issuance." That gives endpoint → service → team.

### `backend/app/queries.py`: the loader
**What:** reads `queries.sql` and builds a dict `{"list_certificates": "SELECT ...", ...}`.
**Lines that matter:** `if line.startswith(MARKER): name = ...` starts a new query; every other line is appended to the current one.

### `backend/app/status.py`: ok / warning / critical / expired
**What:** classifies a cert using how much of its **lifetime** (notAfter − notBefore) is left.
**Why lifetime-based:** our certs live 24 hours. "Warn at 30 days left" would flag them from birth. ACME clients renew at ~2/3 of the lifetime, so under 33% left means renewal is overdue (warning), and under 10% means an outage is close (critical).
**Lines that matter:**
```python
if now >= not_after:                      return "expired"
if remaining * 100 < lifetime * 10:       return "critical"   # < 10% left
if remaining * 100 < lifetime * 33:       return "warning"    # < 33% left
```
Whole-number multiplication instead of `0.10 * lifetime` avoids floating-point rounding, so Python and SQL agree to the microsecond. `now` is a parameter, so tests can freeze time.

### `db/schema.sql`: `cert_status()` (new function, end of file)
**What:** the same rule as a Postgres function, so the API can filter (`?status=warning`) and count by status inside the database.
**Why a function:** one SQL definition used by four queries, instead of four copies of a CASE expression.
**Guard rail:** `tests/test_status_sql.py` runs every boundary case through both versions.

### `backend/app/main.py`: the API
**What:** six endpoints built with **FastAPI** (a Python web framework). Response shapes are **Pydantic** models (classes that declare field types; Pydantic checks data against them).

| Endpoint | Does |
|---|---|
| `GET /health` | `SELECT 1`; `{"status":"ok","db":"ok"}` or 503 |
| `GET /certificates?team=&status=&limit=50&offset=0` | one page of the inventory + `total` |
| `GET /certificates/expiring?days=30` | still valid, expiring within N days |
| `GET /certificates/{id}` | one cert + its lifecycle events, newest first; 404 if missing |
| `GET /analytics/summary` | counts by status, and by team + status |
| `POST /scan` | needs `X-API-Key`; scans the allowlisted hosts |

**Lines that matter:**
```python
def get_conn():
    conn = connect()
    try:    yield conn          # the endpoint runs here
    finally: conn.close()       # always closed, even after an error
```
This is **dependency injection** (FastAPI calls `get_conn` for me and hands the result to the endpoint as a parameter). Each request gets one connection, and it's always closed.
```python
limit: int = Query(default=50, ge=1, le=100)
status: Status | None = None        # Status = Literal["ok","warning","critical","expired"]
```
**Validation** before my code runs: `limit=101` or `status=bogus` → 422 (Unprocessable Entity, "your input is invalid").
```python
if not expected: raise HTTPException(503, ...)                     # fail closed
if not secrets.compare_digest(supplied.encode(), expected.encode()):
    raise HTTPException(401, "invalid or missing API key")
```
**Fail closed** (if the security setting is missing, deny instead of allow). `compare_digest` is a **constant-time comparison** (takes the same time no matter where the strings differ), which blocks **timing attacks** (guessing a secret one character at a time by measuring how long rejections take).

Also note the route order: `/certificates/expiring` is declared **before** `/certificates/{cert_id}`, or FastAPI would try to read "expiring" as an id.

### `backend/app/scanner.py`: small refactor
The loop moved from `main()` into `scan_all(cur)`, which returns a list of results. `main()` prints the same lines as before; `POST /scan` returns the same results as JSON. The allowlist is still the only source of hosts.

### `docker-compose.yml`: the `api` service
**Lines that matter:** `"127.0.0.1:8000:8000"` (laptop only); `API_KEY: ${API_KEY:-}` (missing → empty → fail closed); explicit environment variables instead of `env_file`, so the API never sees `STEP_CA_PASSWORD` (**least privilege**: give each component only what it needs).

### `backend/tests/`
- `test_status.py`: pure unit tests. A 100-hour cert makes 10% = 10h and 33% = 33h; each boundary is tested exactly at, 1 second under and 1 second over.
- `test_status_sql.py`: the same cases through `cert_status()` in Postgres.
- `test_api.py`: **TestClient** (calls the app in-process; no server needed) against the real lab DB, skipped if the DB is down. `/scan` tests use `monkeypatch` (a pytest helper that changes an environment variable for one test, then restores it) to set a fake key.

---

## Step 5: ACME issuance + renewal

### Key terms
- **ACME** (Automatic Certificate Management Environment): the protocol where a client proves it controls a domain name and receives a certificate automatically.
- **ACME provisioner**: step-ca's name for "accept ACME requests". Ours is named `acme`; its directory (the list of ACME URLs) is `https://ca:9000/acme/acme/directory`.
- **Order**: "I'd like a cert for these names." **Authorization**: "prove you control this name." **Challenge**: the specific proof.
- **http-01**: the CA fetches `http://web.lab.local/.well-known/acme-challenge/<token>` on port 80 and checks the content.
- **Webroot**: the ACME client writes the token file into a folder an existing web server (nginx) already serves, so nginx keeps running.
- **Nonce** (number used once): every ACME request carries a fresh value from the CA, so a captured request can't be replayed.
- **CSR** (Certificate Signing Request): the public key + names, signed by the private key. Only the CSR goes to the CA; the private key never leaves the client.
- **Inode**: the filesystem's internal ID for a file. A bind mount of a single file follows the inode, not the name.

### `web/nginx.conf`: new port-80 block
```nginx
location ^~ /.well-known/acme-challenge/ { root /var/www/acme; try_files $uri =404; }
location / { return 404; }
```
Port 80 serves challenge tokens and nothing else. It isn't published to the laptop: step-ca reaches it over the Docker network through the `web.lab.local` alias.

### `docker-compose.yml`: `web` mount + `acme` service
- `web`: `./acme-webroot:/var/www/acme:ro` (nginx can read tokens, not write them).
- `acme`: `smallstep/step-cli:0.30.2` running `step ca certificate web.lab.local /out/web.crt /out/web.key --provisioner acme --webroot /webroot --ca-url https://ca:9000 --root /certs/root_ca.crt --force`. `--root` means "trust only our root CA" when talking to step-ca.

### `scripts/acme_cert.sh issue|renew`
| # | What | Why |
|---|---|---|
| 0 | Empty `pki/acme-out/`; archive the current public cert to `pki/archive/web-<serial>.crt` | No stale files get deployed; before/after comparison |
| 1 | `docker compose run --rm -T acme` | The ACME flow above |
| 2 | `openssl x509 …` shows serial/dates; `openssl verify`; key-hash vs cert-hash | Never deploy a broken chain or a mismatched key |
| 3 | `cp` into `pki/`, `chmod 600` the key, `nginx -t`, `nginx -s reload`, then `openssl s_client` to read the **served** serial | Copy in place (same inode); reload = zero downtime; confirm issued = served |
| 4 | `docker compose run --rm scanner` | Observation of what's served |
| 5 | `python -m app.record_issuance … --method acme --event issued/renewed --deployed` | issuances + lifecycle_events |

**Why reload, not restart:** `nginx -s reload` tells the master process to load the new config and cert, start new workers, and let old workers finish their open connections. A restart stops everything first, so in-flight requests are dropped. And if the new files are bad, reload keeps the old workers running; a restart would leave nothing running.

**Why copy in place:** `pki/web.crt` is bind-mounted into nginx as a single file. `cp` writes into the existing file. `mv new web.crt` would swap in a different inode, and the container would still see the old file, so nginx would keep serving the old cert after reload: silent drift.

### `backend/app/record_issuance.py`
Records what the CA **issued** (`issuances` row + `issued`/`renewed` event, and `deployed` after the reload). The scanner records what's **served**. Comparing the two is the drift check. Safe to run twice (it checks before inserting). It reads the public cert only.

---

## Run Steps 4–5 from scratch

```bash
cd ~/cert-lifecycle-lab

# Stack up (db, ca, web, api)
docker compose up -d --build
docker compose ps
#   ca, db, api ... (healthy); web ... Up; ports all 127.0.0.1:...

# API key (once): generated straight into .env, never displayed
grep -c '^API_KEY=' .env || printf 'API_KEY=%s\n' "$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')" >> .env
docker compose up -d api          # restart api so it picks up the key

# Step 4: API
curl -s http://127.0.0.1:8000/health
#   {"status":"ok","db":"ok"}
curl -s 'http://127.0.0.1:8000/certificates?limit=3' | python3 -m json.tool
#   {"total": 9xx, "limit": 3, "offset": 0, "items": [ ...soonest expiry first... ]}
curl -s http://127.0.0.1:8000/analytics/summary | python3 -m json.tool
#   {"by_status": {"ok": ..., "warning": ..., "critical": ..., "expired": ...}, "by_team": [...]}
curl -s 'http://127.0.0.1:8000/certificates/expiring?days=7' | python3 -m json.tool
curl -s -w ' %{http_code}\n' -X POST http://127.0.0.1:8000/scan
#   {"detail":"invalid or missing API key"} 401
curl -s -X POST -H "X-API-Key: $(grep '^API_KEY=' .env | cut -d= -f2-)" http://127.0.0.1:8000/scan
#   [{"host":"web.lab.local","port":443,"ok":true,"serial":"...","verify":"ok"}]
# Browser: http://127.0.0.1:8000/docs

# Step 4: tests
.venv/bin/pip install -r backend/requirements.txt
cd backend && ../.venv/bin/python -m pytest -v && cd ..
#   43 passed

# Step 5: issue, then renew
scripts/acme_cert.sh issue
#   == 1 ... Using Webroot Mode HTTP challenge to validate web.lab.local . done!
#   == 2 ... serial=..., notBefore=..., notAfter=(+24h); "key matches certificate"
#   == 3 ... nginx: configuration file ... test is successful; served serial: <new>
#   == 4 web.lab.local:443  cert #9xx  serial ...  verify: ok
#   == 5 recorded issuance (acme) + 'issued' ...; recorded 'deployed' ...
scripts/acme_cert.sh renew
#   same, with 'renewed' and a different serial
```

---

## What happens if…

**…the API key is wrong or missing?** `POST /scan` returns 401 `{"detail":"invalid or missing API key"}`, the same message for both, so an attacker learns nothing. The check runs before any DB connection. If the server has no `API_KEY` at all, it returns 503 to everyone (fail closed).

**…the cert expires?** nginx keeps serving it (nginx doesn't check dates). Every client that verifies (browsers, `curl --cacert`, other services) refuses the connection: an outage. The scanner still records the cert (read step) and logs `certificate has expired` from the verify step. The API shows it as `expired`; before that, it showed `warning` at 1/3 left and `critical` at 10% left, which was the early warning.

**…renewal works but nginx isn't reloaded?** The new cert is in `pki/web.crt` and `issuances` says "issued serial B", but nginx's workers still hold serial A in memory. The scanner observes serial A. **Issued ≠ served = drift.** Without a fix, A expires on schedule and we have an outage even though "renewal succeeded." The script guards against this by comparing the served serial to the new one before logging `deployed`; Saturday's drift check finds it from the database.

**…step-ca can't reach port 80?** (nginx down, port-80 block missing, wrong alias, token folder not shared.) The http-01 challenge fails, the order becomes invalid, and step-cli exits with an error. `set -e` stops the script at step 1, so nothing is copied and nginx keeps the current cert. The fix is to repair the path, then rerun. If it keeps failing until expiry, that becomes a `renew_failed` → outage story; alert well before 10% lifetime remains.

---

## Interview questions (short model answers)

1. **Why `secrets.compare_digest` instead of `==`?** `==` stops at the first different character, so response time leaks how much of a guess is right. `compare_digest` takes constant time, which defeats timing attacks on the API key.

2. **Why is status based on lifetime, not days left?** Lifetimes vary from 24 hours to a year. Percentages work for all of them: renew at 2/3 (33% left = warning), page someone at 10% left (critical). A fixed "30 days" would mark every 24h cert as critical at birth.

3. **How do you know the SQL status and the Python status agree?** Same whole-number formula in both, plus a test that runs every boundary (exactly at, 1 second either side of 10%, 33% and notAfter) through both and asserts equal results.

4. **Why http-01?** It proves control of the name using the web server that already exists; no DNS API needed (dns-01) and no fight over port 443 (tls-alpn-01). Trade-offs: port 80 must be reachable by the CA, it can't do wildcards, and each server proves its own name.

5. **Why reload instead of restart nginx?** Reload swaps in the new cert with zero downtime: new workers start, old ones finish their connections. A bad config is rejected and the old one keeps serving. A restart drops connections and can leave nothing running.

6. **Why doesn't the database hold private keys?** The inventory only needs public facts (serial, fingerprint, dates, issuer). Keys there would turn a read-only inventory into a target: anyone with DB read access, a backup or a log could impersonate the service. Keys stay with the service that uses them (mode 600, mounted read-only), and a new one is made on every renewal.

7. **What's the difference between "issued" and "deployed", and why track both?** Issued = the CA signed it. Deployed = the server actually serves it. Plenty of outages happen with a valid new cert sitting on disk because nobody reloaded the service. Tracking issuances and observations separately makes that drift visible.

8. **How is POST /scan protected from abuse (SSRF)?** (SSRF = server-side request forgery, tricking a server into connecting somewhere an attacker chooses.) It takes no hostname at all: hosts come only from the scanner's allowlist. It needs an API key checked in constant time, fails closed, and the API listens only on 127.0.0.1.

Bonus: **Why does the new cert lack the `localhost` SAN?** ACME must validate every name, and the CA can't validate `localhost` because inside the CA's container, localhost is the CA.
