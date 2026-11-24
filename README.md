# Certificate Lifecycle Lab

A local lab for learning certificate lifecycle management (CLM): a private CA issues certificates, automation deploys and renews them, and a scanner tracks what's actually being served in PostgreSQL.

**Status:** in progress (Step 1: database running in Docker Compose).

## Run it
1. Copy `.env.example` to `.env` and set a password.
2. `docker compose up -d`
3. `docker compose ps` → wait for `(healthy)`

All data in this lab is local. Synthetic data will be clearly labeled.