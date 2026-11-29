# Walkthrough: Steps 6, 7 and 8

Plain-English tour of the Ansible deploy, drift detection, failure handling and rebuild (Step 6), the dashboard (Step 7), and the HSM lab (Step 8), written so I can explain every part out loud. Same style as `walkthrough-steps-4-5.md`. Real output for everything here is in `docs/step6-run-log.md`, `step7-run-log.md` and `step8-run-log.md`.

---

## The big picture

Steps 1–5 built a CA, a web server, an inventory and an API, and proved ACME renewal works. Steps 6–8 make it behave like an operations system:
- **deploys** go through a configuration tool (Ansible) that only changes what's different;
- the inventory **detects drift** (issued one cert, serving another) and **logs failures**;
- the whole lab **rebuilds from nothing** with one command;
- a **dashboard** shows it all without any write access;
- and a separate **HSM lab** shows how CA keys are protected in real life.

```
 scripts/acme_cert.sh renew
 │
 ├─① ACME client (step-cli) ──order──▶ step-ca ──http-01──▶ nginx :80 (/.well-known/acme-challenge)
 │      new cert + NEW key ──▶ pki/acme-out/  (staging)
 │      └─ order fails? ──▶ record 'renew_failed', exit 1, old cert keeps serving
 │
 ├─② checks: chain → our root ✔, key matches cert ✔
 │
 ├─③ Ansible deploy_cert.yml
 │      copy key (0600, no_log) + cert ──▶ pki/live/   (folder mounted into nginx)
 │      changed? ──▶ handler: nginx -t ──▶ nginx -s reload      (no change → no reload)
 │
 ├─④ openssl s_client: served serial == new serial?  (no → "DRIFT", stop)
 │
 ├─⑤ scanner ──▶ Postgres.observations      (what the server SERVES)
 │
 └─⑥ record_issuance ──▶ Postgres.issuances + lifecycle_events   (what we ISSUED)
                               │
                      FastAPI :8000 (127.0.0.1 only)
                      GET /certificates, /analytics/summary, /endpoints/drift
                               │  CORS: only :3000, GET only
                      Next.js dashboard :3000 (127.0.0.1 only, read-only)

 Separate:  hsm-lab/run.sh ── SoftHSM2 token: key signs, openssl verifies, export refused
```

---

## Step 6: Ansible deploy, drift, renew_failed, rebuild

### Key terms
- **Ansible**: a tool where you describe the state you want in YAML (a **playbook**); it compares that with reality and changes only the difference.
- **Idempotent**: running it twice has the same effect as running it once. The second run changes nothing.
- **Handler**: a task that runs only if another task reports `changed`, once, at the end of the play.
- **Inode**: the filesystem's internal ID for a file. The name points to an inode.
- **Bind mount**: Docker showing a host file or folder inside a container.
- **Drift**: what a server actually serves differs from what we last issued for it.

### `docker-compose.yml` → `web` mounts `./pki/live` as a folder
```yaml
- ./pki/live:/etc/nginx/certs:ro
```
**Why:** Ansible's `copy` writes a temp file and renames it over the target, so nobody ever reads a half-written file. A rename gives the file a new inode. A single-file bind mount is pinned to the *old* inode, so nginx would reload and still serve the old cert. With a folder mount, nginx looks the name up inside the folder at each reload. Proven in the run log: inode 51710 → 110823, and nginx served the new serial.

### `ansible/inventory.ini` and `ansible/ansible.cfg`
`localhost ansible_connection=local` means "manage this machine, run tasks directly, no SSH". In a company this list would hold hundreds of web servers, and the playbook would be the same.

### `ansible/deploy_cert.yml`
**Lines that matter:**
```yaml
- name: Install private key (mode 0600, never shown)
  ansible.builtin.copy: { src: ".../acme-out/web.key", dest: ".../live/web.key", mode: "0600" }
  no_log: true
  notify: check and reload nginx
```
`no_log: true` hides this task's details (content, diffs) from every output and log. `notify` triggers the handlers only if the file actually changed.
```yaml
handlers:
  - name: Test nginx config and certificate files   # nginx -t
    listen: check and reload nginx
  - name: Reload nginx                               # nginx -s reload
    listen: check and reload nginx
```
Handlers run in the order written: test first. If `nginx -t` fails, the play stops and nginx never reloads into a broken state.

Expected output: a real renewal gives `changed=3` and both handlers run. Running it again gives `changed=0`, and no handler runs, so there's no reload.

