"""Request and response bodies."""
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Account(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: str = Field(min_length=1)
    type: str = Field(min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)  # opaque to the service


class InventoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generation_id: int = Field(ge=1)
    accounts: list[Account] = Field(min_length=1)


class InventoryResponse(BaseModel):
    generation_id: int
    accounts: int


class LeaseItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(min_length=1)
    count: int = Field(ge=1)


class LeaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(min_length=1)
    ttl_seconds: int = Field(default=60, ge=1, le=600)
    items: list[LeaseItem] = Field(min_length=1)

    @field_validator("items")
    @classmethod
    def one_item_per_type(cls, items: list[LeaseItem]) -> list[LeaseItem]:
        if len({item.type for item in items}) != len(items):
            raise ValueError("each type may appear only once")
        return items


class LeaseResponse(BaseModel):
    lease_id: str
    expires_at: float
    accounts: list[Account]


class HeartbeatResponse(BaseModel):
    expires_at: float


class ReleaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    broken_account_ids: list[str] = Field(default_factory=list)


class ReleaseResponse(BaseModel):
    lease_id: str
    broken_marked: list[str]  # empty if the lease was no longer active


class RunReleaseResponse(BaseModel):
    released: int


class TypeStatus(BaseModel):
    free: int  # usable, with no holder
    held: int  # usable, with at least one holder
    broken: int


class PoolStatusResponse(BaseModel):
    generation_id: int
    types: dict[str, TypeStatus]
