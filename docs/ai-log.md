# AI log

How I used AI on this project, what I verified myself, and what I fixed.

**Tool:** Claude (Anthropic), used as a tutor and pair programmer.
**My rule:** if AI writes it, I read it, run it, and can explain it before moving on. Secrets (`.env`, keys, passwords) are never pasted into AI tools or screenshots.

---

## Nov 24: Step 1, environment + Postgres in Docker Compose

### What I asked for
- An explanation of the project's goal (PKI vs CLM, what the lab will do) before writing any code.
- Step-by-step setup: WSL2 + Ubuntu, VS Code connected to WSL, git repo, `.gitignore`, `.env` / `.env.example`, and a Compose file for Postgres.

### What AI produced
- `.gitignore` (secrets, Python, Node, editor files)
- `.env.example` template and a command to generate `.env` with a random password (`openssl rand -hex 16`)
- `docker-compose.yml` for `postgres:17`: localhost-only port, named volume, healthcheck, restart policy
- Explanations of each line and of how the pieces fit the full lab

### What I checked myself
- **Docker works from WSL:** `docker --version`, `docker compose version`, `docker run --rm hello-world`
- **`.gitignore` works:** created a fake `test.key`; `git status` didn't list it; deleted it
- **`.env` is protected:** `git status` showed `.env.example` but not `.env`
- **Compose file is valid:** `docker compose config --quiet` returned no errors (I used `--quiet` so the resolved password wasn't printed)
- **Database is healthy and locked down:** `docker compose ps` showed `(healthy)` and `127.0.0.1:5432->5432/tcp`, not `0.0.0.0`
- **Logs:** confirmed `CREATE DATABASE` and "ready to accept connections" (it appears twice because of the first-run init restart)
- **SQL by hand:** created a throwaway `smoke_test` table and predicted, then confirmed, `COUNT(*)` = 3, `COUNT(note)` = 2, `COUNT(DISTINCT note)` = 1; `COUNT(*)` with no matching rows = 0
- **Persistence:** data survived `docker compose down` + `up -d`, which confirms the volume works; then dropped the test table

### Problems I hit and how I fixed them
- **VS Code opened in Git Bash (`MINGW64`), not Ubuntu.** The terminal prompt and the missing "WSL: Ubuntu" label showed VS Code was running as a Windows app reaching into the Linux folder. Fixed by installing the WSL extension and reopening with `code .` from Ubuntu. Confirmed with the green Ubuntu prompt and `git config --global user.name`.
- **psql multi-line input:** I ended a line with `\`, thinking it meant "continue." In psql, `\` starts a meta-command. Learned that Enter just continues a statement until `;`, and that `\r` clears the query buffer.
- **SQL typo:** `DISTINICT` instead of `DISTINCT` caused "syntax error at or near 'note'." Learned to check the word at the caret and the word just before it.

### Decisions I made
- Git commits use my GitHub **noreply email**, so my personal email isn't public when the repo goes public.
- The repo stays **private** until a secrets scan of the files and git history.
- Project lives in the Linux filesystem (`~/cert-lifecycle-lab`), not on `C:`, for speed and correct file permissions.


## Nov 26: Step 2.1–2.2, private CA (step-ca)

### What AI produced
- The `ca` service in Compose (step-ca with root + intermediate, ACME provisioner, localhost-only port, named volume, healthcheck) and a command to append the CA password to `.env`.

### What I checked myself
- `.env` has 4 variable names (checked with `grep -o`, so no values were printed); `.env.example` updated
- `docker compose config --quiet` passed; both `db` and `ca` healthy
- Inspected the root (self-signed: subject = issuer) and the intermediate (issuer = root)
- Pinned the image to the exact version the container reported (0.30.2); the CA was not regenerated after the container was recreated, because its files live in the volume

### Problems I hit and how I fixed them
- **`logs ca` printed nothing and `exec` said "service ca is not running."** `docker compose ps` only listed `db`: I had edited the Compose file but hadn't run `docker compose up -d`. Lesson: editing the file changes the recipe; `up` creates the container.

## Nov 26: Step 2.3–2.8, first leaf cert + nginx HTTPS

### What I checked myself
- Root fingerprint from the CA matched my local copy (the check against a swapped root)
- Leaf: subject `web.lab.local`, issuer = Intermediate CA, 24h + 1 min (1-min backdate for clock skew); bundle contains 2 certs; key mode 600
- `nginx -t` passed; `curl` with my root → "verify ok"; TLS 1.3, X25519, AES-256-GCM, EC key
- Two intentional failures (untrusted root, wrong hostname) produced the expected errors
- `openssl s_client` showed nginx sending leaf + intermediate, root not sent, verify code 0

### Notes
- "unable to get local issuer certificate" has two causes: untrusted root, or a server not sending its intermediate. `s_client` tells them apart.

## Nov 26: Step 3, inventory schema, synthetic data, scanner

### What AI produced
- `db/schema.sql` (6 linked tables), `scripts/seed_data.py` (synthetic data), `backend/app/db.py` + `scanner.py`, `backend/Dockerfile`, and the `scanner` Compose service.

### What I checked myself
- Foreign key, CHECK and UNIQUE constraints rejected bad rows on purpose; a JOIN followed endpoint → service
- Seed counts: 145 services, 184 endpoints, 922 certs = 922 issuances, 183 observations (one per fake endpoint), 931 events = 922 + 9 `renew_failed` (= 9 services with expired certs)
- A second seed run refused to duplicate data
- Scanner found `web.lab.local` (cert #923, verify ok); its stored fingerprint matched OpenSSL's for `pki/web.crt`
- A repeat scan took observations from 184 to 185 while certificates stayed at 923 (cert stored once, each scan logged)

### Decisions I questioned
- Why the scanner reads certs without verifying: an inventory must record broken certs too; it observes only and sends no data. A separate verified connection records whether the cert passes.
- Why port 443 for `web.lab.local` in the database, not 8443: 8443 is only the laptop's door; inside Docker's network nginx listens on 443, like any company service.

## Nov 27: Step 4, FastAPI inventory API + status logic + tests

### How this step was done
- **Claude Code wrote the Step 4 code** (`queries.sql`, `queries.py`, `status.py`, `main.py`, the `cert_status()` SQL function, the `scan_all()` refactor, the `api` Compose service and all tests) **from my written spec.** I reviewed the diff and approved each state-changing command and the checkpoint commit.
- `API_KEY` was generated with `secrets.token_urlsafe(32)` and appended straight into `.env`; its value was never displayed. Its presence was checked with `grep -c`.

### What I need to verify by hand
- [ ] Read `status.py` and `cert_status()` side by side and confirm they're the same rule
- [ ] Break one on purpose (e.g. change 33 to 30 in SQL only), run pytest, and watch `test_status_sql.py` fail
- [ ] `curl` each endpoint and match one row against `psql`
- [ ] POST /scan with no key, a wrong key and the real key (read from `.env` inside the command)
- [ ] Open `/docs` and check that the 422 rules (limit ≤ 100, valid status, days 1–365) appear
- [ ] Confirm `docker compose ps` shows `127.0.0.1:8000`, not `0.0.0.0`


## Nov 27: Step 5, ACME issuance + renewal (http-01)

### How this step was done
- **Claude Code wrote the Step 5 code** (port-80 block in `web/nginx.conf`, the `acme` Compose service, `scripts/acme_cert.sh`, `backend/app/record_issuance.py`) and the docs (`walkthrough-steps-4-5.md`, decision and test entries) **from my written spec.** I reviewed the diff and approved each checkpoint.
- The ACME provisioner name (`acme`), the directory URL and the default 24h duration were read from the running CA (`ca.json`, `step ca provisioner list`, `curl --cacert` to `/acme/acme/directory`), not guessed. Only provisioner names and claims were printed, not key material.
- A dry-run issuance into the staging folder was done before expiry to prove http-01 worked; its output was deleted without being deployed.
- The Step 2 cert was left in place until it actually expired, so the outage (`certificate has expired`, observation #188) is real, not simulated.
- Cert #923 was backfilled with an `issuances` row (`manual`) so the endpoint's issue history is complete.

### What I need to verify by hand
- [ ] `openssl x509 -in pki/web.crt -noout -serial -enddate` matches the latest `issuances` row and the latest observation (no drift)
- [ ] `stat -c '%a' pki/web.key` → `600`; `git status` shows nothing under `pki/` or `acme-webroot/`
- [ ] Inode trick: `ls -i pki/web.crt` before and after a renewal shows the same number
- [ ] Break it on purpose: stop nginx (`docker compose stop web`), run `scripts/acme_cert.sh renew`, and watch it fail at step 1 without touching `pki/web.crt`; then `docker compose start web`
- [ ] Drift on purpose: renew, but skip the reload (comment it out), and watch the script refuse to log `deployed`
- [ ] Read `docs/walkthrough-steps-4-5.md` and answer the 8 interview questions without looking


## Nov 28–29: Step 6, Ansible deploy, drift detection, renew_failed, init_lab.sh

### How this step was done
- **Claude Code built Step 6 from my written spec** (folder mount, Ansible playbook, `acme_cert.sh` modes, `GET /endpoints/drift` + tests, `renew_failed` recording, `init_lab.sh`, `db/lab_endpoints.sql`) and ran the demos. I installed the tools myself (sudo / nvm) and approved the checkpoint. Full commands and output: `docs/step6-run-log.md`.
- Findings worth remembering: the `npm` on my PATH was the Windows one; Ansible's `copy` changes the inode (proven: 51710 → 110823), and the folder mount is why nginx still served the new cert; step-ca reports a 404 on the token as "could not connect to validation target"; a second project in the same folder would share `./pki` and `.env`, so the rebuild ran in a clean copy.
- The rebuild used `docker compose -p lab-test down -v` only on the throwaway project; the main stack was only `stop`ped.

### What I need to verify by hand
- [ ] Read `ansible/deploy_cert.yml` and explain notify / handlers / `no_log` / `changed_when`
- [ ] Run the playbook twice and see `changed=0` the second time
- [ ] `scripts/acme_cert.sh issue-only`, then `/endpoints/drift`, then `scripts/acme_cert.sh deploy`
- [ ] Change the web mount back to single files on a scratch branch, renew, and watch nginx serve the OLD cert (then revert)
- [ ] Break the webroot (`chmod 700 acme-webroot/.well-known`), renew, check the `renew_failed` event and exit code, restore with `chmod 755`
- [ ] Read `scripts/init_lab.sh` and explain the bootstrap-cert chicken-and-egg


## Nov 28–29: Step 7, read-only Next.js dashboard

### How this step was done
- **Claude Code built Step 7 from my written spec** (`dashboard/` by hand: `package.json`, `tsconfig.json`, `app/layout.tsx`, `app/page.tsx`, `app/api.ts`, `app/globals.css`; CORS middleware + `backend/tests/test_cors.py`). I installed Node 22 myself via nvm and approved the checkpoint. Commands and output: `docs/step7-run-log.md`.
- The session was interrupted during the first `npm install`, which left a half-installed `node_modules` (npm reported "invalid"/"extraneous" packages and a corrupted cached tarball). Fixed by deleting `node_modules/` + `package-lock.json` (both regenerated) and reinstalling.

### What I need to verify by hand
- [ ] Open http://127.0.0.1:3000: four status cards, filters change the table, Next/Previous page through it, drift panel lists the 6 synthetic endpoints
- [ ] Browser dev tools → Network: only GET requests to 127.0.0.1:8000, no `X-API-Key` anywhere
- [ ] `curl -H "Origin: http://evil.example" -D - http://127.0.0.1:8000/analytics/summary`: no `access-control-allow-origin`, data still returned (CORS is browser-only)
- [ ] Stop the API (`docker compose stop api`) and reload the page: the error message appears; then `docker compose start api`
- [ ] `git status` never shows `node_modules/` or `.next/`


## Nov 29: Step 8, SoftHSM2 lab

### How this step was done
- **Claude Code built Step 8 from my written spec** (`hsm-lab/run.sh`, `try_export.py`, `.gitignore`, `requirements.txt`, `notes.md`). I installed softhsm2 + opensc myself and chose, when asked, how to prove the export refusal. Commands and output: `docs/step8-run-log.md`.
- Ignores for `tokens/` and `.pins` were written and tested before any token or PIN existed, then re-checked with the real files before the commit (as I asked).
- Honest record of what went wrong: `ECDSA-SHA256` isn't supported by SoftHSM 2.6.1; `--private` hid the public key; and the first "export refused" check was a false alarm. pkcs11-tool refuses private-key reads by itself and exits 0, so it never asked the token. Claude stopped after the second tool-level failure and asked me; we switched to python-pkcs11 with an extractable control key.

### What I need to verify by hand
- [ ] Run `hsm-lab/run.sh` and read step 5's table: why does the control key wrap but key 01 doesn't?
- [ ] Explain the difference between CKA_SENSITIVE and CKA_EXTRACTABLE without notes
- [ ] `git status --ignored hsm-lab/`: tokens/ and .pins are ignored
- [ ] `ls -l hsm-lab/.pins` → mode 600; never `cat` it
- [ ] Change `try_export.py`'s expectation for key 01 to "ALLOWED" and watch the script exit 1 (then revert)


## Nov 29: Dashboard visual polish (branch `dashboard-polish`, not merged)

### How this step was done
- **Claude Code polished the dashboard from my written brief**, with a 30-minute timebox. It only changed `dashboard/app/` (`page.tsx`, `globals.css`, `layout.tsx` title, plus one optional `served_not_after` field on the drift type in `api.ts`). No API, DB, CORS, scripts or config changes. It still only uses the existing GET endpoints.
- What changed: a header with the lab name, a one-line description and a "Synthetic data" label. The status cards now show symbol, text and colour together (Healthy/Warning/Critical/Expired), with percentages and the rule behind each one. The drift panel shows a count badge and the old cert's expiry. In the table: status badges, a "Days left" column, dates like "12 Jan 2026" (exact UTC time on hover), the existing filters plus "Clear filters", and sorting by expiry in both directions. There are now loading skeletons, an empty state, an "API not reachable" banner with Try again, and layouts for 900px and 560px widths.
- Sorting: the API has no sort parameter and always returns soonest expiry first. "Latest first" reads that same list from the far end with the existing `limit`/`offset` and reverses it, so it is correct across all pages and not just the 20 rows on screen. Cost: one extra small GET (`limit=1`) per page change in that mode.
- Checks: `npm run build` passed and `tsc --noEmit` is clean. The dashboard has **no lint script or ESLint** (Next 16 dropped `next lint`), so no lint was run. Full pytest: 55 passed. No headless browser was available, so the page has not been checked in a browser yet.

### What I need to verify by hand
- [ ] `npm run dev`, then open http://localhost:3000 and check the cards, drift, table, sort toggle and filters
- [ ] Click "Expires ▼": page 1 should show the certs expiring furthest out (Feb 2027)
- [ ] Narrow the window below about 900px and about 560px: the cards reflow and the table scrolls sideways
- [ ] `docker compose stop api` and reload: the "API not reachable" banner appears. Then `docker compose start api` and click Try again
- [ ] Network tab: still only GET requests
