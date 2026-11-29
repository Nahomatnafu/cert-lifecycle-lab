#!/usr/bin/env bash
# SoftHSM2 lab: prove a private key can SIGN without ever being READABLE.
#
#   hsm-lab/run.sh
#
# Builds a FRESH token each run (the old token and its key are deleted):
#   1. init a token labeled lab-ca (new random SO-PIN + user PIN in .pins)
#   2. generate an EC P-256 key pair INSIDE the token: sensitive, non-extractable
#   3. sign a small file with the token's private key
#   4. export the PUBLIC key and verify the signature with openssl
#   5. try to export the PRIVATE key (read it, or wrap it) -> the token refuses;
#      an extractable control key shows the same wrap call succeeds
#   6. list the objects in the token
#
# Terms: PKCS#11 = the standard API for talking to HSMs and smart cards.
#   token = one virtual HSM. slot = where a token "sits".
#   SO-PIN = Security Officer PIN (admin: init / reset the token).
#   user PIN = needed to USE the private key.
#
# Never prints the PINs. Limitation: pkcs11-tool and softhsm2-util only take
# PINs as command-line arguments, so while each command runs they are visible
# to `ps` on this machine. Fine for a single-user lab laptop; real HSMs use a
# PIN pad, smart card or credential agent instead.

set -euo pipefail
cd "$(dirname "$0")"                       # everything below is relative to hsm-lab/

MODULE=/usr/lib/softhsm/libsofthsm2.so     # SoftHSM's PKCS#11 library (what apps load)
LABEL=lab-ca                               # token label
KEY_ID=01                                  # object id, links the private + public key
KEY_LABEL=lab-ca-signing-key

step() { echo; echo "== $*"; }
p11() { pkcs11-tool --module "$MODULE" --token-label "$LABEL" "$@"; }

[ -x ../.venv/bin/python ] && ../.venv/bin/python -c 'import pkcs11' 2>/dev/null \
  || { echo "missing python-pkcs11: .venv/bin/pip install -r hsm-lab/requirements.txt" >&2; exit 1; }
for tool in softhsm2-util pkcs11-tool openssl python3; do
  command -v "$tool" >/dev/null || { echo "missing: $tool (sudo apt install softhsm2 opensc)" >&2; exit 1; }
done

# ---------------------------------------------------------------------------
step "0. Private token store inside hsm-lab/ (git-ignored), fresh PINs"
# SoftHSM normally keeps tokens in /var/lib/softhsm (root-owned). SOFTHSM2_CONF
# points it at our own config, which points at our own folder instead.
rm -rf tokens out .pins                    # fresh lab every run: old token + key are gone
mkdir -p tokens out
chmod 700 tokens
cat > softhsm2.conf <<EOF
directories.tokendir = $PWD/tokens
objectstore.backend = file
log.level = ERROR
slots.removable = false
EOF
export SOFTHSM2_CONF="$PWD/softhsm2.conf"

