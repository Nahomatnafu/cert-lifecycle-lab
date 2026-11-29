# Step 5 run log: expiry, ACME issue, renewal, Checkpoint B (Nov 27)

Everything Claude Code did after the expiry timer fired, in order: what it said, each command, and what came back. Colour codes from step-cli are removed. No secrets appear: the API key is read from `.env` inside each command and never printed.

---

## 1. Confirm the cert expired, then scan it

> The timer has fired. First I'm confirming the cert really has expired, then running the scanner. The scanner adds one observation.

```bash
cd ~/cert-lifecycle-lab && date && date -u && openssl x509 -in pki/web.crt -noout -serial -enddate \
  && (openssl x509 -in pki/web.crt -noout -checkend 0 || echo "openssl: certificate HAS expired") \
  && echo '== curl with our root:' \
  && curl -sS --cacert pki/root_ca.crt --resolve web.lab.local:8443:127.0.0.1 https://web.lab.local:8443 2>&1; \
  echo '== scanner:' && docker compose run --rm -T scanner 2>&1 | grep -v Container
```

```
Fri Nov 27 14:06:01 CST 2026
Fri Nov 27 20:06:01 UTC 2026
serial=F2BEFF94EB6F2AAABB99E0FC25EB00E8
notAfter=Nov 27 20:04:41 2026 GMT
Certificate will expire
openssl: certificate HAS expired
== curl with our root:
curl: (60) SSL certificate problem: certificate has expired
More details here: https://curl.se/docs/sslcerts.html

curl failed to verify the legitimacy of the server and therefore could not
establish a secure connection to it. To learn more about this situation and
how to fix it, please visit the web page mentioned above.
== scanner:
web.lab.local:443  cert #923  serial f2beff94eb6f...  expires 2026-11-27 20:04 UTC  verify: certificate has expired
```

> The outage was captured for real. Here's the observation row from Postgres, plus the API's view of the cert:

```bash
docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
SELECT o.id, e.hostname, e.port, o.certificate_id, c.serial_number, o.observed_at, o.scan_ok, o.error
FROM observations o JOIN endpoints e ON e.id = o.endpoint_id LEFT JOIN certificates c ON c.id = o.certificate_id
WHERE e.hostname = 'web.lab.local' ORDER BY o.id;
SQL
curl -s http://127.0.0.1:8000/certificates/923 | python3 -c 'import json,sys; d=json.load(sys.stdin); print("API: cert", d["id"], "status =", d["status"])'
```

```
 id  |   hostname    | port | certificate_id |          serial_number           |          observed_at          | scan_ok |          error
-----+---------------+------+----------------+----------------------------------+-------------------------------+---------+-------------------------
 184 | web.lab.local |  443 |            923 | f2beff94eb6f2aaabb99e0fc25eb00e8 | 2026-11-26 21:23:30.010082+00 | t       |
 185 | web.lab.local |  443 |            923 | f2beff94eb6f2aaabb99e0fc25eb00e8 | 2026-11-26 21:34:06.511278+00 | t       |
 186 | web.lab.local |  443 |            923 | f2beff94eb6f2aaabb99e0fc25eb00e8 | 2026-11-27 16:58:31.718786+00 | t       |
 187 | web.lab.local |  443 |            923 | f2beff94eb6f2aaabb99e0fc25eb00e8 | 2026-11-27 16:59:05.776607+00 | t       |
 188 | web.lab.local |  443 |            923 | f2beff94eb6f2aaabb99e0fc25eb00e8 | 2026-11-27 20:06:05.504123+00 | t       | certificate has expired
(5 rows)

API: cert 923 status = expired
```

> **Observation #188** (20:06:05 UTC): `scan_ok = t` (the cert was read), `error = certificate has expired` (verification failed). The API reports #923 as `expired`.

---

## 2. First ACME issuance (5.4)

> This replaces `pki/web.crt` and `web.key`, reloads nginx, scans, and records the result.

```bash
scripts/acme_cert.sh issue 2>&1 | grep -v -E '^ Container'
```

