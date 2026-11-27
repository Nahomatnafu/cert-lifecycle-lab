# Certificate Lifecycle Lab

A local lab for learning certificate lifecycle management (CLM): a private CA issues certificates, automation deploys and renews them, and a scanner tracks what's actually being served in PostgreSQL.

**Status:** in progress. Steps 1–4 done: Postgres, private CA (step-ca), nginx over HTTPS, inventory + scanner, FastAPI inventory API with tests.

## Run it
1. Copy `.env.example` to `.env` and set a password.
2. `docker compose up -d`
3. `docker compose ps` → wait for `(healthy)`
4. Inventory API: `docker compose up -d --build api`, then open http://127.0.0.1:8000/docs
5. Scan the allowlisted hosts: `docker compose run --rm scanner`
6. Tests (from the project folder, DB running): `.venv/bin/pip install -r backend/requirements.txt`, then `cd backend && ../.venv/bin/python -m pytest -v`

All data in this lab is local. Synthetic data will be clearly labeled.