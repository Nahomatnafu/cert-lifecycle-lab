#!/usr/bin/env bash
# Bring the whole lab up from nothing (a fresh clone), or check an existing
# lab. Safe to run again: every step skips what is already done.
#
#   scripts/init_lab.sh
#
# Steps: .env -> folders -> db + ca -> root CA -> schema -> lab endpoint ->
#        synthetic seed -> bootstrap cert -> web + api -> first ACME cert -> scan
#
# Needs: docker (with compose), openssl, python3, ansible-playbook.
# Prints no secrets: generated values go straight into .env (mode 600).

set -euo pipefail
cd "$(dirname "$0")/.."

step() { echo; echo "== $*"; }
compose() { docker compose "$@"; }     # honours COMPOSE_PROJECT_NAME / the folder name

# ---------------------------------------------------------------------------
step "0. Tools"
for tool in docker openssl python3 ansible-playbook; do
  command -v "$tool" >/dev/null || { echo "missing: $tool" >&2; exit 1; }
done
echo "ok (compose project: ${COMPOSE_PROJECT_NAME:-$(basename "$PWD")})"

# ---------------------------------------------------------------------------
step "1. .env (secrets generated straight into the file, never shown)"
if [ -f .env ]; then
  echo ".env exists; keeping it"
else
  # Copy .env.example, replacing every 'change-me' with a fresh random value.
  ( umask 077; python3 - <<'EOF'
import secrets
lines = []
for line in open(".env.example"):
    name, _, value = line.rstrip("\n").partition("=")
    if value == "change-me":
        value = secrets.token_urlsafe(32)
    lines.append(f"{name}={value}" if name else line.rstrip("\n"))
open(".env", "w").write("\n".join(lines) + "\n")
EOF
  )
  echo "created .env with $(grep -c '=' .env) variables (mode $(stat -c %a .env))"
fi

# ---------------------------------------------------------------------------
step "2. Folders (must exist BEFORE Docker mounts them, or Docker makes root-owned ones)"
mkdir -p pki/live pki/acme-out pki/archive acme-webroot
chmod 700 pki/live pki/acme-out
echo ok

# ---------------------------------------------------------------------------
step "3. Start db + ca and wait until healthy"
# The images for api/scanner are built now so later steps don't pause.
compose build -q api scanner
compose up -d --wait db ca

# ---------------------------------------------------------------------------
step "4. Root CA certificate (public) -> pki/root_ca.crt"
# step-ca created its root + intermediate on first start (inside its volume).
compose exec -T ca cat /home/step/certs/root_ca.crt > pki/root_ca.crt.new
if [ -f pki/root_ca.crt ] && ! cmp -s pki/root_ca.crt pki/root_ca.crt.new; then
  rm -f pki/root_ca.crt.new
  echo "pki/root_ca.crt does not match this CA's root. Refusing to overwrite it." >&2
  exit 1
fi
mv pki/root_ca.crt.new pki/root_ca.crt
openssl x509 -in pki/root_ca.crt -noout -subject -fingerprint -sha256

# ---------------------------------------------------------------------------
step "5. Schema + the real lab endpoint (both idempotent)"
psql_db() { compose exec -T db sh -c 'psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'; }
psql_db < db/schema.sql
psql_db < db/lab_endpoints.sql
echo ok

# ---------------------------------------------------------------------------
step "6. Synthetic data (seed_data.py refuses to seed twice)"
compose run --rm -T -v "$PWD/scripts:/scripts:ro" scanner python /scripts/seed_data.py 2>&1 \
  | { grep -v '^ Container' || true; }

# ---------------------------------------------------------------------------
step "7. Bootstrap certificate (only if nginx has nothing to serve yet)"
# Chicken and egg: nginx needs SOME cert to start, and ACME needs nginx running
# (to serve the http-01 token). So start with a throwaway self-signed cert,
# valid 1 day; step 9 replaces it with a real one from our CA.
if [ -f pki/live/web.crt ]; then
  echo "pki/live/web.crt exists; keeping it"
else
  ( umask 077
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 \
      -subj "/CN=web.lab.local bootstrap (self-signed)" \
      -keyout pki/live/web.key -out pki/live/web.crt 2>/dev/null )
  echo "created a self-signed bootstrap cert (the key was written to pki/live/web.key, not shown)"
fi

# ---------------------------------------------------------------------------
step "8. Start web + api"
compose up -d --wait web api
compose ps --format '{{.Service}}: {{.Status}} {{.Ports}}'

# ---------------------------------------------------------------------------
step "9. First real certificate via ACME (skipped if nginx already has one from our CA)"
if openssl verify -CAfile pki/root_ca.crt -untrusted pki/live/web.crt pki/live/web.crt >/dev/null 2>&1; then
  echo "pki/live/web.crt already chains to our root; not issuing"
else
  scripts/acme_cert.sh issue
fi

# ---------------------------------------------------------------------------
step "10. Final check"
curl -sS --cacert pki/root_ca.crt --resolve "web.lab.local:${WEB_PORT:-8443}:127.0.0.1" \
  "https://web.lab.local:${WEB_PORT:-8443}"
curl -sS http://127.0.0.1:8000/health; echo
step "Lab is up"
