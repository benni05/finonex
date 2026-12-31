"""Business rules. Knows nothing about HTTP."""
import hashlib
import json
import sqlite3
import uuid
from collections import Counter

from .clock import Clock
from .config import Mode, PoolConfig
from .db import Database
from .errors import (
    AccountNotInLease,
    ExceedsCapacity,
    IdempotencyKeyReused,
    InvalidInventory,
    InventoryReplaced,
    LeaseExpired,
    LeaseNotActive,
    LeaseReleased,
    NoInventory,
    PoolExhausted,
    StaleGeneration,
    UnknownLease,
    UnknownType,
)
from .models import (
    Account,
    InventoryResponse,
    LeaseItem,
    LeaseRequest,
    LeaseResponse,
    PoolStatusResponse,
    TypeStatus,
)

# The single definition of an account that may be handed out at all.
# Add future permanent conditions here; "held right now" does not belong here.
USABLE = "broken = 0"

# The SQL definition of an active lease. Expects :generation and :now.
# Keep in step with _ensure_active, which also says why a lease is not active.
ACTIVE_LEASE = "generation = :generation AND released_at IS NULL AND expires_at > :now"

# How many active leases hold each account. Accounts nobody holds are absent.
HOLDS = f"""
WITH holds AS (
    SELECT la.account_id, COUNT(*) AS holders
    FROM leases l
    JOIN lease_accounts la ON la.lease_id = l.lease_id
    WHERE {ACTIVE_LEASE}
    GROUP BY la.account_id
)
"""

# Accounts of one type that can take another holder, least loaded first.
# :max_holders is NULL for unlimited.
AVAILABLE_ACCOUNTS = f"""
{HOLDS}
SELECT a.account_id, a.type, a.payload
FROM accounts a
LEFT JOIN holds h ON h.account_id = a.account_id
WHERE a.generation = :generation
  AND a.type = :type
  AND {USABLE}
  AND (:max_holders IS NULL OR COALESCE(h.holders, 0) < :max_holders)
ORDER BY COALESCE(h.holders, 0), a.account_id
LIMIT :count
"""

