#!/usr/bin/env bash
# Issue or renew web.lab.local's certificate over ACME (http-01), deploy it to
# nginx with Ansible, prove nginx serves it, scan it, and record it.
#
# Usage (from anywhere in the repo):
#   scripts/acme_cert.sh issue        # first ACME cert:  get -> deploy -> scan -> record 'issued'
#   scripts/acme_cert.sh renew        # every later one:  get -> deploy -> scan -> record 'renewed'
#   scripts/acme_cert.sh issue-only   # get -> record 'renewed' -> scan, but DON'T deploy (drift demo)
#   scripts/acme_cert.sh deploy       # deploy what issue-only staged -> scan -> record 'deployed'
#
# ACME has no separate "renew" call: renewing = ordering a brand-new cert (with
# a brand-new key) before the old one runs out.
#
# If the ACME order fails, the script records 'renew_failed' against the cert
# that is still being served, deploys nothing, and exits with status 1.
#
# Prints PUBLIC certificate details only. The private key is never printed.

set -euo pipefail                        # stop on any error, unset variable, or failed pipe
cd "$(dirname "$0")/.."                  # run from the repo root so relative paths work

MODE="${1:-}"
case "$MODE" in
  issue)      EVENT=issued;  DO_ISSUE=1; DO_DEPLOY=1 ;;
  renew)      EVENT=renewed; DO_ISSUE=1; DO_DEPLOY=1 ;;
  issue-only) EVENT=renewed; DO_ISSUE=1; DO_DEPLOY=0 ;;
  deploy)     EVENT=;        DO_ISSUE=0; DO_DEPLOY=1 ;;
  *) echo "usage: $0 issue|renew|issue-only|deploy" >&2; exit 2 ;;
esac

ROOT=pki/root_ca.crt
LIVE_CRT=pki/live/web.crt                # what nginx serves (./pki/live is mounted as a folder)
NEW_CRT=pki/acme-out/web.crt             # staging: the ACME client writes here, Ansible deploys from here
NEW_KEY=pki/acme-out/web.key
WEB_PORT="${WEB_PORT:-8443}"             # host port nginx's 443 is published on

step() { echo; echo "== $*"; }
show_cert() {   # public fields only
  openssl x509 -in "$1" -noout -subject -issuer -serial -startdate -enddate
}
# Run record_issuance inside the scanner container with ONE public cert mounted read-only.
record() {
  local cert="$1"; shift
  docker compose run --rm -T -v "$PWD/$cert:/certs/web.crt:ro" scanner \
    python -m app.record_issuance --cert /certs/web.crt --method acme "$@"
}

# ---------------------------------------------------------------------------
if [ "$DO_ISSUE" = 1 ]; then
  step "0. Prepare: empty staging folder, archive the current PUBLIC cert"
  # Folders must exist BEFORE Docker mounts them, or Docker creates them owned by root.
  mkdir -p pki/acme-out pki/archive pki/live acme-webroot
  chmod 700 pki/acme-out pki/live
  rm -f "$NEW_CRT" "$NEW_KEY"            # never deploy a leftover from an earlier run
  OLD_SERIAL=$(openssl x509 -in "$LIVE_CRT" -noout -serial | cut -d= -f2)
  cp "$LIVE_CRT" "pki/archive/web-$OLD_SERIAL.crt"   # public cert only, for before/after comparison
  echo "current serial: $OLD_SERIAL (archived to pki/archive/web-$OLD_SERIAL.crt)"

  step "1. Get a certificate over ACME (http-01 via nginx's webroot)"
  # The acme service (docker-compose.yml) runs step-cli, which:
  #   - creates an ACME account and an order for web.lab.local at https://ca:9000
  #   - writes the challenge token into ./acme-webroot
  #   - step-ca fetches http://web.lab.local/.well-known/acme-challenge/<token>
  #     from nginx over the Docker network: proof we control web.lab.local
  #   - generates a NEW key pair, sends a CSR (public key only), gets the cert
  # It trusts only our root (--root), so it can't be tricked by a fake CA.
  # `if !` catches the failure ourselves instead of letting set -e exit silently.
  # (grep -v exits 1 if it filters out every line; `|| true` stops that from
  #  looking like an ACME failure. pipefail still reports docker's own failure.)
  if ! docker compose run --rm -T acme 2>&1 | tee pki/acme-out/acme.log | { grep -v '^ Container' || true; }; then
    REASON=$(grep -v '^ Container' pki/acme-out/acme.log | grep -v '^\s*$' | tail -n 1 | cut -c1-200)
    echo
    echo "ACME FAILED: $REASON" >&2
    rm -f "$NEW_CRT" "$NEW_KEY"          # nothing half-finished may be deployed later
    step "Record renew_failed (the OLD cert keeps serving; nothing was deployed)"
    record "$LIVE_CRT" --event renew_failed --details "ACME order failed: $REASON"
    exit 1
  fi
