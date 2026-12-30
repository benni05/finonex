from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from account_pool.api import create_app

CONFIG = Path(__file__).parent.parent / "account_types.yaml"


class FakeClock:
    def __init__(self, start: float = 1_000_000.0):
        self.current = start

    def now(self) -> float:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current += seconds


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "pool.db")  # a fresh database for every test


@pytest.fixture
def client(db_path, clock):
    app = create_app(db_path=db_path, config_path=str(CONFIG), clock=clock)
    with TestClient(app) as test_client:
        yield test_client
