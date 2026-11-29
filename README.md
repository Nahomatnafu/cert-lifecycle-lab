# Certificate Lifecycle Lab

A local, laptop-sized certificate lifecycle management (CLM) lab: a private CA (step-ca) issues short-lived certificates over ACME, Ansible deploys them to nginx, and a scanner records what is actually served in a PostgreSQL inventory.
A FastAPI service and a read-only Next.js dashboard report expiry, drift (issued ≠ served) and failed renewals; a separate SoftHSM2 lab shows non-extractable key handling.

## Lifecycle flow

```
 issue ──────────▶ deploy ─────────────▶ serve ─────────▶ scan ─────────────▶ renew ──────────▶ verify
 step-ca (ACME     Ansible copies        nginx :8443      scanner reads the   acme_cert.sh      served serial ==
 http-01, 24h      key 0600 + cert,      (127.0.0.1)      served cert into    renew repeats     issued serial?
 leaf certs)       nginx -t && reload                     Postgres            the loop daily    else DRIFT

 scripts/acme_cert.sh renew
 ├─① step-cli ──order──▶ step-ca ──http-01──▶ nginx :80 (internal)   fail? → record 'renew_failed', old cert keeps serving
 ├─② checks: chain → our root, key matches cert
 ├─③ ansible deploy_cert.yml → pki/live/ (mounted into nginx) → handler: nginx -t → reload (no change → no reload)
 ├─④ openssl s_client: served serial == new serial?   (no → "DRIFT", stop)
 ├─⑤ scanner        → Postgres.observations              (what is SERVED)
 └─⑥ record_issuance → Postgres.issuances + lifecycle_events (what was ISSUED)
                          │
                 FastAPI :8000 ── GET /certificates, /analytics/summary, /endpoints/drift; POST /scan (API key)
                          │  CORS: dashboard origin (:3000) only, GET only
                 Next.js dashboard :3000 (read-only)

 Separate: hsm-lab/run.sh ── SoftHSM2 token: key signs, openssl verifies, private-key export refused
```

## What's real vs simulated

| Real | Simulated |
|---|---|
| **1 live endpoint**, `web.lab.local:8443`, served by nginx with a real 24h cert from step-ca via ACME http-01, renewed and scanned for real | **922 synthetic certificates** across 144 services, seeded for volume and expiry spread, every row flagged `is_synthetic = TRUE` |
| A real private CA (root + intermediate) running step-ca 0.30.2 | Not a public CA. The root is trusted only by passing `--cacert pki/root_ca.crt` |
| Real PKCS#11 calls: key generated in a token, signs, `CKR_KEY_UNEXTRACTABLE` on export | **SoftHSM2 is a software token**, not a FIPS 140 hardware HSM. It's a standalone lab and step-ca's keys are *not* stored in it |

## Run it

Prerequisites (WSL Ubuntu): Docker Desktop with WSL integration, `openssl`, `python3`, Ansible (`sudo apt install -y ansible`), Node 22 via nvm for the dashboard.

```bash
scripts/init_lab.sh              # from a fresh clone: creates .env with random secrets, starts the stack,
                                 # applies the schema, seeds synthetic data, issues the first ACME cert, scans. Safe to rerun.
scripts/acme_cert.sh renew       # daily: the cert lives 24h. ACME → Ansible deploy → serial check → scan → record
```

Day to day:
- Stack: `docker compose up -d --wait`; API docs at http://127.0.0.1:8000/docs
- Other renewal modes: `issue` (first cert), `issue-only` (no deploy: creates drift on purpose), `deploy` (deploys what `issue-only` staged)
- Drift: `curl -s http://127.0.0.1:8000/endpoints/drift` · Scan: `docker compose run --rm scanner`
- Check TLS: `curl --cacert pki/root_ca.crt --resolve web.lab.local:8443:127.0.0.1 https://web.lab.local:8443`
- Dashboard: `cd dashboard && npm install && npm run dev`, then http://127.0.0.1:3000 (optional: `npx next telemetry disable`)
- Tests (DB running): `.venv/bin/pip install -r backend/requirements.txt && cd backend && ../.venv/bin/python -m pytest -v`
- HSM lab: `sudo apt install -y softhsm2 opensc`, `.venv/bin/pip install -r hsm-lab/requirements.txt`, `hsm-lab/run.sh` (see [hsm-lab/notes.md](hsm-lab/notes.md))

## Status

| Step | What | Status | Docs |
|---|---|---|---|
| 1 | Postgres in Docker Compose, secrets kept out of git | ✅ | [decisions](docs/decisions.md#step-1-database-setup) |
| 2 | Private CA (step-ca), leaf cert, nginx over HTTPS, TLS tests | ✅ | [decisions](docs/decisions.md#step-2-private-ca-step-ca) · [TLS tests](docs/tls-tests.md) |
| 3 | Inventory schema, synthetic seed, scanner | ✅ | [decisions](docs/decisions.md#step-3-inventory--scanner) |
| 4 | FastAPI inventory API + status logic + tests | ✅ | [walkthrough](docs/walkthrough-steps-4-5.md) |
| 5 | ACME issuance + renewal (http-01) | ✅ | [walkthrough](docs/walkthrough-steps-4-5.md) · [run log](docs/step5-run-log.md) |
| 6 | Ansible deploy, drift detection, `renew_failed`, one-command rebuild | ✅ | [walkthrough](docs/walkthrough-steps-6-8.md#step-6-ansible-deploy-drift-renew_failed-rebuild) · [run log](docs/step6-run-log.md) |
| 7 | Read-only Next.js dashboard | ✅ | [walkthrough](docs/walkthrough-steps-6-8.md#step-7-read-only-dashboard) · [run log](docs/step7-run-log.md) |
| 8 | SoftHSM2 lab: non-extractable key signs, export refused | ✅ | [walkthrough](docs/walkthrough-steps-6-8.md#step-8-softhsm2-lab) · [run log](docs/step8-run-log.md) |

Design choices and trade-offs for every step: [docs/decisions.md](docs/decisions.md).

## Security notes

- **Loopback only.** Every published port (Postgres 5432, step-ca 9000, nginx 8443, API 8000, dashboard 3000) binds to `127.0.0.1`. nginx :80 (ACME http-01) is only reachable on the Docker network.
- **No private keys in the database or the repo.** The inventory stores public certificate details only. Keys, `.env`, `pki/`, HSM tokens and PINs are git-ignored; the full history was scanned with gitleaks before publishing. Ansible writes the live key with mode 0600 and `no_log`.
- **Secrets are generated, not committed.** `init_lab.sh` creates `.env` with random values; `.env.example` holds placeholders only.
- **`POST /scan` requires an API key** (`X-API-Key`, constant-time compare, fails closed if no key is configured). All other endpoints are read-only GETs.
- **CORS isn't security.** It only stops *browsers* on other origins from reading responses (allowed: the dashboard origin, GET only). `curl` ignores it. The real controls are the loopback binding and the API key.
- Lab scope: one host, no TLS between internal services, no auth on read endpoints, and a CA key held in a Docker volume (password-protected) rather than an HSM.

## AI use

I built this with Claude as a tutor and pair programmer, under one rule: if AI wrote it, I read it, ran it and can explain it. [docs/ai-log.md](docs/ai-log.md) records what I asked for, what I checked myself and what I fixed.
