"""Business rules. Knows nothing about HTTP."""
import json
import sqlite3
import uuid
from collections import Counter

from .clock import Clock
from .config import Mode, PoolConfig
from .db import Database
from .errors import (
    ExceedsCapacity,
    InvalidInventory,
    NoInventory,
    PoolExhausted,
    StaleGeneration,
    UnknownLease,
    UnknownType,
)
from .models import Account, InventoryResponse, LeaseItem, LeaseRequest, LeaseResponse

# Accounts of one type that can take another holder, least loaded first.
# :max_holders is NULL for unlimited.
AVAILABLE_ACCOUNTS = """
WITH holds AS (
    SELECT la.account_id, COUNT(*) AS holders
    FROM leases l
    JOIN lease_accounts la ON la.lease_id = l.lease_id
    WHERE l.generation = :generation
      AND l.released_at IS NULL    -- not released
      AND l.expires_at > :now      -- not expired
    GROUP BY la.account_id
)
SELECT a.account_id, a.type, a.payload
FROM accounts a
LEFT JOIN holds h ON h.account_id = a.account_id
WHERE a.generation = :generation
  AND a.type = :type
  AND a.broken = 0
  AND (:max_holders IS NULL OR COALESCE(h.holders, 0) < :max_holders)
ORDER BY COALESCE(h.holders, 0), a.account_id
LIMIT :count
"""


class PoolService:
    def __init__(self, db: Database, config: PoolConfig, clock: Clock):
        self.db = db
        self.config = config
        self.clock = clock

    def replace_inventory(self, generation_id: int, accounts: list[Account]) -> InventoryResponse:
        self._validate(accounts)  # before the transaction: a bad payload changes nothing

        with self.db.transaction() as tx:
            current = self._current_generation(tx)

            if current is not None and generation_id < current:
                raise StaleGeneration(
                    "generation is older than the current one",
                    current=current,
                    received=generation_id,
                )
            if generation_id == current:  # a repeated trigger
                count = tx.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
                return InventoryResponse(generation_id=current, accounts=count)

            tx.execute("DELETE FROM accounts")
            tx.executemany(
                "INSERT INTO accounts (generation, account_id, type, payload) VALUES (?, ?, ?, ?)",
                [(generation_id, a.account_id, a.type, json.dumps(a.payload)) for a in accounts],
            )
            tx.execute(
                "INSERT INTO meta (id, current_generation) VALUES (1, ?) "
                "ON CONFLICT (id) DO UPDATE SET current_generation = excluded.current_generation",
                (generation_id,),
            )
        return InventoryResponse(generation_id=generation_id, accounts=len(accounts))

    def allocate(self, request: LeaseRequest) -> LeaseResponse:
        """All or nothing: any exception rolls the whole transaction back."""
        unknown = sorted({item.type for item in request.items} - self.config.types.keys())
        if unknown:
            raise UnknownType("types missing from account_types.yaml", unknown_types=unknown)

        with self.db.transaction() as tx:
            now = self.clock.now()  # read after we hold the write lock
            generation = self._current_generation(tx)
            if generation is None:
                raise NoInventory("no inventory was loaded yet")

            # Check all items first: "never possible" must win over "try again".
            for item in request.items:
                self._check_request_fits_inventory(tx, generation, item)

            rows = []
            for item in request.items:
                rows += self._find_available(tx, generation, item, now)

            lease_id = uuid.uuid4().hex
            expires_at = now + request.ttl_seconds
            tx.execute(
                "INSERT INTO leases (lease_id, run_id, generation, ttl_seconds, expires_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (lease_id, request.run_id, generation, request.ttl_seconds, expires_at),
            )
            tx.executemany(
                "INSERT INTO lease_accounts (lease_id, account_id) VALUES (?, ?)",
                [(lease_id, row["account_id"]) for row in rows],
            )

        accounts = [
            Account(account_id=r["account_id"], type=r["type"], payload=json.loads(r["payload"]))
            for r in rows
        ]
        return LeaseResponse(lease_id=lease_id, expires_at=expires_at, accounts=accounts)

    def release(self, lease_id: str) -> None:
        """Idempotent: releasing twice, or after expiry, succeeds."""
        with self.db.transaction() as tx:
            if tx.execute("SELECT 1 FROM leases WHERE lease_id = ?", (lease_id,)).fetchone() is None:
                raise UnknownLease("no such lease", lease_id=lease_id)
            tx.execute(
                "UPDATE leases SET released_at = ? WHERE lease_id = ? AND released_at IS NULL",
                (self.clock.now(), lease_id),
            )

    def _current_generation(self, tx: sqlite3.Connection) -> int | None:
        row = tx.execute("SELECT current_generation FROM meta").fetchone()
        return row["current_generation"] if row else None

    def _check_request_fits_inventory(self, tx: sqlite3.Connection, generation: int, item: LeaseItem) -> None:
        total = tx.execute(
            "SELECT COUNT(*) FROM accounts WHERE generation = ? AND type = ?",
            (generation, item.type),
        ).fetchone()[0]
        if item.count > total:
            raise ExceedsCapacity(
                "more accounts requested than the inventory holds",
                type=item.type, requested=item.count, total=total,
            )

    def _find_available(self, tx, generation: int, item: LeaseItem, now: float) -> list:
        settings = self.config.types[item.type]
        max_holders = 1 if settings.mode is Mode.EXCLUSIVE else settings.max_holders
        rows = tx.execute(
            AVAILABLE_ACCOUNTS,
            {
                "generation": generation,
                "type": item.type,
                "now": now,
                "max_holders": max_holders,
                "count": item.count,
            },
        ).fetchall()
        if len(rows) < item.count:
            raise PoolExhausted(
                "not enough free accounts",
                type=item.type, requested=item.count, available=len(rows),
            )
        return rows

    def _validate(self, accounts: list[Account]) -> None:
        unknown = sorted({a.type for a in accounts} - self.config.types.keys())
        if unknown:
            raise InvalidInventory("types missing from account_types.yaml", unknown_types=unknown)

        counts = Counter(a.account_id for a in accounts)
        duplicates = sorted(account_id for account_id, n in counts.items() if n > 1)
        if duplicates:
            raise InvalidInventory("duplicate account ids", account_ids=duplicates)
