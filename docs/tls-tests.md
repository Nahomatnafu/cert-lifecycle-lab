# TLS tests (Step 2)

Run from the project folder with `docker compose up -d`. The leaf cert is valid for 24h; re-issue it (Step 2.4) if it has expired.

| # | Test | Command | Expected | What it proves |
|---|---|---|---|---|
| 1 | Trusted root + correct name | `curl --cacert pki/root_ca.crt --resolve web.lab.local:8443:127.0.0.1 https://web.lab.local:8443` | `Hello from web.lab.local over HTTPS` | Chain, signature, hostname and time all valid |
| 2 | Root not trusted | `curl --resolve web.lab.local:8443:127.0.0.1 https://web.lab.local:8443` | `(60) unable to get local issuer certificate` | Clients reject chains that don't end at a trusted root |
| 3 | Wrong hostname | `curl --cacert pki/root_ca.crt --resolve wrong.lab.local:8443:127.0.0.1 https://wrong.lab.local:8443` | `(60) no alternative certificate subject name matches` | Hostname is checked against the SAN list |
| 4 | Name in SAN list | `curl --cacert pki/root_ca.crt https://localhost:8443` | `Hello ...` | `localhost` is a SAN, so it passes |
| 5 | Chain served by nginx | `openssl s_client -connect 127.0.0.1:8443 -servername web.lab.local -CAfile pki/root_ca.crt` | Depth 0 = leaf, depth 1 = intermediate, `Verify return code: 0 (ok)` | nginx sends leaf + intermediate; the root is not sent |

**Never use `curl -k` / `verify=False`:** it disables all certificate checks.