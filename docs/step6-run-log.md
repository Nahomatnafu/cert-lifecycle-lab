# Step 6 run log: Ansible deploy, drift, renew_failed, clean rebuild (Nov 28–29)

What was run, the real output (no secrets), what changed, and a pass/fail checklist. This file is updated as the work happens. Commands run from `~/cert-lifecycle-lab` in WSL Ubuntu.

---

## 0. Starting state (Nov 28, 22:34 CT)

- Containers: `api`, `ca`, `db` healthy; `web` up. All ports on `127.0.0.1`.
- Live cert: **#934**, serial `A7809CB9F1135B349D9B086366ABC541`, notAfter `Nov 29 22:00:14 2026 GMT` (renewed by hand with `scripts/acme_cert.sh renew`).
- Issuances for `web.lab.local:443`: #923 manual, #929 / #931 / #934 acme. Latest observation (#192) = cert 934, verify ok. No drift.
- Untracked: `docs/step5-run-log.md` (mine; left alone). `scratch/` is excluded via `.git/info/exclude`.

## 1. Tools installed (I ran these myself; they need sudo or change my shell)

Claude Code checked first and found: no `ansible`, no `node`, no `softhsm2-util` / `pkcs11-tool`. The `npm` on the PATH was the **Windows** one (`/mnt/c/Program Files/nodejs/npm`), which shouldn't be used from WSL (slow, Windows paths). Ubuntu 24.04's apt only has Node 18 (the step needs ≥ 20), so Node came from **nvm** (Node Version Manager, which installs Node per user, no sudo).

```bash
sudo apt update && sudo apt install -y ansible softhsm2 opensc
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.3/install.sh | bash
source ~/.bashrc && nvm install 22
node -v && which npm
```

Verified versions:
```
ansible [core 2.16.3]            (apt package ansible 9.2.0+dfsg-0ubuntu5)
node v22.23.5, npm 10.9.9        /home/luminous/.nvm/versions/node/v22.23.5/bin/{node,npm}
softhsm2 2.6.1                   module: /usr/lib/softhsm/libsofthsm2.so
opensc 0.25.0~rc1                (provides pkcs11-tool)
```
Note: in a non-interactive shell (scripts, Claude Code), nvm has to be loaded first: `export NVM_DIR="$HOME/.nvm"; . "$NVM_DIR/nvm.sh"`.

## 2. The inode problem, demonstrated (why nginx now mounts a folder)

```bash
echo a > f && ls -i f      # 16530 f
echo b > g && cp g f && ls -i f   # 16530 f   <- cp writes INTO the file: same inode
echo c > h && mv h f && ls -i f   # 16532 f   <- mv/rename = a different file (new inode)
```
Ansible's `copy` module works like the `mv` case (writes a temp file, renames it). A single-file bind mount is pinned to the old inode, so nginx would reload and still serve the old cert. Fix: mount the folder.

## 3. 6.2: folder mount for nginx (changes Step 2/5 behavior)

```bash
mkdir -p pki/live && chmod 700 pki/live && mv pki/web.crt pki/web.key pki/live/
# docker-compose.yml, web: the two single-file mounts became
#   - ./pki/live:/etc/nginx/certs:ro
docker compose up -d web
docker compose exec -T web nginx -t
openssl s_client -connect 127.0.0.1:8443 -servername web.lab.local -CAfile pki/root_ca.crt -verify_return_error </dev/null 2>/dev/null | openssl x509 -noout -serial
```
```
nginx: configuration file /etc/nginx/nginx.conf test is successful
serial=A7809CB9F1135B349D9B086366ABC541      <- still cert #934 after the switch
```
`mv` within the same disk keeps the inode, so the running nginx was not disturbed before it was recreated. Paths inside the container did not change (`/etc/nginx/certs/web.crt`).

## 4. 6.4 (part 1): drift query, API endpoint, tests