# Each account is counted once: broken, else held by someone, else free.
STATUS_BY_TYPE = f"""
{HOLDS}
SELECT a.type,
       SUM({USABLE} AND h.account_id IS NULL) AS free,
       SUM({USABLE} AND h.account_id IS NOT NULL) AS held,
       SUM(NOT ({USABLE})) AS broken
FROM accounts a
LEFT JOIN holds h ON h.account_id = a.account_id
WHERE a.generation = :generation
GROUP BY a.type
ORDER BY a.type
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

    def allocate(
        self, request: LeaseRequest, idempotency_key: str | None = None
    ) -> tuple[LeaseResponse, bool]:
        """All or nothing: any exception rolls the whole transaction back.

        Returns the lease and whether it was created by this call.
        """
        with self.db.transaction() as tx:
            now = self.clock.now()  # read after we hold the write lock
            generation = self._current_generation(tx)

            # A retry must be answered before any check that applies to new leases:
            # the pool may be full precisely because the first attempt succeeded.
            request_hash = self._hash(request)
            if idempotency_key is not None:
                existing = self._replay(tx, idempotency_key, request_hash, generation, now)
                if existing is not None:
                    return existing, False

            unknown = self._unknown_types(request.items)
            if unknown:
                raise UnknownType("types missing from account_types.yaml", unknown_types=unknown)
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
                "INSERT INTO leases (lease_id, run_id, generation, idempotency_key, "
                "request_hash, ttl_seconds, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (lease_id, request.run_id, generation, idempotency_key,
                 request_hash, request.ttl_seconds, expires_at),
            )
            tx.executemany(
                "INSERT INTO lease_accounts (lease_id, account_id) VALUES (?, ?)",
                [(lease_id, row["account_id"]) for row in rows],
            )

        return self._response(lease_id, expires_at, rows), True

    def heartbeat(self, lease_id: str) -> float:
        """Set the expiry to now + TTL. An inactive lease is never revived."""
        with self.db.transaction() as tx:
            now = self.clock.now()
            lease = self._get_lease(tx, lease_id)
            self._ensure_active(lease, self._current_generation(tx), now)

            expires_at = now + lease["ttl_seconds"]
            tx.execute(
                "UPDATE leases SET expires_at = ? WHERE lease_id = ?", (expires_at, lease_id)
            )
        return expires_at

    def release(self, lease_id: str, broken_account_ids: list[str] | None = None) -> list[str]:
        """Idempotent: releasing twice, or after expiry, succeeds.

        Returns the accounts that this call marked as broken.

        Broken accounts are accepted only from an active lease. An inactive lease
        may report an account that already belongs to someone else.
        """
        with self.db.transaction() as tx:
            now = self.clock.now()
            lease = self._get_lease(tx, lease_id)
            generation = self._current_generation(tx)
            marked = sorted(set(broken_account_ids or []))
            try:
                self._ensure_active(lease, generation, now)
            except LeaseNotActive:
                marked = []
            self._mark_broken(tx, lease_id, generation, marked)

            tx.execute(
                "UPDATE leases SET released_at = ? WHERE lease_id = ? AND released_at IS NULL",
                (now, lease_id),
            )
        return marked

    def release_run(self, run_id: str) -> int:
        """Release every active lease of a run. Returns how many were released."""
        with self.db.transaction() as tx:
            now = self.clock.now()
            cursor = tx.execute(
                f"UPDATE leases SET released_at = :now WHERE run_id = :run_id AND {ACTIVE_LEASE}",
                {"now": now, "run_id": run_id, "generation": self._current_generation(tx)},
            )
        return cursor.rowcount

    def status(self) -> PoolStatusResponse:
        with self.db.transaction() as tx:
            now = self.clock.now()
            generation = self._current_generation(tx)
            if generation is None:
                raise NoInventory("no inventory was loaded yet")
            rows = tx.execute(STATUS_BY_TYPE, {"generation": generation, "now": now}).fetchall()
        return PoolStatusResponse(
            generation_id=generation,
            types={r["type"]: TypeStatus(free=r["free"], held=r["held"], broken=r["broken"])
                   for r in rows},
        )

    def _mark_broken(self, tx, lease_id: str, generation: int, account_ids: list[str]) -> None:
        held = {
            row["account_id"]
            for row in tx.execute(
                "SELECT account_id FROM lease_accounts WHERE lease_id = ?", (lease_id,)
            )
        }
        foreign = sorted(set(account_ids) - held)
        if foreign:  # rolls back: nothing is marked and the lease stays active
            raise AccountNotInLease(
                "accounts that are not part of this lease", account_ids=foreign
            )
        tx.executemany(
            "UPDATE accounts SET broken = 1 WHERE generation = ? AND account_id = ?",
            [(generation, account_id) for account_id in account_ids],
        )

    def _current_generation(self, tx: sqlite3.Connection) -> int | None:
        row = tx.execute("SELECT current_generation FROM meta").fetchone()
        return row["current_generation"] if row else None

    def _get_lease(self, tx: sqlite3.Connection, lease_id: str) -> sqlite3.Row:
        lease = tx.execute("SELECT * FROM leases WHERE lease_id = ?", (lease_id,)).fetchone()
        if lease is None:
            raise UnknownLease("no such lease", lease_id=lease_id)
        return lease

    def _ensure_active(self, lease: sqlite3.Row, generation: int, now: float) -> None:
        if lease["generation"] != generation:
            raise InventoryReplaced("the inventory was replaced", lease_id=lease["lease_id"])
        if lease["released_at"] is not None:
            raise LeaseReleased("the lease was released", lease_id=lease["lease_id"])
        if lease["expires_at"] <= now:
            raise LeaseExpired("the lease has expired", lease_id=lease["lease_id"])

    def _hash(self, request: LeaseRequest) -> str:
        body = request.model_dump()
        body["items"].sort(key=lambda item: item["type"])  # order has no meaning
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()

    def _replay(self, tx, key: str, request_hash: str, generation, now: float):
        """The lease already created with this key, or None for a new key."""
        lease = tx.execute("SELECT * FROM leases WHERE idempotency_key = ?", (key,)).fetchone()
        if lease is None:
            return None
        if lease["request_hash"] != request_hash:
            raise IdempotencyKeyReused("this key was used with a different request")
        self._ensure_active(lease, generation, now)

        rows = tx.execute(
            "SELECT a.account_id, a.type, a.payload "
            "FROM lease_accounts la JOIN accounts a ON a.account_id = la.account_id "
            "WHERE la.lease_id = ? AND a.generation = ? ORDER BY la.rowid",
            (lease["lease_id"], generation),
        ).fetchall()
        return self._response(lease["lease_id"], lease["expires_at"], rows)

    def _response(self, lease_id: str, expires_at: float, rows: list) -> LeaseResponse:
        accounts = [
            Account(account_id=r["account_id"], type=r["type"], payload=json.loads(r["payload"]))
            for r in rows
        ]
        return LeaseResponse(lease_id=lease_id, expires_at=expires_at, accounts=accounts)

    def _check_request_fits_inventory(self, tx: sqlite3.Connection, generation: int, item: LeaseItem) -> None:
        """Could this ever succeed? Counts usable accounts only."""
        total = tx.execute(
            f"SELECT COUNT(*) FROM accounts WHERE generation = ? AND type = ? AND {USABLE}",
            (generation, item.type),
        ).fetchone()[0]
        if item.count > total:
            raise ExceedsCapacity(
                "more accounts requested than the inventory can provide",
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

    def _unknown_types(self, items: list[Account] | list[LeaseItem]) -> list[str]:
        return sorted({item.type for item in items} - self.config.types.keys())

    def _validate(self, accounts: list[Account]) -> None:
        unknown = self._unknown_types(accounts)
        if unknown:
            raise InvalidInventory("types missing from account_types.yaml", unknown_types=unknown)

        counts = Counter(a.account_id for a in accounts)
        duplicates = sorted(account_id for account_id, n in counts.items() if n > 1)
        if duplicates:
            raise InvalidInventory("duplicate account ids", account_ids=duplicates)
