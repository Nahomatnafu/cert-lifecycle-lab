"""
Seed the inventory with SYNTHETIC (fake) data so queries and the dashboard
have something realistic to work with.

Every synthetic certificate has is_synthetic = TRUE, and every synthetic
hostname ends in .example.internal, so fake data is never confused with real.

Usage:
    python scripts/seed_data.py          # add synthetic data (only once)
    python scripts/seed_data.py --reset  # remove synthetic data, then add it again
"""
import hashlib
import os
import random
import sys
from datetime import datetime, timedelta, timezone

import psycopg
from dotenv import load_dotenv

# ---------- Settings ----------
SUFFIX = ".example.internal"
TEAMS = ["payments", "checkout", "inventory", "pharmacy",
         "logistics", "search", "auth", "platform"]
ENVIRONMENTS = ["prod"] * 6 + ["staging"] * 3 + ["dev"]   # mostly prod
ISSUERS = ["Cert Lab Intermediate CA"] * 9 + ["Legacy Corp CA"]
KEY_TYPES = ["EC P-256"] * 7 + ["RSA 2048"] * 3
SERVICES_PER_TEAM = 18                 # 8 teams x 18 = 144 services
CERTS_PER_ENDPOINT = (4, 6)            # each address has a history of 4-6 certs
LIFETIME = timedelta(days=90)          # each fake cert lasts 90 days
RENEW_EVERY = timedelta(days=60)       # renewed at 2/3 of its lifetime
SCAN_ERRORS = ["connection refused", "timeout", "handshake failure"]

random.seed(42)   # same "random" data every run, so results are repeatable


def connect():
    """Open a database connection using the settings in .env."""
    load_dotenv()
    return psycopg.connect(
        host=os.environ.get("DB_HOST", "127.0.0.1"),   # Step 6: "db" when run inside Docker
        port=5432,
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
    )


def fake_fingerprint(text):
    """A made-up but unique SHA-256 value for a fake certificate."""
    return hashlib.sha256(text.encode()).hexdigest()


def reset(cur):
    """Delete all synthetic data. Children first, or the foreign keys refuse."""
    like = "%" + SUFFIX
    cur.execute("""DELETE FROM lifecycle_events
                   WHERE endpoint_id IN (SELECT id FROM endpoints WHERE hostname LIKE %s)""", (like,))
    cur.execute("""DELETE FROM observations
                   WHERE endpoint_id IN (SELECT id FROM endpoints WHERE hostname LIKE %s)""", (like,))
    cur.execute("""DELETE FROM issuances
                   WHERE endpoint_id IN (SELECT id FROM endpoints WHERE hostname LIKE %s)""", (like,))
    cur.execute("DELETE FROM certificates WHERE is_synthetic")
    cur.execute("DELETE FROM endpoints WHERE hostname LIKE %s", (like,))
    cur.execute("DELETE FROM services WHERE name LIKE %s", ("%-svc-%",))


def pick_days_left():
    """How many days until the newest cert expires. Mostly healthy, some risky."""
    roll = random.random()
    if roll < 0.05:
        return random.randint(-20, -1)    # 5%: already expired
    if roll < 0.15:
        return random.randint(0, 7)       # 10%: expires this week
    if roll < 0.30:
        return random.randint(8, 30)      # 15%: expires this month
    return random.randint(31, 89)         # 70%: healthy


def seed_endpoint(cur, endpoint_id, hostname, now):
    """Give one address a history of certificates, plus one scan result."""
    days_left = pick_days_left()
    newest_expiry = now + timedelta(days=days_left, hours=random.randint(0, 23))
    newest_start = newest_expiry - LIFETIME
    count = random.randint(*CERTS_PER_ENDPOINT)

    cert_ids = []
    for i in range(count):                                  # oldest first
        not_before = newest_start - RENEW_EVERY * (count - 1 - i)
        not_after = not_before + LIFETIME
        cur.execute(
            """INSERT INTO certificates
                 (common_name, sans, issuer, serial_number, fingerprint_sha256,
                  key_type, not_before, not_after, is_synthetic)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, TRUE)
               RETURNING id""",
            (hostname, [hostname], random.choice(ISSUERS),
             random.randbytes(16).hex(), fake_fingerprint(f"{hostname}-{i}"),
             random.choice(KEY_TYPES), not_before, not_after),
        )
        cert_id = cur.fetchone()[0]
        cert_ids.append(cert_id)

        # The CA's issue log, and the history log
        cur.execute(
            """INSERT INTO issuances (endpoint_id, certificate_id, issued_at, method)
               VALUES (%s, %s, %s, 'synthetic')""",
            (endpoint_id, cert_id, not_before),
        )
        cur.execute(
            """INSERT INTO lifecycle_events (endpoint_id, certificate_id, event, occurred_at)
               VALUES (%s, %s, %s, %s)""",
            (endpoint_id, cert_id, "issued" if i == 0 else "renewed", not_before),
        )

    # An expired newest cert means its renewal must have failed: log that.
    if days_left < 0:
        cur.execute(
            """INSERT INTO lifecycle_events (endpoint_id, certificate_id, event, occurred_at, details)
               VALUES (%s, %s, 'renew_failed', %s, 'ACME challenge failed')""",
            (endpoint_id, cert_ids[-1], newest_start + RENEW_EVERY),
        )

    # One scan result: usually the newest cert; sometimes drift or a failed scan.
    roll = random.random()
    if roll < 0.03:                                         # 3%: scan failed
        cur.execute(
            """INSERT INTO observations (endpoint_id, certificate_id, observed_at, scan_ok, error)
               VALUES (%s, NULL, %s, FALSE, %s)""",
            (endpoint_id, now, random.choice(SCAN_ERRORS)),
        )
    else:
        served = cert_ids[-2] if roll < 0.06 else cert_ids[-1]   # 3%: drift
        cur.execute(
            """INSERT INTO observations (endpoint_id, certificate_id, observed_at, scan_ok)
               VALUES (%s, %s, %s, TRUE)""",
            (endpoint_id, served, now),
        )
    return count


def seed(cur):
    """Create services, their addresses, and each address's certificates."""
    now = datetime.now(timezone.utc)
    total = 0
    for team in TEAMS:
        for n in range(1, SERVICES_PER_TEAM + 1):
            env = random.choice(ENVIRONMENTS)
            name = f"{team}-svc-{n:02d}"
            cur.execute(
                "INSERT INTO services (name, team, environment) VALUES (%s, %s, %s) RETURNING id",
                (name, team, env),
            )
            service_id = cur.fetchone()[0]

            for e in range(random.choice([1, 1, 2])):        # most services have 1 address
                hostname = f"{name}-{e + 1}.{env}{SUFFIX}"
                cur.execute(
                    "INSERT INTO endpoints (service_id, hostname, port) VALUES (%s, %s, 443) RETURNING id",
                    (service_id, hostname),
                )
                endpoint_id = cur.fetchone()[0]
                total += seed_endpoint(cur, endpoint_id, hostname, now)
    return total


def main():
    # One transaction: everything is saved at the end, or nothing is.
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM certificates WHERE is_synthetic")
            existing = cur.fetchone()[0]
            if existing and "--reset" not in sys.argv:
                print(f"Already seeded ({existing} synthetic certificates). Use --reset to rebuild.")
                return
            if "--reset" in sys.argv:
                reset(cur)
            total = seed(cur)
    print(f"Seeded {total} synthetic certificates.")


if __name__ == "__main__":
    main()