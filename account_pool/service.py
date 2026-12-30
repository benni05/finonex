"""Business rules. Knows nothing about HTTP."""
import json
from collections import Counter

from .clock import Clock
from .config import PoolConfig
from .db import Database
from .errors import InvalidInventory, StaleGeneration
from .models import Account, InventoryResponse


class PoolService:
    def __init__(self, db: Database, config: PoolConfig, clock: Clock):
        self.db = db
        self.config = config
        self.clock = clock

    def replace_inventory(self, generation_id: int, accounts: list[Account]) -> InventoryResponse:
        self._validate(accounts)  # before the transaction: a bad payload changes nothing

        with self.db.transaction() as tx:
            row = tx.execute("SELECT current_generation FROM meta").fetchone()
            current = row["current_generation"] if row else None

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

    def _validate(self, accounts: list[Account]) -> None:
        unknown = sorted({a.type for a in accounts} - self.config.types.keys())
        if unknown:
            raise InvalidInventory("types missing from account_types.yaml", unknown_types=unknown)

        counts = Counter(a.account_id for a in accounts)
        duplicates = sorted(account_id for account_id, n in counts.items() if n > 1)
        if duplicates:
            raise InvalidInventory("duplicate account ids", account_ids=duplicates)