- `backend/app/queries.sql` → `endpoint_drift` (latest issuance vs. latest *successful* observation per endpoint; flag if different AND the scan is newer than the issuance).
- `backend/app/main.py` → `GET /endpoints/drift` (`DriftItem` response model).
- `backend/tests/test_drift.py` → 5 scenario tests built inside a transaction that is rolled back (no test rows left behind), plus an API shape test.

```
49 passed, 1 warning
6 drifting
  auth-svc-09-2.prod.example.internal issued 755 served 754 synthetic
  logistics-svc-17-1.prod.example.internal issued 549 served 548 synthetic
  pharmacy-svc-17-2.dev.example.internal issued 440 served 439 synthetic
  platform-svc-11-1.prod.example.internal issued 879 served 878 synthetic
  platform-svc-15-1.prod.example.internal issued 904 served 903 synthetic
  search-svc-12-2.staging.example.internal issued 643 served 642 synthetic
```
Finding: these 6 are exactly the ~3% "drift" endpoints `seed_data.py` creates on purpose (served = the previous cert). `web.lab.local` is not drifting.

## 5. 6.5: simulated renew_failed (done before Ansible was installed: failure happens before deploy)

How the challenge was broken safely: nginx's worker runs as uid 101; the ACME client runs as uid 1000 (the folder's owner). `chmod 700` on `acme-webroot/.well-known` lets the client write the token but stops nginx reading it.

```bash
chmod 700 acme-webroot/.well-known
# probe from inside Docker:
wget -qO- http://web.lab.local/.well-known/acme-challenge/probe
#   wget: server returned error: HTTP/1.1 404 Not Found
scripts/acme_cert.sh renew; echo "exit=$?"
```
```
served before: serial=A7809CB9F1135B349D9B086366ABC541

== 0. Prepare: empty staging folder, archive the current PUBLIC cert
current serial: A7809CB9F1135B349D9B086366ABC541 (archived to pki/archive/web-A7809CB9F1135B349D9B086366ABC541.crt)

== 1. Get a certificate over ACME (http-01 via nginx's webroot)
✔ Provisioner: acme (ACME)
Using Webroot Mode HTTP challenge to validate web.lab.local ........... Error!

Unable to validate challenge: The server could not connect to validation target

ACME FAILED: Unable to validate challenge: The server could not connect to validation target

== Record renew_failed (the OLD cert keeps serving; nothing was deployed)
recorded 'renew_failed' for cert #934 (still being served)
exit=1
served after:  serial=A7809CB9F1135B349D9B086366ABC541
```
Finding: step-ca reports a 404 on the token as "could not connect to validation target". That message doesn't mean the network is down; check the webroot path and permissions too.

Restored, then re-probed:
```bash
chmod 755 acme-webroot/.well-known
wget -qO- http://web.lab.local/.well-known/acme-challenge/probe     # -> probe
```
`GET /certificates/934` events (newest first):
```
939 renew_failed 2026-11-29T04:39:49Z  ACME order failed: Unable to validate challenge: The server could not connect to validation target
938 deployed     2026-11-28T22:00:24Z  nginx reloaded
937 renewed      2026-11-28T21:59:14Z
```

## 6. 6.3 + 6.5 (part 2): real renewal, deployed by Ansible

