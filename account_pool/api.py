"""HTTP layer. Run with: uvicorn --factory account_pool.api:create_app"""
import os

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .clock import Clock, SystemClock
from .config import load_config
from .db import Database
from .errors import PoolError
from .models import (
    InventoryRequest,
    InventoryResponse,
    LeaseRequest,
    LeaseResponse,
    ReleaseResponse,
)
from .service import PoolService


def _error(status: int, code: str, message: str, details) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"code": code, "message": message, "details": jsonable_encoder(details)},
    )


def create_app(
    db_path: str | None = None,
    config_path: str | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    service = PoolService(
        db=Database(db_path or os.getenv("POOL_DB", "pool.db")),
        config=load_config(config_path or os.getenv("POOL_CONFIG", "account_types.yaml")),
        clock=clock or SystemClock(),
    )
    app = FastAPI(title="Account Pool Service")

    @app.exception_handler(PoolError)
    def pool_error(_: Request, error: PoolError):
        return _error(error.status, error.code, error.message, error.details)

    @app.exception_handler(RequestValidationError)
    def validation_error(_: Request, error: RequestValidationError):
        fields = [{"loc": e["loc"], "msg": e["msg"]} for e in error.errors()]
        return _error(422, "INVALID_REQUEST", "request validation failed", {"errors": fields})

    # Plain "def": FastAPI runs it in a thread pool, so SQLite does not block the event loop.
    @app.put("/inventory", response_model=InventoryResponse)
    def replace_inventory(body: InventoryRequest):
        return service.replace_inventory(body.generation_id, body.accounts)

    @app.post("/leases", status_code=201, response_model=LeaseResponse)
    def allocate(body: LeaseRequest):
        return service.allocate(body)

    @app.delete("/leases/{lease_id}", response_model=ReleaseResponse)
    def release(lease_id: str):
        service.release(lease_id)
        return ReleaseResponse(lease_id=lease_id)

    return app
