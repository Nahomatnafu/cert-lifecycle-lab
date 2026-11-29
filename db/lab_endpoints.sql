-- The REAL (non-synthetic) service and endpoint the lab scans: web.lab.local:443.
-- In Step 3 this was inserted by hand; scripts/init_lab.sh runs this file so a
-- clean rebuild has it too. Safe to run again: ON CONFLICT DO NOTHING skips
-- rows that already exist (services.name and endpoints(hostname, port) are UNIQUE).
INSERT INTO services (name, team, environment)
VALUES ('lab-web', 'platform', 'dev')
ON CONFLICT (name) DO NOTHING;

INSERT INTO endpoints (service_id, hostname, port)
SELECT id, 'web.lab.local', 443 FROM services WHERE name = 'lab-web'
ON CONFLICT (hostname, port) DO NOTHING;
