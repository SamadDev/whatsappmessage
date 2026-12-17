"""
Tiny database layer: Postgres when DATABASE_URL is set (e.g. Neon on Vercel),
otherwise a local SQLite file. SQL is written with '?' placeholders.
"""

import os
import sqlite3
import threading

BASE = os.path.dirname(os.path.abspath(__file__))
DATABASE_URL = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL") or ""
IS_PG = bool(DATABASE_URL)
ON_VERCEL = bool(os.getenv("VERCEL"))
SQLITE_PATH = "/tmp/dashboard.db" if ON_VERCEL else os.path.join(BASE, "dashboard.db")

# "postgres": permanent online DB, "local": SQLite file on this computer,
# "temporary": SQLite in /tmp on Vercel, wiped whenever the server restarts.
STORAGE = "postgres" if IS_PG else ("temporary" if ON_VERCEL else "local")

_lock = threading.RLock()
_pg_conn = None


def _connect():
    global _pg_conn
    if IS_PG:
        if _pg_conn is None or _pg_conn.closed:
            import psycopg
            from psycopg.rows import dict_row
            _pg_conn = psycopg.connect(DATABASE_URL, row_factory=dict_row, autocommit=True)
        return _pg_conn
    conn = sqlite3.connect(SQLITE_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _run(sql, args, fetch):
    global _pg_conn
    if IS_PG:
        sql = sql.replace("?", "%s")
    with _lock:
        for attempt in (1, 2):
            conn = _connect()
            try:
                cur = conn.execute(sql, tuple(args))
                if fetch == "rows":
                    return [dict(r) for r in cur.fetchall()]
                if fetch == "id":
                    if IS_PG:
                        return cur.fetchone()["id"]
                    conn.commit()
                    return cur.lastrowid
                if not IS_PG:
                    conn.commit()
                return cur.rowcount
            except Exception as e:
                # Serverless connections go stale between requests: reconnect once.
                if IS_PG and attempt == 1 and e.__class__.__name__ in ("OperationalError", "InterfaceError"):
                    _pg_conn = None
                    continue
                raise
            finally:
                if not IS_PG:
                    conn.close()


def query(sql, args=(), one=False):
    rows = _run(sql, args, "rows")
    return (rows[0] if rows else None) if one else rows


def execute(sql, args=()):
    """Runs a statement, returns the number of rows changed."""
    return _run(sql, args, "count")


def insert(sql, args=()):
    """Runs an INSERT, returns the new row's id."""
    if IS_PG:
        sql += " RETURNING id"
    return _run(sql, args, "id")


SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    id {pk},
    phone TEXT UNIQUE NOT NULL,
    name TEXT DEFAULT '',
    tag TEXT DEFAULT '',
    opted_in INTEGER DEFAULT 0,
    opted_out INTEGER DEFAULT 0,
    created TEXT
);
CREATE TABLE IF NOT EXISTS campaigns (
    id {pk},
    template TEXT, language TEXT, created TEXT,
    total INTEGER DEFAULT 0, sent INTEGER DEFAULT 0, failed INTEGER DEFAULT 0,
    status TEXT, note TEXT DEFAULT '', demo INTEGER DEFAULT 0, rate REAL DEFAULT 5
);
CREATE TABLE IF NOT EXISTS messages (
    id {pk},
    campaign_id INTEGER, lead_id INTEGER, phone TEXT, name TEXT,
    params TEXT DEFAULT '[]', status TEXT, detail TEXT DEFAULT '', ts TEXT
);
CREATE INDEX IF NOT EXISTS messages_campaign ON messages (campaign_id, status);
CREATE INDEX IF NOT EXISTS messages_sent ON messages (status, ts);
CREATE TABLE IF NOT EXISTS demo_templates (
    name TEXT, language TEXT, category TEXT, status TEXT, components TEXT,
    PRIMARY KEY (name, language)
);
"""


def init():
    pk = "SERIAL PRIMARY KEY" if IS_PG else "INTEGER PRIMARY KEY"
    for stmt in SCHEMA.format(pk=pk).split(";"):
        if stmt.strip():
            execute(stmt)