```bash
ls -i pki/live/web.crt                 # 51710
scripts/acme_cert.sh renew
ls -i pki/live/web.crt                 # 110823  <- Ansible replaced the file (new inode)
```
```
== 2. ... serial=6CA84E065292ED4F5EFC70CDE093E3AE  notBefore=Nov 29 04:54:25 2026 GMT  notAfter=Nov 30 04:55:25 2026 GMT
pki/acme-out/web.crt: OK
key matches certificate

== 3. Deploy with Ansible (copies into pki/live, reloads nginx only if something changed)
TASK [Make sure the staged certificate and key exist] ... ok (web.crt), ok (web.key)
TASK [Live folder exists, only my user can open it] ... ok
TASK [Install private key (mode 0600, never shown)] ... changed
TASK [Install certificate (leaf + intermediate, public)] ... changed
RUNNING HANDLER [Test nginx config and certificate files] ... ok
RUNNING HANDLER [Reload nginx] ... changed
PLAY RECAP  localhost : ok=6  changed=3  unreachable=0  failed=0

served serial: 6CA84E065292ED4F5EFC70CDE093E3AE
== 4. web.lab.local:443  cert #946  serial 6ca84e065292...  expires 2026-11-30 04:55 UTC  verify: ok
== 5. recorded issuance (acme) + 'renewed' for cert #946 / recorded 'deployed' for cert #946
== Done: A7809CB9F1135B349D9B086366ABC541 -> 6CA84E065292ED4F5EFC70CDE093E3AE
exit=0
```
Finding: the inode changed (51710 → 110823) and nginx still serves the new cert. That's the folder mount working. With the old single-file mounts, this exact run would have reloaded nginx and kept serving #934.

File modes after Ansible: `600 pki/live/web.key`, `644 pki/live/web.crt` (inside `pki/live/`, mode 700).

Idempotency: running the playbook again with nothing new:
```bash
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook -i ansible/inventory.ini ansible/deploy_cert.yml
```
```
TASK [Install private key (mode 0600, never shown)] ... ok
TASK [Install certificate (leaf + intermediate, public)] ... ok
PLAY RECAP  localhost : ok=4  changed=0  unreachable=0  failed=0
```
No `RUNNING HANDLER` lines, so no `nginx -t` and no reload. (A `grep` of `docker compose logs web` for reload lines returned 0, but that proves nothing: nginx prints "signal process started" to the `exec` caller, not the container log.)

## 7. 6.4 (part 2): drift demo for real

Create drift: issue, record, scan, but don't deploy.
```bash
scripts/acme_cert.sh issue-only
curl -s http://127.0.0.1:8000/endpoints/drift
```
```
== 3. (issue-only) Record the issuance WITHOUT deploying, then scan
recorded issuance (acme) + 'renewed' for cert #948
web.lab.local:443  cert #946  serial 6ca84e065292...  expires 2026-11-30 04:55 UTC  verify: ok
== Issued E2C79FCA3E491AF18271D290F6E658E2 but nginx still serves 6CA84E065292ED4F5EFC70CDE093E3AE: this is drift.

7 drifting in total
{ "endpoint_id": 1, "hostname": "web.lab.local", "port": 443, "team": "platform",
  "issued_cert_id": 948, "issued_serial": "e2c79fca3e491af18271d290f6e658e2", "issued_at": "2026-11-29T04:55:06Z",
  "served_cert_id": 946, "served_serial": "6ca84e065292ed4f5efc70cde093e3ae", "observed_at": "2026-11-29T04:56:15.113739Z",
  "served_not_after": "2026-11-30T04:55:25Z", "is_synthetic": false }
```
Fix it: deploy with Ansible, scan, record.
```bash
scripts/acme_cert.sh deploy
curl -s http://127.0.0.1:8000/endpoints/drift
```
```
TASK [Install private key ...] changed / TASK [Install certificate ...] changed
RUNNING HANDLER [Test nginx config ...] ok / RUNNING HANDLER [Reload nginx] changed
PLAY RECAP  localhost : ok=6  changed=3  failed=0
served serial: E2C79FCA3E491AF18271D290F6E658E2
web.lab.local:443  cert #948  serial e2c79fca3e49...  expires 2026-11-30 04:56 UTC  verify: ok
recorded 'deployed' for cert #948
== Done: 6CA84E065292ED4F5EFC70CDE093E3AE -> E2C79FCA3E491AF18271D290F6E658E2

6 drifting in total; 0 real: []      <- web.lab.local gone; only the 6 synthetic ones remain
```

## 8. 6.6: clean rebuild with init_lab.sh under `-p lab-test`