```
== 0. Prepare: empty staging folder, archive the current PUBLIC cert
current serial: F2BEFF94EB6F2AAABB99E0FC25EB00E8 (archived to pki/archive/web-F2BEFF94EB6F2AAABB99E0FC25EB00E8.crt)

== 1. Get a certificate over ACME (http-01 via nginx's webroot)
✔ Provisioner: acme (ACME)
Using Webroot Mode HTTP challenge to validate web.lab.local . done!
Waiting for Order to be 'ready' for finalization .. done!
Finalizing Order .. done!
✔ Certificate: /out/web.crt
✔ Private Key: /out/web.key

== 2. Inspect the new certificate (public info only) and sanity-check it
subject=CN = web.lab.local
issuer=O = Cert Lab, CN = Cert Lab Intermediate CA
serial=A190AC1EA37AB25841476CFD25DC56A7
notBefore=Nov 27 20:05:17 2026 GMT
notAfter=Nov 28 20:06:17 2026 GMT
pki/acme-out/web.crt: OK
key matches certificate

== 3. Deploy: copy into place, then reload nginx
nginx: the configuration file /etc/nginx/nginx.conf syntax is ok
nginx: configuration file /etc/nginx/nginx.conf test is successful
2026/11/27 20:06:21 [notice] 43#43: signal process started
served serial: A190AC1EA37AB25841476CFD25DC56A7

== 4. Scan: the scanner records what web.lab.local:443 actually serves
web.lab.local:443  cert #929  serial a190ac1ea37a...  expires 2026-11-28 20:06 UTC  verify: ok

== 5. Record the issuance in the inventory (issuances + lifecycle_events)
recorded issuance (acme) + 'issued' for cert #929
recorded 'deployed' for cert #929
  web.lab.local:443  cert #929  serial a190ac1ea37ab25841476cfd25dc56a7  not_after 2026-11-28 20:06 UTC

== Done: F2BEFF94EB6F2AAABB99E0FC25EB00E8 -> A190AC1EA37AB25841476CFD25DC56A7
```

> It worked first time. The outage is over; the served serial is now A190AC1E….
>
> Why the new cert is #929 and not #924: every `INSERT … ON CONFLICT DO NOTHING` uses up a sequence number, even when it inserts nothing. Each scan of the already-known #923 burned one id. That's normal Postgres behavior, and gaps in ids are harmless.

---

## 3. Health check, then renewal (5.5)

```bash
curl -sS --cacert pki/root_ca.crt --resolve web.lab.local:8443:127.0.0.1 https://web.lab.local:8443 \
  && stat -c '%a %n' pki/web.key pki/web.crt && ls pki/acme-out/ \
  && cp pki/web.crt "$CLAUDE_SCRATCH_UNUSED" 2>/dev/null; echo; \
  scripts/acme_cert.sh renew 2>&1 | grep -v -E '^ Container'
```

(The `cp … "$CLAUDE_SCRATCH_UNUSED"` part was a stray mistake: the variable is empty, so the copy failed silently and wrote nothing.)

```
Hello from web.lab.local over HTTPS
600 pki/web.key
600 pki/web.crt
web.crt

== 0. Prepare: empty staging folder, archive the current PUBLIC cert
current serial: A190AC1EA37AB25841476CFD25DC56A7 (archived to pki/archive/web-A190AC1EA37AB25841476CFD25DC56A7.crt)

== 1. Get a certificate over ACME (http-01 via nginx's webroot)
✔ Provisioner: acme (ACME)
Using Webroot Mode HTTP challenge to validate web.lab.local . done!
Waiting for Order to be 'ready' for finalization .. done!
Finalizing Order .. done!
✔ Certificate: /out/web.crt
✔ Private Key: /out/web.key

== 2. Inspect the new certificate (public info only) and sanity-check it
subject=CN = web.lab.local
issuer=O = Cert Lab, CN = Cert Lab Intermediate CA
serial=1EA326C6C8B1D9076AC666893696FC17
notBefore=Nov 27 20:05:34 2026 GMT
notAfter=Nov 28 20:06:34 2026 GMT
pki/acme-out/web.crt: OK
key matches certificate

== 3. Deploy: copy into place, then reload nginx
nginx: the configuration file /etc/nginx/nginx.conf syntax is ok
nginx: configuration file /etc/nginx/nginx.conf test is successful
2026/11/27 20:06:38 [notice] 71#71: signal process started
served serial: 1EA326C6C8B1D9076AC666893696FC17

== 4. Scan: the scanner records what web.lab.local:443 actually serves
web.lab.local:443  cert #931  serial 1ea326c6c8b1...  expires 2026-11-28 20:06 UTC  verify: ok

== 5. Record the issuance in the inventory (issuances + lifecycle_events)
recorded issuance (acme) + 'renewed' for cert #931
recorded 'deployed' for cert #931
  web.lab.local:443  cert #931  serial 1ea326c6c8b1d9076ac666893696fc17  not_after 2026-11-28 20:06 UTC

== Done: A190AC1EA37AB25841476CFD25DC56A7 -> 1EA326C6C8B1D9076AC666893696FC17
```

