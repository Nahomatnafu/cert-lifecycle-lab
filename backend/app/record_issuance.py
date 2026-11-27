"""
Record that a certificate was ISSUED (and optionally DEPLOYED) for an endpoint.

The scanner records what an endpoint actually SERVES (observations). This
records what the CA ISSUED for it (issuances + lifecycle_events). Keeping the
two separate is what makes drift detection possible: "we issued serial B, but
the server still serves serial A."

Reads only the PUBLIC certificate file. Never touches the private key.

Usage (inside the scanner container, cert mounted read-only):
    python -m app.record_issuance --cert /certs/web.crt --method acme --event issued --deployed
Safe to run twice: existing rows for the same cert + endpoint are not duplicated.
"""
import argparse

from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding

from app.db import connect
from app.scanner import ALLOWED_HOSTS, parse, save_certificate


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--cert", required=True, help="PEM file; the first cert is the leaf")
    ap.add_argument("--host", default="web.lab.local")
    ap.add_argument("--port", type=int, default=443)
    # choices mirror the CHECK constraints in db/schema.sql
    ap.add_argument("--method", required=True, choices=["acme", "manual"])
    ap.add_argument("--event", required=True, choices=["issued", "renewed"])
    ap.add_argument("--deployed", action="store_true", help="also log a 'deployed' event (now)")
    ap.add_argument("--details", default=None, help="free-text note for the issued/renewed event")
    args = ap.parse_args()

    if args.host not in ALLOWED_HOSTS:          # same allowlist as the scanner
        raise SystemExit(f"{args.host} is not on the allowlist")

    with open(args.cert, "rb") as f:
        leaf = x509.load_pem_x509_certificates(f.read())[0]   # [1] is the intermediate
    c = parse(leaf.public_bytes(Encoding.DER))  # same parser as the scanner -> same fingerprint

    with connect() as conn, conn.cursor() as cur:   # one transaction: all rows or none
        cur.execute("SELECT id FROM endpoints WHERE hostname = %s AND port = %s",
                    (args.host, args.port))
        row = cur.fetchone()
        if row is None:
            raise SystemExit(f"endpoint {args.host}:{args.port} not found")
        endpoint_id = row[0]
        cert_id = save_certificate(cur, c)          # upsert by fingerprint; is_synthetic = FALSE

        # issued_at = the cert's notBefore, the same convention as the synthetic
        # data. (step-ca backdates notBefore by 1 minute for clock skew.)
        cur.execute("SELECT 1 FROM issuances WHERE endpoint_id = %s AND certificate_id = %s",
                    (endpoint_id, cert_id))
        if cur.fetchone():
            print(f"issuance for cert #{cert_id} already recorded; skipping")
        else:
            cur.execute(
                """INSERT INTO issuances (endpoint_id, certificate_id, issued_at, method)
                   VALUES (%s, %s, %s, %s)""",
                (endpoint_id, cert_id, c["not_before"], args.method),
            )
            cur.execute(
                """INSERT INTO lifecycle_events (endpoint_id, certificate_id, event, occurred_at, details)
                   VALUES (%s, %s, %s, %s, %s)""",
                (endpoint_id, cert_id, args.event, c["not_before"], args.details),
            )
            print(f"recorded issuance ({args.method}) + '{args.event}' for cert #{cert_id}")

        if args.deployed:
            cur.execute(
                """SELECT 1 FROM lifecycle_events
                   WHERE endpoint_id = %s AND certificate_id = %s AND event = 'deployed'""",
                (endpoint_id, cert_id))
            if cur.fetchone():
                print(f"'deployed' for cert #{cert_id} already recorded; skipping")
            else:
                cur.execute(
                    """INSERT INTO lifecycle_events (endpoint_id, certificate_id, event, details)
                       VALUES (%s, %s, 'deployed', 'nginx reloaded')""",
                    (endpoint_id, cert_id))
                print(f"recorded 'deployed' for cert #{cert_id}")

    print(f"  {args.host}:{args.port}  cert #{cert_id}  serial {c['serial_number']}  "
          f"not_after {c['not_after']:%Y-%m-%d %H:%M} UTC")


if __name__ == "__main__":
    main()
