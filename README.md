# Certificate Lifecycle Lab

A local lab for learning certificate lifecycle management (CLM): a private CA issues certificates, automation deploys and renews them, and a scanner tracks what's actually being served in PostgreSQL.

**Status:** Steps 1–8 done: Postgres, private CA (step-ca), nginx over HTTPS, inventory + scanner, FastAPI inventory API with tests, ACME issuance + renewal (http-01), Ansible deploy, drift detection, `renew_failed` handling, one-command rebuild, read-only Next.js dashboard, and a standalone SoftHSM2 lab. Walkthroughs: [Steps 4–5](docs/walkthrough-steps-4-5.md), [Steps 6–8](docs/walkthrough-steps-6-8.md). Run logs: `docs/step5-run-log.md` … `docs/step8-run-log.md`.

## Prerequisites (WSL Ubuntu)
Docker Desktop with WSL integration, `openssl`, `python3`, Ansible (`sudo apt install -y ansible`), and Node 22 for the dashboard (via nvm: `nvm install 22`; not the Windows `npm`).

## Run it
**From nothing (fresh clone):** `scripts/init_lab.sh`. It creates `.env` with random secrets, starts the stack, applies the schema, seeds synthetic data, issues the first ACME cert and scans. Safe to rerun.

**Day to day:**
1. `docker compose up -d --wait` → all services `(healthy)` / `Up`
2. API: http://127.0.0.1:8000/docs
3. Renew the cert (24h lifetime): `scripts/acme_cert.sh renew`. ACME (http-01) → Ansible deploy → serial check → scan → record.
   Other modes: `issue` (first cert), `issue-only` (no deploy: creates drift on purpose), `deploy` (deploy what `issue-only` staged).
4. Drift: `curl -s http://127.0.0.1:8000/endpoints/drift`
5. Scan: `docker compose run --rm scanner`
6. Check: `curl --cacert pki/root_ca.crt --resolve web.lab.local:8443:127.0.0.1 https://web.lab.local:8443`
7. Dashboard (read-only): `cd dashboard && npm install && npm run dev`, then open http://127.0.0.1:3000 (optional: `npx next telemetry disable` turns off Next.js's anonymous usage reporting)
8. Tests (DB running): `.venv/bin/pip install -r backend/requirements.txt`, then `cd backend && ../.venv/bin/python -m pytest -v`

## HSM lab (separate, Step 8)
`sudo apt install -y softhsm2 opensc`, then `.venv/bin/pip install -r hsm-lab/requirements.txt`, then `hsm-lab/run.sh`. A key generated inside a SoftHSM2 token signs a file; openssl verifies with the exported public key; the token refuses to export the private key. See `hsm-lab/notes.md`.

All data in this lab is local. Synthetic data will be clearly labeled.