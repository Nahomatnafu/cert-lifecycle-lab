-- Cert Lab inventory schema
-- Stores PUBLIC certificate details only. Never private keys.

-- An app a team runs
CREATE TABLE IF NOT EXISTS services (
  id          SERIAL PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE,
  team        TEXT NOT NULL,
  environment TEXT NOT NULL CHECK (environment IN ('dev','staging','prod'))
);

-- Where a service can be reached (hostname + port)
CREATE TABLE IF NOT EXISTS endpoints (
  id         SERIAL PRIMARY KEY,
  service_id INT  NOT NULL REFERENCES services(id),
  hostname   TEXT NOT NULL,
  port       INT  NOT NULL DEFAULT 443,
  UNIQUE (hostname, port)
);

-- Each unique certificate, stored once
CREATE TABLE IF NOT EXISTS certificates (
  id                 SERIAL PRIMARY KEY,
  common_name        TEXT NOT NULL,
  sans               TEXT[],
  issuer             TEXT NOT NULL,
  serial_number      TEXT NOT NULL,
  fingerprint_sha256 TEXT NOT NULL UNIQUE,
  key_type           TEXT,
  not_before         TIMESTAMPTZ NOT NULL,
  not_after          TIMESTAMPTZ NOT NULL,
  is_synthetic       BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE INDEX IF NOT EXISTS idx_certs_not_after ON certificates (not_after);

-- What the CA issued for an endpoint (used in Step 5)
CREATE TABLE IF NOT EXISTS issuances (
  id             SERIAL PRIMARY KEY,
  endpoint_id    INT NOT NULL REFERENCES endpoints(id),
  certificate_id INT NOT NULL REFERENCES certificates(id),
  issued_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  method         TEXT NOT NULL CHECK (method IN ('acme','manual','synthetic'))
);
CREATE INDEX IF NOT EXISTS idx_issuances_endpoint ON issuances (endpoint_id, issued_at DESC);

-- What an endpoint actually served when scanned
CREATE TABLE IF NOT EXISTS observations (
  id             SERIAL PRIMARY KEY,
  endpoint_id    INT NOT NULL REFERENCES endpoints(id),
  certificate_id INT REFERENCES certificates(id),   -- empty (NULL) if the scan failed
  observed_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  scan_ok        BOOLEAN NOT NULL,
  error          TEXT
);
CREATE INDEX IF NOT EXISTS idx_observations_endpoint ON observations (endpoint_id, observed_at DESC);

-- History log of what happened to each certificate (used in Steps 5-6)
CREATE TABLE IF NOT EXISTS lifecycle_events (
  id             SERIAL PRIMARY KEY,
  endpoint_id    INT REFERENCES endpoints(id),
  certificate_id INT REFERENCES certificates(id),
  event          TEXT NOT NULL CHECK (event IN ('issued','deployed','renewed','renew_failed','revoked')),
  occurred_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  details        TEXT
);

-- Step 4: certificate status (ok / warning / critical / expired).
-- Mirrors backend/app/status.py EXACTLY (same rule, same whole-number math);
-- backend/tests/test_status_sql.py proves they agree at every boundary.
-- `now` is a parameter, not NOW(), so the API and tests control the clock.
-- IMMUTABLE: same inputs always give the same output.
CREATE OR REPLACE FUNCTION cert_status(nb TIMESTAMPTZ, na TIMESTAMPTZ, now TIMESTAMPTZ)
RETURNS TEXT LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE
    WHEN now >= na                          THEN 'expired'
    WHEN (na - now) * 100 < (na - nb) * 10  THEN 'critical'   -- under 10% of lifetime left
    WHEN (na - now) * 100 < (na - nb) * 33  THEN 'warning'    -- under 33% left
    ELSE 'ok'
  END
$$;
