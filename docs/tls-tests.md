# TLS tests (Steps 2 and 5)

Run from the project folder with `docker compose up -d`. The leaf cert is valid for 24h; re-issue it (Step 2.4) if it has expired.

| # | Test | Command | Expected | What it proves |
|---|---|---|---|---|
| 1 | Trusted root + correct name | `curl --cacert pki/root_ca.crt --resolve web.lab.local:8443:127.0.0.1 https://web.lab.local:8443` | `Hello from web.lab.local over HTTPS` | Chain, signature, hostname and time all valid |
| 2 | Root not trusted | `curl --resolve web.lab.local:8443:127.0.0.1 https://web.lab.local:8443` | `(60) unable to get local issuer certificate` | Clients reject chains that don't end at a trusted root |
| 3 | Wrong hostname | `curl --cacert pki/root_ca.crt --resolve wrong.lab.local:8443:127.0.0.1 https://wrong.lab.local:8443` | `(60) no alternative certificate subject name matches` | Hostname is checked against the SAN list |
| 4 | Name in SAN list | `curl --cacert pki/root_ca.crt https://localhost:8443` | Step 2 cert: `Hello ...`. **Since Step 5 (ACME cert): `(60) no alternative certificate subject name matches target host name 'localhost'`** | Hostname check uses the SAN list; the ACME cert only has `web.lab.local` (the CA can't validate `localhost` over http-01) |
| 5 | Chain served by nginx | `openssl s_client -connect 127.0.0.1:8443 -servername web.lab.local -CAfile pki/root_ca.crt` | Depth 0 = leaf, depth 1 = intermediate, `Verify return code: 0 (ok)` | nginx sends leaf + intermediate; the root is not sent |

**Never use `curl -k` / `verify=False`:** it disables all certificate checks.

## Step 5: expired certificate (captured for real, Nov 27)

The Step 2 leaf (serial `F2BEFF94EB6F2AAABB99E0FC25EB00E8`, 24h) reached notAfter `2026-11-27 20:04:41 UTC` with no renewal in place.

| Check | Result |
|---|---|
| `openssl x509 -in pki/web.crt -noout -checkend 0` | `Certificate will expire` (exit 1: already past notAfter) |
| `curl --cacert pki/root_ca.crt --resolve web.lab.local:8443:127.0.0.1 https://web.lab.local:8443` | `curl: (60) SSL certificate problem: certificate has expired` (the outage) |
| `docker compose run --rm scanner` | `web.lab.local:443  cert #923  serial f2beff94eb6f...  expires 2026-11-27 20:04 UTC  verify: certificate has expired` |
| `GET /certificates/923` | `"status": "expired"` |

Observation row in Postgres:
```
 id  | hostname      | port | certificate_id | serial_number                    | observed_at                   | scan_ok | error
 188 | web.lab.local |  443 |            923 | f2beff94eb6f2aaabb99e0fc25eb00e8 | 2026-11-27 20:06:05.504123+00 | t       | certificate has expired
```
`scan_ok = t` (the read step still got the cert: nginx happily serves an expired cert) and `error` holds the verify result. That's why the scanner reads and verifies separately.

## Step 5: ACME issuance and renewal (http-01)

| | Serial | notBefore (UTC) | notAfter (UTC) | Inventory | Event |
|---|---|---|---|---|---|
| Step 2 (manual, expired) | `F2BEFF94EB6F2AAABB99E0FC25EB00E8` | 2026-11-26 20:03:41 | 2026-11-27 20:04:41 | cert #923, method `manual` | issued (backfilled) |
| ACME issue | `A190AC1EA37AB25841476CFD25DC56A7` | 2026-11-27 20:05:17 | 2026-11-28 20:06:17 | cert #929, method `acme` | issued, deployed |
| ACME renew | `1EA326C6C8B1D9076AC666893696FC17` | 2026-11-27 20:05:34 | 2026-11-28 20:06:34 | cert #931, method `acme` | renewed, deployed |

(notBefore is 1 minute before issuance: step-ca backdates for clock skew.)

Scanner observations for `web.lab.local:443` after each deploy, both verified against our root:
```
 189 | cert 929 | a190ac1ea37ab25841476cfd25dc56a7 | 2026-11-27 20:06:24 | ok
 190 | cert 931 | 1ea326c6c8b1d9076ac666893696fc17 | 2026-11-27 20:06:41 | ok
```
`POST /scan` (with the API key) afterwards: `[{"host":"web.lab.local","port":443,"ok":true,"serial":"1ea326c6c8b1d9076ac666893696fc17","verify":"ok"}]`

Repeat with: `scripts/acme_cert.sh renew` (old public certs are kept in `pki/archive/web-<serial>.crt` for before/after comparison).
