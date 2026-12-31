"""Errors returned to clients as {code, message, details}."""


class PoolError(Exception):
    status = 500
    code = "INTERNAL_ERROR"

    def __init__(self, message: str, **details):
        super().__init__(message)
        self.message = message
        self.details = details


class StaleGeneration(PoolError):
    status = 409
    code = "INVENTORY_GENERATION_TOO_OLD"


class InvalidInventory(PoolError):
    status = 422
    code = "INVALID_INVENTORY"


class UnknownType(PoolError):
    status = 422
    code = "UNKNOWN_ACCOUNT_TYPE"


class ExceedsCapacity(PoolError):
    """The request can never succeed with the current inventory."""

    status = 422
    code = "REQUEST_EXCEEDS_INVENTORY"


class PoolExhausted(PoolError):
    """Not enough free accounts right now. Retrying later may succeed."""

    status = 409
    code = "NOT_ENOUGH_FREE_ACCOUNTS"


class NoInventory(PoolError):
    status = 503
    code = "INVENTORY_NOT_LOADED"


class UnknownLease(PoolError):
    status = 404
    code = "LEASE_NOT_FOUND"


class IdempotencyKeyReused(PoolError):
    status = 422
    code = "IDEMPOTENCY_KEY_REUSED"


class LeaseNotActive(PoolError):
    """The accounts of this lease can no longer be used."""

    status = 410


class LeaseReleased(LeaseNotActive):
    code = "LEASE_RELEASED"


class LeaseExpired(LeaseNotActive):
    code = "LEASE_EXPIRED"


class InventoryReplaced(LeaseNotActive):
    code = "INVENTORY_REPLACED"


class AccountNotInLease(PoolError):
    status = 422
    code = "ACCOUNT_NOT_IN_LEASE"
