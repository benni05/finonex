"""Loading and validating account_types.yaml."""
from enum import Enum
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Mode(str, Enum):
    EXCLUSIVE = "exclusive"
    SHARED = "shared"


class TypeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a typo must fail, not be ignored

    mode: Mode
    max_holders: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def max_holders_only_for_shared(self):
        if self.mode is Mode.EXCLUSIVE and self.max_holders is not None:
            raise ValueError("max_holders is allowed only for shared types")
        return self


class PoolConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    types: dict[str, TypeConfig] = Field(min_length=1)


def load_config(path: str | Path) -> PoolConfig:
    with open(path, encoding="utf-8") as file:
        return PoolConfig.model_validate(yaml.safe_load(file))
