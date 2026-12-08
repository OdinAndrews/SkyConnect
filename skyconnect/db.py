"""Database access for the SkyConnect operational store and the mock Sabre store."""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from flask import current_app, g

HERE = Path(__file__).parent


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10, isolation_level=None)  # explicit BEGIN/COMMIT
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = _connect(current_app.config["DATABASE"])
    return g.db


def get_sabre_db() -> sqlite3.Connection:
    if "sabre_db" not in g:
        g.sabre_db = _connect(current_app.config["SABRE_DATABASE"])
    return g.sabre_db


def close_dbs(_exc=None):
    for key in ("db", "sabre_db"):
        conn = g.pop(key, None)
        if conn is not None:
            conn.close()


class transaction:
    """`with transaction(conn):` runs the block as one ACID transaction.

    BEGIN IMMEDIATE takes the write lock up front, so two concurrent requests
    cannot both read-then-write the same rows (e.g. a double rebooking).
    """

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self):
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.conn.execute("COMMIT")
        else:
            self.conn.execute("ROLLBACK")
        return False


def init_schema(db_path: str, sabre_path: str):
    for path, schema in ((db_path, "schema.sql"), (sabre_path, "sabre_schema.sql")):
        conn = _connect(path)
        conn.executescript((HERE / schema).read_text())
        conn.close()
