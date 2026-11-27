# Certificate Lifecycle Lab

A local lab for learning certificate lifecycle management (CLM): a private CA issues certificates, automation deploys and renews them, and a scanner tracks what's actually being served in PostgreSQL.

**Status:** in progress. Steps 1–5 done: Postgres, private CA (step-ca), nginx over HTTPS, inventory + scanner, FastAPI inventory API with tests, ACME issuance + renewal (http-01). Walkthrough: [docs/walkthrough-steps-4-5.md](docs/walkthrough-steps-4-5.md).

## Run it
1. Copy `.env.example` to `.env` and set the passwords; generate `API_KEY` with `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`.
2. `docker compose up -d`
3. `docker compose ps` → wait for `(healthy)`
4. Inventory API: `docker compose up -d --build api`, then open http://127.0.0.1:8000/docs
5. Scan the allowlisted hosts: `docker compose run --rm scanner`
6. Tests (from the project folder, DB running): `.venv/bin/pip install -r backend/requirements.txt`, then `cd backend && ../.venv/bin/python -m pytest -v`
7. ACME certificate for `web.lab.local` (issue the first time, renew after): `scripts/acme_cert.sh issue` / `scripts/acme_cert.sh renew`. It gets the cert from step-ca via http-01, reloads nginx, scans, and records the issuance.
8. Check it: `curl --cacert pki/root_ca.crt --resolve web.lab.local:8443:127.0.0.1 https://web.lab.local:8443`

All data in this lab is local. Synthetic data will be clearly labeled.