(The `web.crt` line after `ls pki/acme-out/` is the public cert the first run left in staging. The script deletes the staged key after deploying and empties staging at the start of every run.)

---

## 4. Evidence for 5.5 and 5.6

> Renewal succeeded. Now the 5.5/5.6 evidence: old vs new from the archived public certs, the observations, the issuances, the API detail, and POST /scan with the key.

```bash
echo '== before (archived ACME #1) vs after (live)'
openssl x509 -in pki/archive/web-A190AC1EA37AB25841476CFD25DC56A7.crt -noout -serial -startdate -enddate; echo ---
openssl x509 -in pki/web.crt -noout -serial -startdate -enddate
docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
SELECT o.id, o.certificate_id AS cert, c.serial_number, o.observed_at, coalesce(o.error,'ok') AS verify
FROM observations o JOIN certificates c ON c.id = o.certificate_id
WHERE o.endpoint_id = 1 ORDER BY o.id;
SELECT i.id, i.certificate_id AS cert, c.serial_number, i.issued_at, i.method
FROM issuances i JOIN certificates c ON c.id = i.certificate_id WHERE i.endpoint_id = 1 ORDER BY i.id;
SQL
echo '== GET /certificates/931'; curl -s http://127.0.0.1:8000/certificates/931 | python3 -m json.tool
echo '== POST /scan with key from .env (not printed)'
curl -s -w ' HTTP %{http_code}\n' -X POST -H "X-API-Key: $(grep '^API_KEY=' .env | cut -d= -f2-)" http://127.0.0.1:8000/scan
```

```
== before (archived ACME #1) vs after (live)
serial=A190AC1EA37AB25841476CFD25DC56A7
notBefore=Nov 27 20:05:17 2026 GMT
notAfter=Nov 28 20:06:17 2026 GMT
---
serial=1EA326C6C8B1D9076AC666893696FC17
notBefore=Nov 27 20:05:34 2026 GMT
notAfter=Nov 28 20:06:34 2026 GMT

 id  | cert |          serial_number           |          observed_at          |         verify
-----+------+----------------------------------+-------------------------------+-------------------------
 184 |  923 | f2beff94eb6f2aaabb99e0fc25eb00e8 | 2026-11-26 21:23:30.010082+00 | ok
 185 |  923 | f2beff94eb6f2aaabb99e0fc25eb00e8 | 2026-11-26 21:34:06.511278+00 | ok
 186 |  923 | f2beff94eb6f2aaabb99e0fc25eb00e8 | 2026-11-27 16:58:31.718786+00 | ok
 187 |  923 | f2beff94eb6f2aaabb99e0fc25eb00e8 | 2026-11-27 16:59:05.776607+00 | ok
 188 |  923 | f2beff94eb6f2aaabb99e0fc25eb00e8 | 2026-11-27 20:06:05.504123+00 | certificate has expired
 189 |  929 | a190ac1ea37ab25841476cfd25dc56a7 | 2026-11-27 20:06:24.205028+00 | ok
 190 |  931 | 1ea326c6c8b1d9076ac666893696fc17 | 2026-11-27 20:06:41.472848+00 | ok
(7 rows)

 id  | cert |          serial_number           |       issued_at        | method
-----+------+----------------------------------+------------------------+--------
 923 |  923 | f2beff94eb6f2aaabb99e0fc25eb00e8 | 2026-11-26 20:03:41+00 | manual
 924 |  929 | a190ac1ea37ab25841476cfd25dc56a7 | 2026-11-27 20:05:17+00 | acme
 925 |  931 | 1ea326c6c8b1d9076ac666893696fc17 | 2026-11-27 20:05:34+00 | acme
(3 rows)

== GET /certificates/931
{
    "id": 931,
    "common_name": "web.lab.local",
    "sans": [
        "web.lab.local"
    ],
    "issuer": "Cert Lab Intermediate CA",
    "serial_number": "1ea326c6c8b1d9076ac666893696fc17",
    "fingerprint_sha256": "df9d547c1fe3e0adcffdf7ce7b5f158ced7a75e330ec0ba7299a42b505be1f65",
    "key_type": "EC secp256r1",
    "not_before": "2026-11-27T20:05:34Z",
    "not_after": "2026-11-28T20:06:34Z",
    "is_synthetic": false,
    "team": "platform",
    "hostname": "web.lab.local",
    "port": 443,
    "status": "ok",
    "events": [
        {
            "id": 936,
            "event": "deployed",
            "occurred_at": "2026-11-27T20:06:43.771116Z",
            "details": "nginx reloaded",
            "hostname": "web.lab.local",
            "port": 443
        },
        {
            "id": 935,
            "event": "renewed",
            "occurred_at": "2026-11-27T20:05:34Z",
            "details": null,
            "hostname": "web.lab.local",
            "port": 443
        }
    ]
}
== POST /scan with key from .env (not printed)
[{"host":"web.lab.local","port":443,"ok":true,"serial":"1ea326c6c8b1d9076ac666893696fc17","verify":"ok"}] HTTP 200
```

