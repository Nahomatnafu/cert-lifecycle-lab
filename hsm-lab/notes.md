# HSM lab notes

## What this lab shows
`run.sh` uses **SoftHSM2** (a software program that behaves like an HSM through the standard **PKCS#11** interface; PKCS#11 = the C API that apps, CAs and tools use to talk to any HSM) to prove the core HSM idea: a private key can be **used** (to sign) without ever being **readable**. The key is generated inside the token, marked *sensitive* (its value may never be revealed) and *non-extractable* (it may never leave, not even encrypted), and the export attempt is refused by the token itself.

SoftHSM is a **teaching tool, not security**: its "token" is files in `hsm-lab/tokens/` protected by a PIN, on an ordinary disk. Anyone with root on this machine and the PIN could pull the key out of memory. The PKCS#11 calls and the attribute rules are real; the hardware protection is not.

## How to run it
```bash
sudo apt install -y softhsm2 opensc                   # once
.venv/bin/pip install -r hsm-lab/requirements.txt     # once: python-pkcs11 for try_export.py
hsm-lab/run.sh                                        # fresh token every run
```
Everything it creates is git-ignored: `tokens/` (the token store), `.pins` (SO-PIN + user PIN, mode 600), `softhsm2.conf` (has my home path), `out/` (data, signature, public key).

## What the lab found (worth explaining in an interview)
- **Sensitive ≠ non-extractable.** *Sensitive* = the key's value is never revealed in plaintext. *Extractable* = it may leave the token **encrypted** (wrapped) under another key, which is how HSMs back keys up to each other. The control key (sensitive, extractable) could not be read, but **could** be wrapped (80-byte blob). The real key (sensitive, non-extractable) could be neither: `CKR_ATTRIBUTE_SENSITIVE` and `CKR_KEY_UNEXTRACTABLE`. A CA signing key should be both.
- **The refusal must come from the token, not the tool.** `pkcs11-tool --read-object --type privkey` says "reading private keys not (yet) supported" and exits 0 *without asking the token*, and `--wrap` only wraps secret keys. A refusal by a client tool proves nothing (another program could ask). `try_export.py` makes the real PKCS#11 calls and prints the token's own return codes, with a control key to prove the test can succeed.
- **SoftHSM 2.6.1 supports only raw `ECDSA`**, not `ECDSA-SHA256` (`CKR_MECHANISM_INVALID`). So `run.sh` hashes the file with openssl and the token signs the 32-byte hash. The result is a standard ECDSA-with-SHA-256 signature that `openssl dgst -sha256 -verify` accepts. Hashing outside is normal: the hash isn't secret; the key is.
- **Usage flags can only be added by pkcs11-tool.** `--usage-sign` turned signing on, but SoftHSM's defaults (decrypt, unwrap…) stayed on too. A production key template sets every usage flag explicitly.
- **`--private` hid the public key too** (pkcs11-tool sets CKA_PRIVATE on both halves), so exporting the public key needs a login.
- **PINs on the command line.** pkcs11-tool and softhsm2-util only accept PINs as arguments, which `ps` can see while the command runs. Acceptable on a single-user lab laptop; real HSMs use PIN pads, smart cards (e.g. Luna PED keys) or credential agents.

## What a real HSM adds
- **The key never leaves the hardware.** Keys are generated, stored and used inside a tamper-resistant device; apps send data in and get signatures out.
- **Tamper resistance:** sensors, potting and meshes; opening the case or freezing the chip makes the device erase its keys (**zeroization**).
- **Certified assurance: FIPS 140-2 / 140-3** (U.S./Canadian standard for crypto modules). Levels 1–4: Level 2 = tamper *evidence* + role-based login; **Level 3** = tamper *response*, identity-based auth, keys can't leave in plaintext (the usual bar for CAs); Level 4 = protects against environmental attacks (voltage, temperature). FIPS 140-2 certificates are being retired in favour of 140-3. Also Common Criteria (EAL4+).
- **M-of-N (quorum) administration:** critical actions (activate the CA key, back up, change policy) need e.g. 3 of 5 key custodians, each with their own smart card/PIN. No single admin can misuse the root.
- **Audit:** signed, tamper-evident logs of every key use and admin action, for compliance (e.g. PCI DSS, WebTrust for CAs).
- **Controlled backup / HA:** keys cloned only to other HSMs of the same security domain (encrypted under a domain key), never to a file.
- **Performance:** thousands of signatures per second for issuing CAs and TLS offload.

## Where an HSM sits in a real PKI
- **Offline root CA:** root key in an HSM (often a small USB/PCIe one) in a machine with no network, kept in a safe. Powered on a few times a year in a recorded **key ceremony** (scripted, witnessed, M-of-N) to sign intermediate CA certs and CRLs.
- **Online issuing (intermediate) CAs:** keys in network HSMs in the data centre; the CA software (e.g. step-ca with a KMS build, EJBCA, Microsoft AD CS, Venafi-driven CAs) calls the HSM over PKCS#11 for every signature.
- **Other keys:** code-signing keys, TLS keys for high-value endpoints, payment keys (payment HSMs are a separate class).
- **Example vendor: Thales Luna** (Luna Network HSM for data-centre CAs; Luna PCIe / USB for offline roots). Others: Entrust nShield, Utimaco, AWS CloudHSM / Azure Managed HSM (cloud, single-tenant HSMs).

## Why the lab's step-ca key is not in an HSM
- step-ca talks to HSMs only through its **KMS** support (KMS = key management system integration: PKCS#11, YubiKey, cloud KMS), which needs a CGO build with PKCS#11 support and a token reachable from inside its container. The standard `smallstep/step-ca` image we pinned doesn't include that, and wiring a host SoftHSM token into the container adds moving parts without adding real security (SoftHSM is files on the same disk anyway).
- So this lab keeps step-ca's root and intermediate keys encrypted in its Docker volume (password in `.env`), and documents that limitation (see `docs/decisions.md`, Step 2). The HSM lab stays standalone to show the concept cleanly.
- In production: root key offline in an HSM, intermediate key in an online HSM, and the CA software configured with `kms: { type: pkcs11, uri: ... }` (step-ca) or the equivalent.
