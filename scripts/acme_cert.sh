#!/usr/bin/env bash
# Issue or renew web.lab.local's certificate over ACME (http-01), deploy it to
# nginx, prove nginx serves it, scan it, and record it in the inventory.
#
# Usage (from anywhere in the repo):
#   scripts/acme_cert.sh issue     # first ACME certificate  -> event 'issued'
#   scripts/acme_cert.sh renew     # every later one          -> event 'renewed'
#
# ACME has no separate "renew" call: renewing = ordering a brand-new cert (with
# a brand-new key) before the old one runs out. The only difference between the
# two modes here is the event name we log.
#
# Prints PUBLIC certificate details only. The private key is never printed.

set -euo pipefail                        # stop on any error, unset variable, or failed pipe
cd "$(dirname "$0")/.."                  # run from the repo root so relative paths work

MODE="${1:-}"
case "$MODE" in
  issue) EVENT=issued ;;
  renew) EVENT=renewed ;;
  *) echo "usage: $0 issue|renew" >&2; exit 2 ;;
esac

ROOT=pki/root_ca.crt
LIVE_CRT=pki/web.crt                     # what nginx serves (bind-mounted into the container)
LIVE_KEY=pki/web.key
NEW_CRT=pki/acme-out/web.crt             # staging: the ACME client writes here first
NEW_KEY=pki/acme-out/web.key

step() { echo; echo "== $*"; }
show_cert() {   # public fields only
  openssl x509 -in "$1" -noout -subject -issuer -serial -startdate -enddate
}

# ---------------------------------------------------------------------------
step "0. Prepare: empty staging folder, archive the current PUBLIC cert"
# Folders must exist BEFORE Docker mounts them, or Docker creates them owned by root.
mkdir -p pki/acme-out pki/archive acme-webroot
chmod 700 pki/acme-out
rm -f "$NEW_CRT" "$NEW_KEY"              # never deploy a leftover from an earlier run
OLD_SERIAL=$(openssl x509 -in "$LIVE_CRT" -noout -serial | cut -d= -f2)
cp "$LIVE_CRT" "pki/archive/web-$OLD_SERIAL.crt"   # public cert only, for before/after comparison
echo "current serial: $OLD_SERIAL (archived to pki/archive/web-$OLD_SERIAL.crt)"

# ---------------------------------------------------------------------------
step "1. Get a certificate over ACME (http-01 via nginx's webroot)"
# The acme service (docker-compose.yml) runs step-cli, which:
#   - creates an ACME account and an order for web.lab.local at https://ca:9000
#   - writes the challenge token into ./acme-webroot
#   - step-ca fetches http://web.lab.local/.well-known/acme-challenge/<token>
#     from nginx over the Docker network: proof we control web.lab.local
#   - generates a NEW key pair, sends a CSR (public key only), gets the cert
# It trusts only our root (--root), so it can't be tricked by a fake CA.
docker compose run --rm -T acme

# ---------------------------------------------------------------------------
step "2. Inspect the new certificate (public info only) and sanity-check it"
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
step "3. Deploy: copy into place, then reload nginx"
# cp writes INTO the existing files (same inode). nginx's container mounts
# these single files; if we replaced them with new files (mv / rename), the
# container would keep seeing the OLD files and keep serving the old cert.
cp "$NEW_KEY" "$LIVE_KEY"
cp "$NEW_CRT" "$LIVE_CRT"
chmod 600 "$LIVE_KEY"
rm -f "$NEW_KEY"                         # don't leave a second copy of the key lying around
docker compose exec -T web nginx -t      # check the config + files load BEFORE reloading
# reload, not restart: nginx starts new workers with the new cert while old
# workers finish their open connections. No dropped requests, no downtime.
# If the new files were broken, the old workers keep running.
docker compose exec -T web nginx -s reload
sleep 1                                  # give the new workers a moment

# Did it work? Ask nginx what it serves NOW (verified against our root).
SERVED_SERIAL=$(openssl s_client -connect 127.0.0.1:8443 -servername web.lab.local \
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
step "5. Record the issuance in the inventory (issuances + lifecycle_events)"
# Reads the PUBLIC cert only (mounted read-only); writes issuance, '$EVENT' and 'deployed'.
docker compose run --rm -T -v "$PWD/$LIVE_CRT:/certs/web.crt:ro" scanner \
  python -m app.record_issuance --cert /certs/web.crt --method acme --event "$EVENT" --deployed

step "Done: $OLD_SERIAL -> $NEW_SERIAL"
