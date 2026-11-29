# Step 8 run log: SoftHSM2 lab (Nov 29)

What was run, the real output (no secrets: PINs never printed; only public keys and error codes appear), what changed, and a pass/fail checklist. Commands run from `~/cert-lifecycle-lab` in WSL Ubuntu.

---

## 1. Tools (8.2)

Installed by me (needs sudo):
```bash
sudo apt install -y softhsm2 opensc
```
```
softhsm2 2.6.1     module: /usr/lib/softhsm/libsofthsm2.so
opensc 0.25.0~rc1  (provides pkcs11-tool)
```
Added later (no sudo), after pkcs11-tool turned out unable to test export honestly (§5):
```bash
.venv/bin/pip install --only-binary=:all: -r hsm-lab/requirements.txt     # python-pkcs11==0.10.1 (released 2026-10-20)
```

## 2. Ignores first (8.3), before any token or PIN existed

`hsm-lab/.gitignore`: `tokens/`, `.pins`, `softhsm2.conf`, `out/`.

```bash
git check-ignore -v hsm-lab/tokens/abc/token.object hsm-lab/.pins hsm-lab/softhsm2.conf hsm-lab/out/data.sig
```
```
IGNORED   hsm-lab/tokens/                    (hsm-lab/.gitignore:3:tokens/)
IGNORED   hsm-lab/tokens/abc/token.object    (hsm-lab/.gitignore:3:tokens/)
IGNORED   hsm-lab/.pins                      (hsm-lab/.gitignore:5:.pins)
IGNORED   hsm-lab/softhsm2.conf              (hsm-lab/.gitignore:7:softhsm2.conf)
IGNORED   hsm-lab/out/data.sig               (hsm-lab/.gitignore:9:out/)
tracked   hsm-lab/run.sh
tracked   hsm-lab/notes.md
```
Dummy files placed at the real paths → `git status` showed only `.gitignore` and `notes.md`. Dummies removed. (The re-check with the REAL files is in §7.)

## 3. Reading the installed pkcs11-tool's flags (not from memory)

```bash
pkcs11-tool 2>&1 | grep -E -- '--(keypairgen|sensitive|extractable|private|pin|signature-format|read-object|wrap)'
```
Key facts:
- `--sensitive` sets CKA_SENSITIVE; `--extractable` can only turn extraction **on**, so leaving it off = non-extractable.
- `-p, --pin <arg>  Supply User PIN on the command line (if used in scripts: careful!)`: no env/file option in 0.25, so PINs are passed as arguments (visible to `ps` while each command runs; documented in notes.md).

## 4. Getting run.sh to work: what failed and why

| Run | Failure | Cause | Fix |
|---|---|---|---|
| 1 | `C_SignInit failed: rv = CKR_MECHANISM_INVALID (0x70)` | SoftHSM 2.6.1 has no `ECDSA-SHA256`; `pkcs11-tool -M` lists only `ECDSA` (raw) and `ECDSA-KEY-PAIR-GEN` | hash with `openssl dgst -sha256 -binary`, sign the 32-byte hash with `--mechanism ECDSA` |
| 1 | (not an error) key usage showed `decrypt, sign, signRecover, unwrap` | `--usage-sign` only turns flags ON; SoftHSM defaults stay on | corrected my comment that said "nothing else" |
| 2 | `--read-object --type pubkey`: `error: object not found` | `--private` was applied to BOTH halves; the public key is invisible until login. Checked: no pubkey listed without login, listed with login | log in for the public-key export |
| 3 | script printed `UNEXPECTED: the token released the private key` | **false alarm in my script**: pkcs11-tool printed `sorry, reading private keys not (yet) supported` (48 bytes), wrote no file, and still exited 0; the script checked only the exit code | see §5 |

## 5. The important finding: a tool's refusal is not the token's refusal