Why a separate copy: running a second project from the SAME folder would share `./pki` and `.env` (bind mounts are folders on disk, not volumes). A fresh CA there would overwrite the main lab's `pki/root_ca.crt` and live cert. So the test ran in a throwaway copy holding only the files git would commit (no `.env`, no `pki/`, no keys).

```bash
T=<scratchpad>/lab-test
git ls-files -co --exclude-standard -z | xargs -0 cp --parents -t "$T"   # tracked + new, not ignored
ls -A "$T"            # .env.example .gitignore README.md acme-webroot ansible backend db docker-compose.yml docs hsm-lab scripts web
                      # (no pki/: good) (no .env: good), no *.key / *.pem
```
Free the ports by stopping (NOT removing) the main stack:
```bash
docker compose stop          # main project, run in ~/cert-lifecycle-lab
#   cert-lifecycle-lab-{api,ca,db,web}-1: exited
#   volumes still present: cert-lifecycle-lab_pgdata, cert-lifecycle-lab_stepca
```
Build from nothing:
```bash
cd "$T" && export COMPOSE_PROJECT_NAME=lab-test && scripts/init_lab.sh
```
```
== 0. Tools                          ok (compose project: lab-test)
== 1. .env                           created .env with 5 variables (mode 600)
== 2. Folders                        ok
== 3. Start db + ca                  Image lab-test-api Built / Image lab-test-scanner Built
== 4. Root CA certificate            subject=O = Cert Lab, CN = Cert Lab Root CA
                                     sha256 Fingerprint=DF:65:8E:0F:31:C7:E4:19:...
== 5. Schema + the real lab endpoint ok
== 6. Synthetic data                 Seeded 922 synthetic certificates.
== 7. Bootstrap certificate          created a self-signed bootstrap cert (the key was written to pki/live/web.key, not shown)
== 8. Start web + api                api/ca/db healthy, web up, all on 127.0.0.1
== 9. First real certificate via ACME
     current serial: 5374F58D91F288F032198218338243EAA410B21D   <- the self-signed bootstrap
     ... Using Webroot Mode HTTP challenge to validate web.lab.local . done!
     serial=B942FA957C4C60FA5381F31E916D982A  notAfter=Nov 30 04:58:23 2026 GMT
     PLAY RECAP localhost : ok=6 changed=3 failed=0
     served serial: B942FA957C4C60FA5381F31E916D982A
     web.lab.local:443  cert #923  serial b942fa957c4c...  verify: ok
     recorded issuance (acme) + 'issued' for cert #923 / recorded 'deployed' for cert #923
== 10. Final check                   Hello from web.lab.local over HTTPS
                                     {"status":"ok","db":"ok"}
exit=0
```
Second run (idempotency): every step skipped what was done.
```
.env exists; keeping it
Already seeded (922 synthetic certificates). Use --reset to rebuild.
pki/live/web.crt exists; keeping it
pki/live/web.crt already chains to our root; not issuing
exit=0
```
Rebuilt inventory counts: `services 145 | endpoints 184 | certificates 923 | issuances 923 | observations 184 | lifecycle_events 933` (922 synthetic + the real ACME cert; 931 seed events + issued + deployed). Same shape as Step 3.

Proof it was a different CA: `lab-test root: DF:65:8E:0F:31:C7:E4:19...` vs `main root: 99:DB:37:90:53:59:AC:40...`

