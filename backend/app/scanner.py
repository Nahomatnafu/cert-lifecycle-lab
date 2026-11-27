"""
Certificate scanner: connects to each allowlisted endpoint, reads the
certificate it ACTUALLY serves, and records it in Postgres.

Run inside Docker:  docker compose run --rm scanner
"""
import os
import socket
import ssl

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID

from app.db import connect

ALLOWED_HOSTS = ["web.lab.local"]          # never scan anything not on this list
ROOT_CA = os.environ.get("ROOT_CA", "pki/root_ca.crt")
TIMEOUT = 5                                # seconds


def fetch_cert(host, port):
    """READ: get the certificate the server presents, without judging it."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE        # observe only: we send nothing and trust nothing
    with socket.create_connection((host, port), timeout=TIMEOUT) as sock:
        with ctx.wrap_socket(sock, server_hostname=host) as tls:   # server_hostname = SNI
            return tls.getpeercert(binary_form=True)               # the leaf cert, raw bytes


def verify(host, port):
    """VERIFY: full checks (our root, hostname, dates). Returns None if OK, else the reason."""
    ctx = ssl.create_default_context(cafile=ROOT_CA)
    try:
        with socket.create_connection((host, port), timeout=TIMEOUT) as sock:
            with ctx.wrap_socket(sock, server_hostname=host):
                return None
    except ssl.SSLCertVerificationError as err:
        return err.verify_message           # e.g. "certificate has expired"


def first_value(name, oid):
    values = name.get_attributes_for_oid(oid)
    return values[0].value if values else ""


def describe_key(public_key):
    if isinstance(public_key, ec.EllipticCurvePublicKey):
        return f"EC {public_key.curve.name}"
    if isinstance(public_key, rsa.RSAPublicKey):
        return f"RSA {public_key.key_size}"
    return type(public_key).__name__


def parse(der):
    """Turn raw certificate bytes into the fields our certificates table stores."""
    cert = x509.load_der_x509_certificate(der)
    try:
        sans = cert.extensions.get_extension_for_class(
            x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)
    except x509.ExtensionNotFound:
        sans = []
    return {
        "common_name": first_value(cert.subject, NameOID.COMMON_NAME),
        "sans": sans,
        "issuer": first_value(cert.issuer, NameOID.COMMON_NAME),
        "serial_number": format(cert.serial_number, "x"),
        "fingerprint_sha256": cert.fingerprint(hashes.SHA256()).hex(),
        "key_type": describe_key(cert.public_key()),
        "not_before": cert.not_valid_before_utc,
        "not_after": cert.not_valid_after_utc,
    }


def save_certificate(cur, c):
    """Store the cert once (fingerprint is UNIQUE); return its id either way."""
    cur.execute(
        """INSERT INTO certificates
             (common_name, sans, issuer, serial_number, fingerprint_sha256,
              key_type, not_before, not_after, is_synthetic)
           VALUES (%(common_name)s, %(sans)s, %(issuer)s, %(serial_number)s,
                   %(fingerprint_sha256)s, %(key_type)s, %(not_before)s, %(not_after)s, FALSE)
           ON CONFLICT (fingerprint_sha256) DO NOTHING
           RETURNING id""",
        c,
    )
    row = cur.fetchone()
    if row:                                 # new certificate
        return row[0]
    cur.execute("SELECT id FROM certificates WHERE fingerprint_sha256 = %s",
                (c["fingerprint_sha256"],))
    return cur.fetchone()[0]                # already known


def scan_all(cur):
    """Scan every allowlisted endpoint, record observations, return one result per endpoint.

    Shared by the command line (main below) and the API's POST /scan.
    The host list comes ONLY from ALLOWED_HOSTS, never from the caller.
    """
    cur.execute("SELECT id, hostname, port FROM endpoints WHERE hostname = ANY(%s) ORDER BY id",
                (ALLOWED_HOSTS,))
    results = []
    for endpoint_id, host, port in cur.fetchall():
        try:
            der = fetch_cert(host, port)
        except OSError as err:          # refused, timeout, DNS failure, TLS failure...
            cur.execute(
                """INSERT INTO observations (endpoint_id, certificate_id, scan_ok, error)
                   VALUES (%s, NULL, FALSE, %s)""",
                (endpoint_id, str(err)),
            )
            results.append({"host": host, "port": port, "ok": False, "cert_id": None,
                            "serial": None, "not_after": None, "verify": f"scan failed: {err}"})
            continue

        c = parse(der)
        cert_id = save_certificate(cur, c)
        problem = verify(host, port)
        cur.execute(
            """INSERT INTO observations (endpoint_id, certificate_id, scan_ok, error)
               VALUES (%s, %s, TRUE, %s)""",
            (endpoint_id, cert_id, problem),
        )
        results.append({"host": host, "port": port, "ok": problem is None, "cert_id": cert_id,
                        "serial": c["serial_number"], "not_after": c["not_after"],
                        "verify": problem or "ok"})
    return results


def main():
    with connect() as conn, conn.cursor() as cur:
        for r in scan_all(cur):
            if r["cert_id"] is None:
                print(f"{r['host']}:{r['port']}  {r['verify'].replace('scan failed', 'scan FAILED')}")
            else:
                print(f"{r['host']}:{r['port']}  cert #{r['cert_id']}  serial {r['serial'][:12]}...  "
                      f"expires {r['not_after']:%Y-%m-%d %H:%M} UTC  verify: {r['verify']}")


if __name__ == "__main__":
    main()