### `scripts/acme_cert.sh`: now 4 modes
| Mode | Does |
|---|---|
| `issue` | ACME → checks → Ansible deploy → serial check → scan → record `issued` + `deployed` |
| `renew` | same, records `renewed` |
| `issue-only` | ACME → checks → record `renewed` → scan. **No deploy** (creates drift on purpose) |
| `deploy` | Ansible-deploy what `issue-only` staged → serial check → scan → record `deployed` |

**Lines that matter:**
```bash
if ! docker compose run --rm -T acme 2>&1 | tee pki/acme-out/acme.log | { grep -v '^ Container' || true; }; then
  ... record "$LIVE_CRT" --event renew_failed --details "ACME order failed: $REASON"
  exit 1
fi
```
If the ACME order fails, nothing is deployed: the old cert keeps serving, `renew_failed` is recorded against it, and the script exits 1 so a scheduler knows. (`|| true` stops `grep` from looking like a failure when it filters every line.)
```bash
SERVED_SERIAL=$(openssl s_client ... | openssl x509 -noout -serial ...)
[ "$SERVED_SERIAL" != "$NEW_SERIAL" ] && { echo "DRIFT ..."; exit 1; }
```
"Ansible said changed" is not proof. What's on the wire is.

### `backend/app/queries.sql` → `endpoint_drift`, and `GET /endpoints/drift`
```sql
latest_issued = DISTINCT ON (endpoint_id) ... FROM issuances    ORDER BY endpoint_id, issued_at DESC
latest_served = DISTINCT ON (endpoint_id) ... FROM observations WHERE scan_ok AND certificate_id IS NOT NULL
                                                                ORDER BY endpoint_id, observed_at DESC
WHERE served IS DISTINCT FROM issued AND observed_at > issued_at
```
**DISTINCT ON** keeps the first row per endpoint after sorting (the newest). **IS DISTINCT FROM** is `!=` that treats NULL safely. `observed_at > issued_at` avoids a false alarm right after a renewal, when the last scan naturally predates the new cert. Failed scans are skipped: they don't say what's served.

`backend/tests/test_drift.py` builds five scenarios inside a transaction and **rolls it back**, so tests leave no rows behind.

### `backend/app/record_issuance.py`: new options
`--event renew_failed` (event only, no issuance: nothing was issued), and `--deployed-only` (log `deployed` for an earlier `issue-only`).

