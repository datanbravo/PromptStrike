from pathlib import Path

import psycopg

from .api.db import get_connection


def migrate():
    directory = Path(__file__).resolve().parent / "migrations"
    messages = []
    with get_connection() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(4311, 14)")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version TEXT PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
        """)
        for path in sorted(directory.glob("*.sql")):
            if connection.execute("SELECT 1 FROM schema_migrations WHERE version = %s", (path.stem,)).fetchone():
                messages.append(f"Already applied: {path.stem}")
                continue
            connection.execute(path.read_text(), prepare=False)
            connection.execute("INSERT INTO schema_migrations(version) VALUES (%s)", (path.stem,))
            messages.append(f"Applied: {path.stem}")
    print("\n".join(messages))


if __name__ == "__main__":
    try:
        migrate()
    except psycopg.Error as error:
        raise SystemExit("Migration failed: " + (error.diag.message_primary or "Database unavailable")) from None
