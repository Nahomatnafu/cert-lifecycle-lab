-- Hand-written SQL for the inventory API (Step 4).
--
-- Rules:
--   * Every value from a request is a psycopg placeholder like %(team)s.
--     psycopg sends values separately from the SQL text, so user input can
--     never change the query itself (no SQL injection). No f-strings, ever.
--   * Optional filters use the pattern (%(x)s IS NULL OR column = %(x)s):
--     pass None to switch the filter off. The ::text / ::int casts tell
--     Postgres the parameter's type when the value is NULL.
--   * Status comes from cert_status() (db/schema.sql), the SQL twin of
--     app/status.py. %(now)s is passed in by the API so every query in one
--     request uses the same clock.
--   * A certificate's team comes from its LATEST issuance:
--     certificate -> issuances -> endpoints -> services.team.
--     Certs with no issuance row have team = NULL.
--
-- Each query starts with a "-- name: <key>" line; app/queries.py splits the
-- file on those lines into a dict.


-- name: health
-- The cheapest possible round trip: proves the DB accepts queries.
SELECT 1;


-- name: count_certificates
-- Total rows matching the same filters as list_certificates (for pagination).
SELECT count(*) AS total
FROM certificates c
LEFT JOIN LATERAL (
    SELECT i.endpoint_id FROM issuances i
    WHERE i.certificate_id = c.id
    ORDER BY i.issued_at DESC, i.id DESC
    LIMIT 1
) li ON TRUE
LEFT JOIN endpoints e ON e.id = li.endpoint_id
LEFT JOIN services  s ON s.id = e.service_id
WHERE (%(team)s::text IS NULL OR s.team = %(team)s::text)
  AND (%(status)s::text IS NULL
       OR cert_status(c.not_before, c.not_after, %(now)s) = %(status)s::text);


-- name: list_certificates
-- One page of the inventory, soonest expiry first. id breaks ties so pages
-- never overlap or skip rows.
SELECT c.id, c.common_name, c.sans, c.issuer, c.serial_number,
       c.fingerprint_sha256, c.key_type, c.not_before, c.not_after,
       c.is_synthetic, s.team, e.hostname, e.port,
       cert_status(c.not_before, c.not_after, %(now)s) AS status
FROM certificates c
LEFT JOIN LATERAL (
    SELECT i.endpoint_id FROM issuances i
    WHERE i.certificate_id = c.id
    ORDER BY i.issued_at DESC, i.id DESC
    LIMIT 1
) li ON TRUE
LEFT JOIN endpoints e ON e.id = li.endpoint_id
LEFT JOIN services  s ON s.id = e.service_id
WHERE (%(team)s::text IS NULL OR s.team = %(team)s::text)
  AND (%(status)s::text IS NULL
       OR cert_status(c.not_before, c.not_after, %(now)s) = %(status)s::text)
ORDER BY c.not_after, c.id
LIMIT %(limit)s OFFSET %(offset)s;


-- name: get_certificate
-- One certificate by id. Status is computed in Python (app/status.py) for
-- this single row, so no cert_status() here.
SELECT c.id, c.common_name, c.sans, c.issuer, c.serial_number,
       c.fingerprint_sha256, c.key_type, c.not_before, c.not_after,
       c.is_synthetic, s.team, e.hostname, e.port
FROM certificates c
LEFT JOIN LATERAL (
    SELECT i.endpoint_id FROM issuances i
    WHERE i.certificate_id = c.id
    ORDER BY i.issued_at DESC, i.id DESC
    LIMIT 1
) li ON TRUE
LEFT JOIN endpoints e ON e.id = li.endpoint_id
LEFT JOIN services  s ON s.id = e.service_id
WHERE c.id = %(id)s;


-- name: list_events
-- A certificate's history log, newest first.
SELECT le.id, le.event, le.occurred_at, le.details, e.hostname, e.port
FROM lifecycle_events le
LEFT JOIN endpoints e ON e.id = le.endpoint_id
WHERE le.certificate_id = %(id)s
ORDER BY le.occurred_at DESC, le.id DESC;