# PINs generated straight into a mode-600 file, never shown.
( umask 077
  python3 -c 'import secrets
print("SO_PIN=" + secrets.token_urlsafe(16))
print("USER_PIN=" + secrets.token_urlsafe(16))' > .pins )
# shellcheck source=/dev/null
. ./.pins                                  # loads SO_PIN and USER_PIN into this script only
echo "token dir: hsm-lab/tokens (mode $(stat -c %a tokens)); PINs in hsm-lab/.pins (mode $(stat -c %a .pins)), not shown"

# ---------------------------------------------------------------------------
step "1. Initialize a token labeled '$LABEL'"
# --free: use the first empty slot. Sets the SO-PIN and the user PIN.
softhsm2-util --init-token --free --label "$LABEL" --so-pin "$SO_PIN" --pin "$USER_PIN" \
  | sed -E 's/[0-9]{6,}/<slot-id>/'          # slot ids are long random numbers; hide the noise
softhsm2-util --show-slots | grep -E '^\s+Token info:|^\s+Label:' | grep -B1 "$LABEL" | grep -v -- '^--'

# ---------------------------------------------------------------------------
step "2. Generate an EC P-256 key pair INSIDE the token"
# The private key is created by the token and never exists outside it.
#   --sensitive : CKA_SENSITIVE=true  -> its value can never be revealed in plaintext
#   (no --extractable) -> CKA_EXTRACTABLE=false -> it can't leave, not even wrapped
#   --private   : CKA_PRIVATE=true    -> invisible until you log in with the user PIN
#                 (pkcs11-tool sets it on BOTH halves, so step 4 logs in to read the public key)
#   --usage-sign: turn ON sign (private) / verify (public). pkcs11-tool can only turn
#                 usage flags on, never off, so SoftHSM's other defaults (decrypt,
#                 unwrap, ...) stay on too; the listing in step 2 shows them.
p11 --login --pin "$USER_PIN" --keypairgen --key-type EC:prime256v1 \
    --id "$KEY_ID" --label "$KEY_LABEL" --usage-sign --sensitive --private

# ---------------------------------------------------------------------------
step "3. Sign a small file with the token's private key"
echo "Cert Lab: signed inside SoftHSM on $(date -u +%Y-%m-%dT%H:%M:%SZ)" > out/data.txt
# SoftHSM 2.6.1 offers only raw ECDSA (CKM_ECDSA): it signs a HASH we give it,
# it doesn't hash the data itself (ECDSA-SHA256 -> CKR_MECHANISM_INVALID). So:
#   hash on the host with openssl, sign the 32-byte hash inside the token.
# The result is a normal ECDSA-with-SHA-256 signature. Hashing outside is fine:
# the hash isn't secret; only the private key is, and it stays in the token.
# --signature-format openssl: DER-encoded (r, s), the format `openssl dgst` expects.
openssl dgst -sha256 -binary out/data.txt > out/data.sha256
p11 --login --pin "$USER_PIN" --sign --id "$KEY_ID" --mechanism ECDSA \
    --signature-format openssl --input-file out/data.sha256 --output-file out/data.sig
echo "data:      out/data.txt ($(wc -c < out/data.txt) bytes)"
echo "signature: out/data.sig ($(wc -c < out/data.sig) bytes, DER)"

# ---------------------------------------------------------------------------
step "4. Export the PUBLIC key and verify the signature with openssl (no HSM involved)"
# Public keys are meant to be shared; exporting one is normal and allowed.
# --login only because --private hid the public half too (see step 2).
p11 --login --pin "$USER_PIN" --read-object --type pubkey --id "$KEY_ID" --output-file out/pub.der
openssl pkey -pubin -inform DER -in out/pub.der -out out/pub.pem
openssl pkey -pubin -in out/pub.pem -noout -text | head -1
openssl dgst -sha256 -verify out/pub.pem -signature out/data.sig out/data.txt
# Negative check: change one byte of the data -> verification must fail.
sed 's/Cert Lab/Cert Lab!/' out/data.txt > out/tampered.txt
if openssl dgst -sha256 -verify out/pub.pem -signature out/data.sig out/tampered.txt >/dev/null 2>&1; then
  echo "UNEXPECTED: tampered data verified" >&2; exit 1
fi
echo "tampered copy: Verification Failure (as expected)"

# ---------------------------------------------------------------------------
step "5. Try to export the PRIVATE key: ask the TOKEN directly (it must refuse)"
# pkcs11-tool can't test this honestly: it refuses to read private keys by
# itself and can only wrap SECRET keys, so the token never gets asked.
# try_export.py (python-pkcs11) makes the real PKCS#11 calls instead.
# Two helper keys, created inside the token:
#   02 AES-256 wrapping key (sensitive): used to try "export encrypted" (wrap)
#   03 control EC key, sensitive but EXTRACTABLE: the same wrap call must
#      SUCCEED on it, proving the test works and the refusal for 01 is real.
p11 --login --pin "$USER_PIN" --keygen --key-type AES:32 --id 02 \
    --label lab-wrap-key --usage-wrap --sensitive > /dev/null
p11 --login --pin "$USER_PIN" --keypairgen --key-type EC:prime256v1 --id 03 \
    --label control-extractable --usage-sign --sensitive --extractable --private > /dev/null
echo "created: 02 lab-wrap-key (AES-256), 03 control-extractable (EC, extractable)"
PY=../.venv/bin/python                     # the project venv (pip install -r hsm-lab/requirements.txt)
"$PY" try_export.py

# ---------------------------------------------------------------------------
step "6. Objects in the token (after login, so private objects are visible too)"
p11 --login --pin "$USER_PIN" --list-objects

step "Done: the key signed, openssl verified with the public key, and the private key never left the token."