### `scripts/init_lab.sh` + `db/lab_endpoints.sql`
Builds the lab from a fresh clone; safe to rerun (every step skips what's done):
`.env` (random secrets, never shown) → folders → db + ca healthy → root CA → schema → real endpoint → synthetic seed → **bootstrap cert** → web + api → first ACME cert → final check.

**Bootstrap cert, the chicken-and-egg:** nginx needs *some* cert to start, and ACME needs nginx running (to serve the http-01 token). So a throwaway self-signed cert (1 day) starts nginx, then ACME replaces it.

**The rebuild proof** ran in a *copy* of the repo as project `lab-test`, because a second project in the same folder would share `./pki` and `.env`. A fresh CA would overwrite the main root. The main stack was `stop`ped (never `down -v`), then started again on cert #948.

---

## Step 7: read-only dashboard

### Key terms
- **Next.js**: a React framework; the **App Router** maps `app/page.tsx` to the URL `/`.
- **Client Component** (`"use client"`): runs in the browser, so it can call the API with `fetch`.
- **Origin**: scheme + host + port, e.g. `http://localhost:3000`. Port 3000 and port 8000 are different origins.
- **CORS** (Cross-Origin Resource Sharing): response headers that tell a **browser** which other origins may read a response.
- **Hydration**: React attaching to the HTML the server already sent; a mismatch warning means the HTML changed before React loaded.

### Files
| File | What, and the line that matters |
|---|---|
| `dashboard/package.json` | exact versions; `"dev": "next dev -H 127.0.0.1 -p 3000"` = localhost only |
| `dashboard/app/api.ts` | `fetch(url, { method: "GET" })`, the only kind of request; **no API key**, since anything in a browser is public |
| `dashboard/app/page.tsx` | `useEffect(..., [team, status, offset])` reloads the table when a filter or page changes; cards double as a status filter |
| `dashboard/app/layout.tsx` | `<body suppressHydrationWarning>`: ignores attributes browser extensions add to `<body>` (ColorZilla's `cz-shortcut-listen`), on that element only |
| `dashboard/app/globals.css` | plain CSS, colour variables, dark mode |
| `backend/app/main.py` | `CORSMiddleware(allow_origins=[two dashboard origins], allow_methods=["GET"], allow_headers=[], allow_credentials=False)` |

### CORS is not security
A browser page on `evil.example` gets no `access-control-allow-origin`, so the browser won't let its JavaScript read our API. But `curl -H "Origin: http://evil.example" ...` still gets the data: only browsers enforce CORS. The real controls are:
1. every port bound to **127.0.0.1**, so nothing off this laptop can connect;
2. the **API key** on `POST /scan`;
3. CORS **GET-only**, so even an allowed page can't make the browser POST to `/scan` (preflight → 400).

---

## Step 8: SoftHSM2 lab

### Key terms
- **HSM** (Hardware Security Module): tamper-resistant hardware that generates and uses keys inside itself.
- **SoftHSM2**: software that *imitates* an HSM. Real API, no hardware protection.
- **PKCS#11**: the standard C API for talking to HSMs and smart cards.
- **Token**: one (virtual) HSM. **SO-PIN**: admin PIN. **User PIN**: needed to use keys.
- **CKA_SENSITIVE**: the key's value is never revealed in plaintext.
- **CKA_EXTRACTABLE**: the key may leave the token *encrypted* under another key (**wrapping**).
- **CKR_…**: PKCS#11 return codes, the token's own answer.

### `hsm-lab/run.sh`: the six steps
0. `SOFTHSM2_CONF` points SoftHSM at `hsm-lab/tokens/` (git-ignored); PINs go into `.pins` (mode 600), never printed.
1. `softhsm2-util --init-token --label lab-ca`
2. `pkcs11-tool --keypairgen --key-type EC:prime256v1 --sensitive --private` (no `--extractable`) → `Access: sensitive, always sensitive, never extractable, local`
3. hash with openssl, sign the hash inside the token with raw `ECDSA` (SoftHSM 2.6.1 has no `ECDSA-SHA256`)
4. export the **public** key, `openssl dgst -sha256 -verify` → `Verified OK`; a tampered copy fails
5. `try_export.py` asks the token for the private key two ways
6. list objects

### `hsm-lab/try_export.py`: the honest test
```python
key[Attribute.VALUE]                                    # -> AttributeSensitive  (CKR_ATTRIBUTE_SENSITIVE)
wrapping_key.wrap_key(key, mechanism=AES_KEY_WRAP_PAD)  # -> KeyUnextractable    (CKR_KEY_UNEXTRACTABLE)
```
| Key | read raw value | wrap under AES |
|---|---|---|
| 01 real (sensitive, non-extractable) | refused | **refused** |
| 03 control (sensitive, extractable) | refused | **allowed** (80-byte encrypted blob, discarded) |

**Why a control key:** if both wraps failed, the test might just be broken. The control succeeding proves the call works, so key 01's refusal comes from its attributes.

**Why not just pkcs11-tool:** it refuses to read private keys *by itself* (and exits 0), and only wraps secret keys. A client tool refusing proves nothing about the token.

### `hsm-lab/notes.md`
What a real HSM adds (key never leaves hardware, tamper response, FIPS 140-2/3 levels, M-of-N, audit, HSM-to-HSM backup), where it sits (offline root, online issuing CAs), Thales Luna as an example, and why our step-ca key isn't in one.

---

## Run Steps 6–8 from scratch

```bash
# Prerequisites (once)
sudo apt install -y ansible softhsm2 opensc
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.3/install.sh | bash && source ~/.bashrc && nvm install 22

# Step 6: whole lab from nothing (or a no-op check on an existing lab)
scripts/init_lab.sh
#   == 9. ... served serial: <new>  ... recorded issuance (acme) + 'issued'
#   == 10. Hello from web.lab.local over HTTPS / {"status":"ok","db":"ok"}

scripts/acme_cert.sh renew
#   PLAY RECAP localhost : ok=6 changed=3 ... / served serial: <new> / verify: ok
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook -i ansible/inventory.ini ansible/deploy_cert.yml
#   PLAY RECAP localhost : ok=4 changed=0       (no handlers -> no reload)

scripts/acme_cert.sh issue-only
curl -s http://127.0.0.1:8000/endpoints/drift      # web.lab.local listed: issued N, served N-1
scripts/acme_cert.sh deploy
curl -s http://127.0.0.1:8000/endpoints/drift      # web.lab.local gone (6 synthetic remain)

chmod 700 acme-webroot/.well-known                 # break http-01 on purpose
scripts/acme_cert.sh renew; echo "exit=$?"         # ACME FAILED ... recorded 'renew_failed' ... exit=1
chmod 755 acme-webroot/.well-known                 # restore

# Step 7: dashboard
cd dashboard && npm install && npm run dev         # ✓ Ready ... http://127.0.0.1:3000
# open http://127.0.0.1:3000

# Step 8: HSM lab
.venv/bin/pip install -r hsm-lab/requirements.txt
hsm-lab/run.sh
#   Access: sensitive, always sensitive, never extractable, local
#   Verified OK
#   key 01 ... wrap under AES : REFUSED by token: CKR_KEY_UNEXTRACTABLE
#   key 03 ... wrap under AES : ALLOWED ...
#   RESULT: as expected

# Tests
cd backend && ../.venv/bin/python -m pytest -q     # 55 passed
```

---

## What happens if…

**…Ansible reports "changed" but nginx still serves the old cert?** That's the trap we fixed. With single-file mounts, Ansible's rename gives the file a new inode, nginx reloads, and keeps reading the old one. Ansible is happy, the issuance is recorded, and the server is drifting. The script catches it two ways: the `openssl s_client` serial check refuses to log `deployed`, and the next scan makes `/endpoints/drift` list the endpoint. The fix is the folder mount. The lesson: trust what's on the wire, not the deploy tool's exit code.

**…renewal fails?** (CA down, challenge unreachable, wrong webroot permissions.) The ACME order fails, nothing is deployed, the old cert keeps serving, `renew_failed` is recorded, and the script exits 1. With renewal at 2/3 of the lifetime, ~8h remain on a 24h cert to fix and retry. If nobody does, the status goes `warning` → `critical` (< 10% left) → `expired`, and every verifying client fails: the outage from Step 5. Note: step-ca reports a 404 on the token as "could not connect to validation target", so check the webroot too, not just the network.

**…drift is flagged?** The latest successful scan saw a different cert than the latest issuance, after that issuance. Causes: issued but never deployed (`issue-only`), deployed but nginx not reloaded, a deploy to the wrong host, or someone hand-installing a cert. Fix: `scripts/acme_cert.sh deploy` (or the playbook), then a scan; the endpoint drops off the list. Ignore it and the old cert expires on schedule, even though "renewal succeeded".

**…someone tries to export the HSM key?** The token refuses: reading the value gives `CKR_ATTRIBUTE_SENSITIVE`, wrapping it under another key gives `CKR_KEY_UNEXTRACTABLE`. They can only *use* the key (sign), and only with the user PIN. SoftHSM's limit: its token is files on disk, so root on this machine plus the PIN could pull the key from memory. A real HSM's hardware (tamper response, keys never in host memory) is what closes that gap.

---

## Interview questions (short model answers)

1. **Why Ansible for one nginx on localhost?** The same playbook deploys to 1 or 500 hosts, it's idempotent (reload only when something changed), `no_log` keeps keys out of logs, and handlers enforce "test config, then reload". It replaces fragile `cp && reload` scripts.

2. **What's the inode problem, and how did you fix it?** A single-file bind mount follows the inode. Tools that replace files by rename (Ansible, `mv`, editors) create a new inode, so the container keeps the old file and nginx keeps serving the old cert. Fix: mount the folder. I proved it: inode changed 51710 → 110823 and nginx served the new serial.

3. **How do you detect drift, and how do you avoid false alarms?** Compare the latest issuance per endpoint with the latest *successful* observation; flag if they differ **and** the observation is newer than the issuance. The time condition avoids flagging a renewal that simply hasn't been scanned yet.

4. **What happens when renewal fails?** Nothing is deployed, the old cert keeps serving, a `renew_failed` event is recorded, and the script exits non-zero for the scheduler. Renewing at 2/3 of the lifetime leaves 1/3 for retries; status turns critical at 10% left as the last alarm.

5. **Is CORS a security control?** No. It tells *browsers* which origins may read responses; curl and attackers ignore it. Our controls are 127.0.0.1-only bindings and the API key on POST. CORS is GET-only so even the dashboard can't trigger a scan.

6. **Why is the dashboard read-only with no API key?** Anything shipped to a browser is readable by whoever opens the page. A key there isn't secret. Write actions stay on the command line or server side.

7. **Sensitive vs. non-extractable: what's the difference?** Sensitive = the key is never revealed in plaintext. Non-extractable = it can't leave the token even encrypted (wrapped). My control key was sensitive but extractable: it couldn't be read but *could* be wrapped out. A CA key must be both.

8. **How did you prove the HSM refused export, not just the tool?** pkcs11-tool refuses private-key reads by itself and can't wrap private keys, so I made the real PKCS#11 calls with python-pkcs11: the token returned `CKR_ATTRIBUTE_SENSITIVE` and `CKR_KEY_UNEXTRACTABLE`. A control key that *did* wrap proved the test itself worked.

Bonus: **Why isn't step-ca's key in the HSM?** step-ca needs a KMS-enabled build and a token reachable from its container; SoftHSM would add complexity without real protection (it's files on the same disk). In production: offline root in an HSM, issuing CA keys in network HSMs (e.g. Thales Luna), activated with M-of-N custodians.