-- name: expiring_certificates
-- Certs that are still valid (not_after > now) but expire within N days.
-- make_interval(days => N) turns the integer into an interval safely.
SELECT c.id, c.common_name, c.sans, c.issuer, c.serial_number,
       c.fingerprint_sha256, c.key_type, c.not_before, c.not_after,
       c.is_synthetic, s.team, e.hostname, e.port,
       cert_status(c.not_before, c.not_after, %(now)s) AS status
FROM certificates c
LEFT JOIN LATERAL (
    SELECT i.endpoint_id FROM issuances i
    WHERE i.certificate_id = c.id
    ORDER BY i.issued_at DESC, i.id DESC
    LIMIT 1
) li ON TRUE
LEFT JOIN endpoints e ON e.id = li.endpoint_id
LEFT JOIN services  s ON s.id = e.service_id
WHERE c.not_after > %(now)s
  AND c.not_after <= %(now)s + make_interval(days => %(days)s::int)
ORDER BY c.not_after, c.id;


-- name: summary_by_status
-- How many certificates are in each status right now.
SELECT cert_status(not_before, not_after, %(now)s) AS status, count(*) AS count
FROM certificates
GROUP BY 1
ORDER BY 1;


-- name: summary_by_team
-- Count per (team, status). Certs with no issuance get team 'unassigned'.
SELECT coalesce(s.team, 'unassigned') AS team,
       cert_status(c.not_before, c.not_after, %(now)s) AS status,
       count(*) AS count
FROM certificates c
LEFT JOIN LATERAL (
    SELECT i.endpoint_id FROM issuances i
    WHERE i.certificate_id = c.id
    ORDER BY i.issued_at DESC, i.id DESC
    LIMIT 1
) li ON TRUE
LEFT JOIN endpoints e ON e.id = li.endpoint_id
LEFT JOIN services  s ON s.id = e.service_id
GROUP BY 1, 2
ORDER BY 1, 2;


-- name: status_check
-- Used only by tests: run cert_status() on given values so the test can
-- compare it with app/status.py.
SELECT cert_status(%(not_before)s, %(not_after)s, %(now)s) AS status;


-- name: endpoint_drift
-- Step 6: DRIFT = an endpoint serves a different cert than the one we last issued
-- for it (e.g. renewed but never deployed, or deployed but nginx not reloaded).
--   latest_issued: newest issuance per endpoint   (what the CA gave us)
--   latest_served: newest SUCCESSFUL scan per endpoint (what the server presents;
--                  failed scans have no cert, so they can't tell us anything)
-- DISTINCT ON (endpoint_id) keeps the first row per endpoint after ORDER BY,
-- i.e. the newest one. IS DISTINCT FROM is "!=" that also treats NULL safely.
-- Only flag it if the scan happened AFTER the issuance: right after a renewal,
-- the last scan is older and naturally still shows the previous cert. That's
-- "not scanned yet", not drift.
WITH latest_issued AS (
    SELECT DISTINCT ON (endpoint_id) endpoint_id, certificate_id, issued_at
    FROM issuances
    ORDER BY endpoint_id, issued_at DESC, id DESC
), latest_served AS (
    SELECT DISTINCT ON (endpoint_id) endpoint_id, certificate_id, observed_at
    FROM observations
    WHERE scan_ok AND certificate_id IS NOT NULL
    ORDER BY endpoint_id, observed_at DESC, id DESC
)
SELECT e.id AS endpoint_id, e.hostname, e.port, s.team,
       li.certificate_id AS issued_cert_id, ic.serial_number AS issued_serial, li.issued_at,
       ls.certificate_id AS served_cert_id, sc.serial_number AS served_serial, ls.observed_at,
       sc.not_after AS served_not_after, ic.is_synthetic
FROM latest_issued li
JOIN latest_served ls ON ls.endpoint_id = li.endpoint_id
JOIN endpoints e      ON e.id  = li.endpoint_id
JOIN services  s      ON s.id  = e.service_id
JOIN certificates ic  ON ic.id = li.certificate_id
JOIN certificates sc  ON sc.id = ls.certificate_id
WHERE ls.certificate_id IS DISTINCT FROM li.certificate_id
  AND ls.observed_at > li.issued_at
ORDER BY e.hostname, e.port;