Checked what run 3 actually returned, without printing key material:
```
export.log: 48 bytes, 1 line ("reading private keys not (yet) supported")
exit=0
output file: not created
```
So pkcs11-tool never asked the token. Second attempt, wrap (export encrypted) under an AES key, with an **extractable control key** to prove the test can succeed:
```bash
pkcs11-tool ... --wrap --id 02 --mechanism 0x210A --application-id 03   # control
pkcs11-tool ... --wrap --id 02 --mechanism 0x210A --application-id 01   # real key
```
```
== wrap key 03:  error: Secret key (to be wrapped) not found
== wrap key 01:  error: Secret key (to be wrapped) not found
```
Both failed the same way, including the control, so the test itself was broken: pkcs11-tool's `--wrap` only wraps **secret** keys. (`0x210A` = `CKM_AES_KEY_WRAP_PAD`, listed by `-M` as `mechtype-0x210A`.)

Stopped and explained (rule 8: two failures with one root cause). Decision: use `python-pkcs11` to make the real PKCS#11 calls (`C_GetAttributeValue(CKA_VALUE)` and `C_WrapKey`), in `hsm-lab/try_export.py`, keeping the extractable control key.

## 6. Final run (8.4)

```bash
hsm-lab/run.sh; echo "exit=$?"
```
```
== 0. Private token store inside hsm-lab/ (git-ignored), fresh PINs
token dir: hsm-lab/tokens (mode 700); PINs in hsm-lab/.pins (mode 600), not shown

== 1. Initialize a token labeled 'lab-ca'
Slot 0 has a free/uninitialized token.
The token has been initialized and is reassigned to slot <slot-id>
    Token info:
        Label:            lab-ca

== 2. Generate an EC P-256 key pair INSIDE the token
Key pair generated:
Private Key Object; EC
  label:      lab-ca-signing-key
  ID:         01
  Usage:      decrypt, sign, signRecover, unwrap
  Access:     sensitive, always sensitive, never extractable, local
Public Key Object; EC  EC_POINT 256 bits
  EC_POINT:   044104359d61c54f8970784870e3a6e695f5e0df62961b10f38187af9f58858f48a6ee4cf882d93d3e4a9b6576c1daed8dbb0958e81abe4c40bd034ad02c882334ab7b
  EC_PARAMS:  06082a8648ce3d030107 (OID 1.2.840.10045.3.1.7)
  label:      lab-ca-signing-key
  ID:         01
  Usage:      encrypt, verify, verifyRecover, wrap
  Access:     local

== 3. Sign a small file with the token's private key
Using signature algorithm ECDSA
data:      out/data.txt (56 bytes)
signature: out/data.sig (71 bytes, DER)

== 4. Export the PUBLIC key and verify the signature with openssl (no HSM involved)
Public-Key: (256 bit)
Verified OK
tampered copy: Verification Failure (as expected)

== 5. Try to export the PRIVATE key: ask the TOKEN directly (it must refuse)
created: 02 lab-wrap-key (AES-256), 03 control-extractable (EC, extractable)
key 01 lab-ca-signing-key (non-extractable)
    SENSITIVE=True, EXTRACTABLE=False, ALWAYS_SENSITIVE=True, NEVER_EXTRACTABLE=True, LOCAL=True
    read raw value : REFUSED by token: CKR_ATTRIBUTE_SENSITIVE
    wrap under AES : REFUSED by token: CKR_KEY_UNEXTRACTABLE
key 03 control-extractable (control)
    SENSITIVE=True, EXTRACTABLE=True, ALWAYS_SENSITIVE=True, NEVER_EXTRACTABLE=False, LOCAL=True
    read raw value : REFUSED by token: CKR_ATTRIBUTE_SENSITIVE
    wrap under AES : ALLOWED: token returned a 80-byte encrypted (wrapped) key

RESULT: as expected

== 6. Objects in the token (after login, so private objects are visible too)
Public Key Object; EC ... label: control-extractable  ID: 03  Access: local
Private Key Object; EC    label: lab-ca-signing-key   ID: 01  Usage: decrypt, sign, signRecover, unwrap
                                                              Access: sensitive, always sensitive, never extractable, local
Public Key Object; EC ... label: lab-ca-signing-key   ID: 01  Access: local
Private Key Object; EC    label: control-extractable  ID: 03  Access: sensitive, always sensitive, extractable, local
Secret Key Object; AES length 32  label: lab-wrap-key  ID: 02  Usage: encrypt, decrypt, sign, verify, wrap, unwrap
                                                              Access: sensitive, always sensitive, never extractable, local

== Done: the key signed, openssl verified with the public key, and the private key never left the token.
exit=0
```
(Lines like `warning: PKCS11 function C_GetAttributeValue(VALUE) failed: rv = CKR_ATTRIBUTE_SENSITIVE (0x11)` also appear in steps 5–6: that's pkcs11-tool trying to *display* the AES key's value and the token refusing. More of the same evidence.)

