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
    code = "STALE_GENERATION"


class InvalidInventory(PoolError):
    status = 422
    code = "INVALID_INVENTORY"