Teardown, ONLY the test project (flag re-read first: `-p lab-test`):
```bash
docker compose -p lab-test down -v --rmi local      # run in the copy folder
docker image rm lab-test-scanner:latest             # tools-profile image isn't removed by down
rm -rf "$T"                                         # the copy, incl. its throwaway .env and dead CA's pki/
```
```
volumes BEFORE: cert-lifecycle-lab_pgdata  cert-lifecycle-lab_stepca  lab-test_pgdata  lab-test_stepca
Removed: lab-test-{ca,web,api,db}-1, Volume lab-test_pgdata, Volume lab-test_stepca, Image lab-test-api:latest, Network lab-test_default
volumes AFTER:  cert-lifecycle-lab_pgdata  cert-lifecycle-lab_stepca
```
Restore the main stack:
```bash
docker compose up -d --wait
```
```
cert-lifecycle-lab-{api,ca,db}-1 healthy, web up, all on 127.0.0.1
serial=E2C79FCA3E491AF18271D290F6E658E2   notAfter=Nov 30 04:56:06 2026 GMT    <- cert #948 (newer than #934)
Hello from web.lab.local over HTTPS
web.lab.local:443  cert #948  serial e2c79fca3e49...  expires 2026-11-30 04:56 UTC  verify: ok
drift: 6 total, 0 real
```
Tests: `cd backend && ../.venv/bin/python -m pytest -q` → `49 passed, 1 warning`.

## 9. What changed (files)

| File | Change |
|---|---|
| `docker-compose.yml` | `web` mounts `./pki/live` folder instead of two single files |
| `web/nginx.conf` | comment only (paths unchanged) |
| `ansible/inventory.ini`, `ansible/ansible.cfg`, `ansible/deploy_cert.yml` | new: deploy playbook with `no_log` key task + `nginx -t` → reload handlers |
| `scripts/acme_cert.sh` | live paths → `pki/live/`; deploy via Ansible; modes `issue-only` + `deploy`; records `renew_failed` on ACME failure; staged files kept for idempotent reruns |
| `backend/app/record_issuance.py` | `--event renew_failed`, `--deployed-only` |
| `backend/app/queries.sql`, `backend/app/main.py` | `endpoint_drift` query + `GET /endpoints/drift` |
| `backend/tests/test_drift.py` | new: 6 drift tests (rolled-back scenarios + API shape) |
| `scripts/init_lab.sh`, `db/lab_endpoints.sql` | new: rebuild from nothing; real endpoint as idempotent SQL |
| `scripts/seed_data.py` | honours `DB_HOST` (default `127.0.0.1`, unchanged) |
| docs | decisions (Step 6), ai-log, README, this log |

Changes to Steps 1–5 behavior: live cert/key moved `pki/` → `pki/live/` (folder mount); staged key no longer deleted after deploy; `seed_data.py` reads `DB_HOST`.

## 10. Checklist

| Done-when | Result | Evidence |
|---|---|---|
| 6.1 Ansible in WSL, localhost inventory | PASS | ansible-core 2.16.3; `inventory.ini` with `ansible_connection=local` |
| 6.2 playbook copies cert + key, 0600 key, `no_log`, reload only on change | PASS | renewal: `changed=3` + both handlers; rerun: `changed=0`, no handlers |
| 6.2 inode gotcha fixed with a folder mount | PASS | inode 51710 → 110823, served serial = new serial |
| 6.3 ACME → Ansible → verify serial → scan → record | PASS | `renew` run: #934 → #946, `verify: ok`, `renewed` + `deployed` recorded |
| 6.4 `GET /endpoints/drift` + tests | PASS | 6 new tests; 49 passed |
| 6.4 real drift demo (flagged, then cleared) | PASS | `issue-only` → web.lab.local issued 948 / served 946; `deploy` → 0 real |
| 6.5 `renew_failed` recorded, exit ≠ 0, old cert keeps serving | PASS | event 939; `exit=1`; served serial unchanged |
| 6.5 restore + successful renewal | PASS | `chmod 755`, probe ok; renewal to #946 |
| 6.6 `init_lab.sh` from nothing under `-p lab-test` | PASS | fresh CA (different root), 922 seeded, ACME cert, `exit=0`; rerun idempotent |
| 6.6 main stack untouched + restored | PASS | main volumes present before/after; serves #948 |
| No secrets printed / staged | PASS | see commit check below |