How to read the table in step 5:
- **Key 01** can be *used* (step 3 signed with it) but can't be read **or** exported even encrypted.
- **Key 03** (the control) can't be read in plaintext (sensitive) but **can** leave encrypted (extractable). The same wrap call that fails on 01 succeeds here, so 01's refusal comes from its attributes, not a broken test.
- The 80 wrapped bytes were counted and discarded, never written or printed.

## 7. Ignore check with the REAL files

```bash
git status --short --untracked-files=all hsm-lab/
git status --short --ignored --untracked-files=all hsm-lab/ | grep '^!!'
```
```
?? hsm-lab/.gitignore  ?? hsm-lab/notes.md  ?? hsm-lab/requirements.txt  ?? hsm-lab/run.sh  ?? hsm-lab/try_export.py
!! hsm-lab/.pins
!! hsm-lab/softhsm2.conf
!! hsm-lab/out/{data.sha256, data.sig, data.txt, pub.der, pub.pem, tampered.txt}
!! hsm-lab/tokens/20d82ca0-.../{token.object, token.lock, generation, 5 × <uuid>.object + .lock}
```

## 8. What changed (files)

| File | What it is |
|---|---|
| `hsm-lab/.gitignore` | ignores tokens/, .pins, softhsm2.conf, out/ |
| `hsm-lab/run.sh` | the 6-step lab, commented; fresh token every run |
| `hsm-lab/try_export.py` | asks the token directly to read / wrap the private key, with a control key |
| `hsm-lab/requirements.txt` | `python-pkcs11==0.10.1` (lab only) |
| `hsm-lab/notes.md` | how to run, findings, what a real HSM adds, where it sits in a PKI, why step-ca isn't wired to it |
| docs | decisions (Step 8), ai-log, README, this log, `walkthrough-steps-6-8.md` |

No changes to Steps 1–7 behavior.

## 9. Checklist

| Done-when | Result | Evidence |
|---|---|---|
| 8.1 separate `hsm-lab/`, step-ca not wired to the HSM (explained) | PASS | `notes.md` "Why the lab's step-ca key is not in an HSM" |
| 8.2 softhsm2 + opensc installed | PASS | softhsm2 2.6.1, opensc 0.25.0 |
| 8.3 token store in `hsm-lab/tokens/` via `SOFTHSM2_CONF`; PINs generated into git-ignored `.pins`, never printed | PASS | step 0 output (modes 700 / 600, "not shown"); §7 |
| 8.4 token `lab-ca` initialised | PASS | step 1 |
| 8.4 EC P-256 key generated inside, sensitive + non-extractable | PASS | `Access: sensitive, always sensitive, never extractable, local` |
| 8.4 sign with the token's key | PASS | 71-byte DER ECDSA signature |
| 8.4 export public key, verify with openssl | PASS | `Verified OK`; tampered copy fails |
| 8.4 private-key export refused (by the token) | PASS | `CKR_ATTRIBUTE_SENSITIVE` + `CKR_KEY_UNEXTRACTABLE`; control key wraps → test is valid |
| 8.4 list objects | PASS | step 6 |
| 8.5 notes.md: real-HSM features, PKI placement, Thales Luna, why not step-ca | PASS | `hsm-lab/notes.md` |
| tokens/ and .pins git-ignored (checked with real files before commit) | PASS | §7 |
