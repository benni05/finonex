"""Request and response bodies."""
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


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
