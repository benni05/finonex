"""SQLite schema, connections and transactions."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    generation INTEGER NOT NULL,
    account_id TEXT    NOT NULL,
    type       TEXT    NOT NULL,
    payload    TEXT    NOT NULL,
    broken     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (generation, account_id)
);
CREATE INDEX IF NOT EXISTS accounts_by_type ON accounts (generation, type);

CREATE TABLE IF NOT EXISTS leases (
    lease_id        TEXT    PRIMARY KEY,
    run_id          TEXT    NOT NULL,
    generation      INTEGER NOT NULL,
    idempotency_key TEXT    UNIQUE,
    request_hash    TEXT,
    ttl_seconds     INTEGER NOT NULL,
    expires_at      REAL    NOT NULL,
    released_at     REAL
);
CREATE INDEX IF NOT EXISTS leases_by_run ON leases (run_id);
CREATE INDEX IF NOT EXISTS unreleased_leases ON leases (generation, expires_at)
    WHERE released_at IS NULL;

CREATE TABLE IF NOT EXISTS lease_accounts (
    lease_id   TEXT NOT NULL REFERENCES leases (lease_id),
    account_id TEXT NOT NULL,
    PRIMARY KEY (lease_id, account_id)
);
CREATE INDEX IF NOT EXISTS lease_accounts_by_account ON lease_accounts (account_id);

-- A single row. No row means that no inventory was loaded yet.
CREATE TABLE IF NOT EXISTS meta (
    id                 INTEGER PRIMARY KEY CHECK (id = 1),
    current_generation INTEGER NOT NULL
);
"""

BUSY_TIMEOUT_SECONDS = 5.0


class Database:
    def __init__(self, path: str | Path):
        self.path = str(path)
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode = WAL")  # readers don't block the writer
            connection.executescript(SCHEMA)
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        # isolation_level=None: we issue BEGIN / COMMIT ourselves.
        connection = sqlite3.connect(
            self.path, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def transaction(self):
        """A write transaction that takes the write lock before the first read."""
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            connection.execute("COMMIT")
        finally:
            connection.close()