else
  OLD_SERIAL=$(openssl x509 -in "$LIVE_CRT" -noout -serial | cut -d= -f2)
  [ -f "$NEW_CRT" ] && [ -f "$NEW_KEY" ] || { echo "nothing staged in pki/acme-out; run issue-only first" >&2; exit 1; }
fi

# ---------------------------------------------------------------------------
step "2. Inspect the staged certificate (public info only) and sanity-check it"
show_cert "$NEW_CRT"
NEW_SERIAL=$(openssl x509 -in "$NEW_CRT" -noout -serial | cut -d= -f2)
# Chain check: leaf -> intermediate (in the same file) -> our root.
openssl verify -CAfile "$ROOT" -untrusted "$NEW_CRT" "$NEW_CRT"
# Key/cert match: compare a HASH of the public key from each (the key itself is never shown).
CERT_PUB=$(openssl x509 -in "$NEW_CRT" -noout -pubkey | sha256sum)
KEY_PUB=$(openssl pkey -in "$NEW_KEY" -pubout | sha256sum)
[ "$CERT_PUB" = "$KEY_PUB" ] || { echo "key does not match cert; NOT deploying" >&2; exit 1; }
echo "key matches certificate"

# ---------------------------------------------------------------------------
if [ "$DO_DEPLOY" = 0 ]; then
  step "3. (issue-only) Record the issuance WITHOUT deploying, then scan"
  record "$NEW_CRT" --event "$EVENT"
  docker compose run --rm -T scanner
  step "Issued $NEW_SERIAL but nginx still serves $OLD_SERIAL: this is drift."
  echo "See it:  curl -s http://127.0.0.1:8000/endpoints/drift"
  echo "Fix it:  scripts/acme_cert.sh deploy"
  exit 0
fi

step "3. Deploy with Ansible (copies into pki/live, reloads nginx only if something changed)"
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook -i ansible/inventory.ini ansible/deploy_cert.yml
sleep 1                                  # give the new nginx workers a moment

# Did it work? Ask nginx what it serves NOW (verified against our root).
# "Ansible said changed" is not proof; what's on the wire is.
SERVED_SERIAL=$(openssl s_client -connect "127.0.0.1:$WEB_PORT" -servername web.lab.local \
  -CAfile "$ROOT" -verify_return_error </dev/null 2>/dev/null \
  | openssl x509 -noout -serial | cut -d= -f2)
echo "served serial: $SERVED_SERIAL"
if [ "$SERVED_SERIAL" != "$NEW_SERIAL" ]; then
  echo "DRIFT: issued $NEW_SERIAL but nginx serves $SERVED_SERIAL. Not recording 'deployed'." >&2
  exit 1
fi

# ---------------------------------------------------------------------------
step "4. Scan: the scanner records what web.lab.local:443 actually serves"
docker compose run --rm -T scanner

# ---------------------------------------------------------------------------
step "5. Record in the inventory (issuances + lifecycle_events)"
if [ "$MODE" = deploy ]; then
  record "$NEW_CRT" --deployed-only        # the issuance was recorded by issue-only
else
  record "$NEW_CRT" --event "$EVENT" --deployed
fi

step "Done: $OLD_SERIAL -> $NEW_SERIAL"