> Every Step 5 criterion now has evidence. Next I'm confirming the expected change to TLS test #4 (`localhost` is no longer a SAN) and rerunning pytest:

```bash
curl -sS --cacert pki/root_ca.crt https://localhost:8443 2>&1 | head -1
(cd backend && ../.venv/bin/python -m pytest -q 2>&1 | tail -1)
```

```
curl: (60) SSL: no alternative certificate subject name matches target host name 'localhost'
43 passed, 1 warning in 1.41s
```

---

## 5. Docs and the Checkpoint B commit

> Now docs D3, D4 and D5, plus the stretch note on automating renewal.

One Python script edited the docs. The changes:
- **`docs/tls-tests.md`**: renamed to "Steps 2 and 5"; test #4 updated for the ACME cert; new sections for the expired-cert result (observation #188) and the issue/renew serials table.
- **`docs/decisions.md`**: added the renewal-automation note (systemd timer or cron at ~2/3 of the lifetime, alerts on `warning`/drift, `renew_failed` on failure).
- **`docs/ai-log.md`**: added the Nov 27 Step 5 entry and the hands-on verification checklist.
- **`README.md`**: status updated to Steps 1–5; run steps 7 and 8 added (`acme_cert.sh issue|renew`, check with curl).

It then staged everything and checked that no sensitive files were staged:

```bash
git add -A && git status --short && git diff --cached --name-only \
  | grep -E '(^|/)\.env$|\.key$|\.pem$|^pki/|^backup/|^acme-webroot/[^.]' \
  && echo "!!! SENSITIVE FILE STAGED" || echo "staging check: clean"
```

```
M  .gitignore
M  README.md
A  acme-webroot/.gitkeep
A  backend/app/record_issuance.py
M  docker-compose.yml
M  docs/ai-log.md
M  docs/decisions.md
M  docs/tls-tests.md
A  docs/walkthrough-steps-4-5.md
A  scripts/acme_cert.sh
M  web/nginx.conf
staging check: clean
```

> The staging check is clean: no `.env`, keys, `pki/` or challenge tokens are staged. Committing Checkpoint B:

```bash
git commit -q -F - <<'EOF'
Step 5: ACME issuance + renewal via http-01; scanner sees new serial
...
EOF
git log --oneline -3 && git status --short | wc -l
```

```
7d04bf7 Step 5: ACME issuance + renewal via http-01; scanner sees new serial
055ceb6 Step 4: FastAPI inventory API + status logic + tests
e2b5e86 Step 3.3: scanner records served certs in Postgres (allowlist, read + verify)
0
```

---

## 6. Final summary

Steps 4 and 5 are finished and committed in two checkpoints, `055ceb6` (Step 4) and `7d04bf7` (Step 5). Nothing is pushed and the working tree is clean. The old cert expired for real at 2:04:41 PM CT, the scanner caught it, and the lab is now on an ACME cert that has been renewed once.

### Checkpoint B

**Expired-cert outage (5.0):**
- The scanner recorded observation #188 at 20:06:05 UTC: `scan_ok = t`, `error = certificate has expired`.
- `curl --cacert` failed with `(60) certificate has expired`, and the API showed #923 as `expired`.

