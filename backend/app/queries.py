"""
Load the named SQL queries from queries.sql into a dict.

queries.sql looks like:
    -- name: list_certificates
    SELECT ...;
Everything from one "-- name:" line up to the next one is that query.
Text before the first "-- name:" line (the file's header comment) is ignored.

Why a .sql file instead of SQL strings in Python? The SQL stays readable,
can be pasted straight into psql to test, and is clearly separate from the
code that supplies the parameters.
"""
from pathlib import Path

SQL_FILE = Path(__file__).with_name("queries.sql")
MARKER = "-- name:"


def load_queries(path: Path = SQL_FILE) -> dict[str, str]:
    queries: dict[str, str] = {}
    name = None
    for line in path.read_text().splitlines():
        if line.startswith(MARKER):
            name = line[len(MARKER):].strip()
            if name in queries:
                raise ValueError(f"duplicate query name in {path.name}: {name}")
            queries[name] = ""
        elif name is not None:
            queries[name] += line + "\n"
    return {key: sql.strip() for key, sql in queries.items()}


# Loaded once when the module is imported; the file doesn't change at runtime.
QUERIES = load_queries()
