"""Database connection shared by the scanner (and later the API)."""
import os

import psycopg
from dotenv import load_dotenv


def connect():
    """Connect to Postgres. Settings come from environment variables (or .env)."""
    load_dotenv()   # on the laptop, read .env; inside Docker the variables are already set
    return psycopg.connect(
        host=os.environ.get("DB_HOST", "127.0.0.1"),   # "db" inside Docker
        port=int(os.environ.get("DB_PORT", "5432")),
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
    )