**First ACME cert (5.4):**
- step-ca issued serial A190AC1E… (cert #929) over http-01. It is valid until 2026-11-28 20:06:17 UTC.
- After `nginx -s reload`, the served serial matched and verify was `ok`.
- It's recorded in `issuances` (method `acme`) with `issued` and `deployed` events.

**Renewal (5.5):** serial A190AC1E… → 1EA326C6… (cert #931). Observations #189 and #190 show the two different serials, both verified ok. `GET /certificates/931` shows status `ok`, team `platform`, and `renewed` plus `deployed` events.

**POST /scan with the key (5.6):** HTTP 200, `ok: true`, serial `1ea326c6…`, verify `ok`.

**What to look at in the diff:**
- `scripts/acme_cert.sh`: step 3. It copies the cert over the existing file instead of replacing it. Replacing the file with a new one would leave nginx serving the old cert without anyone noticing.
- `backend/app/record_issuance.py`: it records what the CA issued, separately from what the scanner sees served.
- `web/nginx.conf`: the new port-80 block for ACME challenges.

### Changes to Steps 1–3 behavior (rule 9)

- **`scanner.py`:** the loop moved into `scan_all()` so POST /scan can reuse it. The command-line output is the same as before.
- **`schema.sql`:** a `cert_status()` function was added. No tables were changed.
- **`nginx.conf` and the `web` service:** they now have the port-80 challenge block and the webroot folder mounted read-only. Port 80 is not reachable from the laptop, only from inside Docker.
- **Cert #923:** got the `issuances` row it was missing (method `manual`, backdated to its notBefore). Without it, Saturday's drift check would see a gap in this endpoint's history.
- **TLS test #4 now fails by design:** the ACME cert only covers `web.lab.local`, not `localhost`, because step-ca can't check a `localhost` challenge. `tls-tests.md` is updated.
- **A stray command:** one command included a stray `cp` of the public cert to an empty path. It did nothing; no file was written.

### Final checklist

| Done-when | Result | Evidence |
|---|---|---|
| 4.1 deps pinned | PASS | `backend/requirements.txt` |
| 4.2 named, parameterized SQL, no ORM | PASS | `queries.sql`; SQL-injection test returns 0 rows |
| 4.3 lifetime status; SQL and Python agree at boundaries | PASS | 11 boundary cases pass in both `test_status.py` and `test_status_sql.py` |
| 4.4 the endpoints, validation, compare_digest, refuses when no key is set | PASS | 401/401/200 curls; 422s; refuses with 503 when `API_KEY` is empty (test) |
| 4.5 api service on 127.0.0.1:8000 with healthcheck | PASS | `docker compose ps`: healthy, `127.0.0.1:8000` |
| 4.6 tests pass | PASS | 43 passed (one Starlette/httpx deprecation warning; harmless) |
| 4.7 Checkpoint A | PASS | `055ceb6` |
| 5.0 real expiry captured before replacing the cert | PASS | observation #188 |
| 5.1 ACME config confirmed, not guessed | PASS | provisioner `acme`, `/acme/acme/directory`, default 24h |
| 5.2 http-01 via webroot, no new host port | PASS | probe served over the Docker network; `/` returns 404 |
| 5.3 step-cli tools service, key mode 600, key never printed | PASS | `stat`: 600; step-cli prints only the key's file path |
| 5.4 script: issue → openssl → reload → scan → record | PASS | full run output above; events use names `schema.sql` allows |
| 5.5 renewal: new serial, 2 observations, API detail | PASS | #189 and #190; `GET /certificates/931` |
| 5.6 Checkpoint B + POST /scan | PASS | `7d04bf7`; HTTP 200 |
| Stretch: renewal automation note | PASS | end of the Step 5 section in `decisions.md` |
| D1–D5 docs | PASS | `walkthrough-steps-4-5.md`, decisions, ai-log, tls-tests, README |
| No secrets staged, nothing pushed | PASS | staging check clean at both commits |

**Running things:**
- **Tests:** `cd backend && ../.venv/bin/python -m pytest -v`
- **API docs page:** open http://127.0.0.1:8000/docs in a browser. It's generated from `backend/app/main.py`.

The current cert expires 2026-11-28 20:06 UTC, which is 2:06 PM CT tomorrow. Run `scripts/acme_cert.sh renew` before then. Your hands-on verification list is at the end of `ai-log.md`.
