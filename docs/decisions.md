# Decisions

Why each choice was made. Updated as the lab grows.

## Step 1: Database setup
- **Postgres in Docker Compose, pinned to version 17:** runs the same on any machine; one command starts the lab; a pinned version won't break when a new release ships.
- **Port bound to 127.0.0.1:** the database is reachable only from this laptop, not from the network.
- **Secrets in `.env` (git-ignored), template in `.env.example`:** no credentials in the repo or its history.
- **Named volume (`pgdata`):** data survives container restarts and rebuilds; only `docker compose down -v` wipes it.
- **Healthcheck with `pg_isready`:** "running" isn't the same as "ready"; later services will wait for "healthy."

## Step 2: Private CA (step-ca)
- **Root + intermediate CA:** the root only signs the intermediate; the intermediate signs everyday certs. A compromised intermediate can be revoked and replaced (and its certs re-issued) without replacing the root. (Lab limitation: the root key lives in the same container. In production it would be offline or in an HSM.)
- **CA files in a named volume, not the repo folder:** private keys can't be committed by accident.
- **ACME provisioner enabled at setup:** ready for automated issuance and renewal in Step 5 without rebuilding the CA.
- **Image pinned to an exact version** after the first pull, so the lab is reproducible.