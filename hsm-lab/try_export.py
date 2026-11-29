"""
Ask the TOKEN itself to give up a private key, two ways, and show it refuses.

Why this script exists: pkcs11-tool refuses to read private keys on its own
("reading private keys not (yet) supported") and can only wrap secret keys,
so it never actually asks the token. A refusal by the TOOL proves nothing;
any other program could just ask. This script uses python-pkcs11 to make the
real PKCS#11 calls, and reports the token's own answer.

For each key it tries:
  1. READ the raw key value (C_GetAttributeValue on CKA_VALUE)
     sensitive key   -> token says CKR_ATTRIBUTE_SENSITIVE
  2. WRAP it = export it ENCRYPTED under an AES key that lives in the token
     (C_WrapKey; this is how HSMs back up keys to other HSMs)
     non-extractable -> token says CKR_KEY_UNEXTRACTABLE

Two keys are tested:
  01 lab-ca-signing-key   sensitive + NON-extractable  (the real one)
  03 control-extractable  sensitive + extractable      (the control)
The control proves the wrap test works: the same call SUCCEEDS on it. So the
refusal for key 01 comes from its attributes, not from a broken test.

Never prints key material: for the control's successful wrap, only the size
of the (encrypted) blob is shown, and the bytes are thrown away.

Run by hsm-lab/run.sh (needs SOFTHSM2_CONF set and hsm-lab/.pins present).
Exit code 0 only if every outcome matches what we expect.
"""
import sys
from pathlib import Path

import pkcs11
from pkcs11 import Attribute, Mechanism, ObjectClass
from pkcs11.exceptions import AttributeSensitive, KeyUnextractable

MODULE = "/usr/lib/softhsm/libsofthsm2.so"
TOKEN_LABEL = "lab-ca"
HERE = Path(__file__).resolve().parent


def user_pin() -> str:
    """Read USER_PIN from hsm-lab/.pins (never printed)."""
    for line in (HERE / ".pins").read_text().splitlines():
        name, _, value = line.partition("=")
        if name == "USER_PIN":
            return value
    raise SystemExit("USER_PIN not found in hsm-lab/.pins")


def flags(key) -> str:
    """The attributes that decide whether a key can leave the token."""
    return ", ".join(f"{a.name}={key[a]}" for a in (
        Attribute.SENSITIVE, Attribute.EXTRACTABLE,
        Attribute.ALWAYS_SENSITIVE, Attribute.NEVER_EXTRACTABLE, Attribute.LOCAL))


def try_read(key) -> str:
    try:
        key[Attribute.VALUE]                 # the raw private key, if the token allowed it
    except AttributeSensitive:
        return "REFUSED by token: CKR_ATTRIBUTE_SENSITIVE"
    return "RELEASED (raw value readable)"


def try_wrap(wrapping_key, key) -> str:
    try:
        blob = wrapping_key.wrap_key(key, mechanism=Mechanism.AES_KEY_WRAP_PAD)
    except KeyUnextractable:
        return "REFUSED by token: CKR_KEY_UNEXTRACTABLE"
    size = len(blob)
    del blob                                 # encrypted, but still not ours to keep
    return f"ALLOWED: token returned a {size}-byte encrypted (wrapped) key"


def main() -> int:
    token = pkcs11.lib(MODULE).get_token(token_label=TOKEN_LABEL)
    with token.open(user_pin=user_pin()) as session:
        wrapping_key = session.get_key(object_class=ObjectClass.SECRET_KEY, id=b"\x02")

        expected = {
            # id: (label, expected read result, expected wrap result)
            b"\x01": ("lab-ca-signing-key (non-extractable)", "REFUSED", "REFUSED"),
            b"\x03": ("control-extractable (control)", "REFUSED", "ALLOWED"),
        }
        ok = True
        for key_id, (label, want_read, want_wrap) in expected.items():
            key = session.get_key(object_class=ObjectClass.PRIVATE_KEY, id=key_id)
            read, wrap = try_read(key), try_wrap(wrapping_key, key)
            print(f"key {key_id.hex()} {label}")
            print(f"    {flags(key)}")
            print(f"    read raw value : {read}")
            print(f"    wrap under AES : {wrap}")
            ok &= read.startswith(want_read) and wrap.startswith(want_wrap)

    print("\nRESULT:", "as expected" if ok else "UNEXPECTED, see above")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
