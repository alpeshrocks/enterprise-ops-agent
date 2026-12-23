"""SQLite storage: the three business systems plus the agent's own records.

Everything lives in one file so a write to a business system, its idempotency
record and its audit entry commit together or not at all.
"""

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, region TEXT NOT NULL,
    plan TEXT NOT NULL, status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invoices (
    id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(id),
    amount_cents INTEGER NOT NULL, refunded_cents INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL, issued_on TEXT NOT NULL, description TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS credits (
    id INTEGER PRIMARY KEY AUTOINCREMENT, customer_id TEXT NOT NULL REFERENCES customers(id),
    amount_cents INTEGER NOT NULL, reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tickets (
    id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(id),
    subject TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL, priority TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ticket_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT NOT NULL REFERENCES tickets(id),
    author TEXT NOT NULL, note TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS effects (
    request_id TEXT PRIMARY KEY, ts REAL NOT NULL, actor TEXT NOT NULL, tool TEXT NOT NULL,
    args_json TEXT NOT NULL, customer_id TEXT NOT NULL, amount_cents INTEGER NOT NULL,
    result_json TEXT NOT NULL, authorised INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS untrusted_reads (
    session TEXT PRIMARY KEY, tool TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE, ts REAL NOT NULL, actor TEXT NOT NULL,
    tool TEXT NOT NULL, args_json TEXT NOT NULL, args_hash TEXT NOT NULL,
    customer_id TEXT NOT NULL, reason TEXT NOT NULL, status TEXT NOT NULL,
    decided_by TEXT, decided_at REAL, result_json TEXT
);
CREATE TABLE IF NOT EXISTS audit (
    seq INTEGER PRIMARY KEY, ts REAL NOT NULL, actor TEXT NOT NULL, event TEXT NOT NULL,
    tool TEXT NOT NULL, detail_json TEXT NOT NULL, prev_hash TEXT NOT NULL, hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, ts REAL NOT NULL, actor TEXT NOT NULL, request TEXT NOT NULL,
    model TEXT NOT NULL, status TEXT NOT NULL, answer TEXT NOT NULL DEFAULT '',
    messages_json TEXT NOT NULL DEFAULT '[]', step INTEGER NOT NULL DEFAULT 0,
    pending_approval TEXT
);
CREATE TABLE IF NOT EXISTS events (
    run_id TEXT NOT NULL REFERENCES runs(id), seq INTEGER NOT NULL, kind TEXT NOT NULL,
    ts REAL NOT NULL, latency_ms REAL NOT NULL, data_json TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);
"""


class Store:
    """One connection guarded by a lock; `transaction` is the only way to write."""

    def __init__(self, path: Path | str = ":memory:") -> None:
        if isinstance(path, Path):
            path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.executescript(SCHEMA)
        self._lock = threading.RLock()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def query(self, sql: str, params: tuple[object, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def one(self, sql: str, params: tuple[object, ...] = ()) -> sqlite3.Row | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def close(self) -> None:
        self._conn.close()
