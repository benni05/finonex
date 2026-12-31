"""Concurrency tests against a real server process, over real HTTP.

The assertions are invariants (how many succeed, what is never shared), not the
order in which requests are served, so the outcome does not depend on timing.
"""
import os
import socket
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx2 as httpx
import pytest

from helpers import allocate, ids, load

ROOT = Path(__file__).parent.parent


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_until_ready(process, url, log_path, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and process.poll() is None:
        try:
            httpx.get(f"{url}/openapi.json", timeout=1)
            return
        except httpx.TransportError:
            time.sleep(0.05)
    pytest.fail(f"server did not start:\n{log_path.read_text()}")


@pytest.fixture
def server(tmp_path):
    """A fresh server with its own database for every test."""
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    log_path = tmp_path / "server.log"
    env = os.environ | {
        "POOL_DB": str(tmp_path / "pool.db"),
        "POOL_CONFIG": str(ROOT / "account_types.yaml"),
    }
    command = [sys.executable, "-m", "uvicorn", "--factory", "account_pool.api:create_app",
               "--port", str(port)]
    with open(log_path, "w") as log:
        process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=log)
    try:
        wait_until_ready(process, url, log_path)
        limits = httpx.Limits(max_connections=100)
        with httpx.Client(base_url=url, timeout=30, limits=limits) as client:
            yield client
    finally:
        process.terminate()
        process.wait(timeout=10)


def at_once(count, action):
    """Run action(0..count-1) in parallel, all released at the same moment."""
    barrier = threading.Barrier(count)

    def run(index):
        barrier.wait(timeout=30)
        return action(index)

    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(run, range(count)))


def statuses(responses):
    return Counter(r.status_code for r in responses)


def accounts_of(responses):
    return [account_id for r in responses if r.status_code == 201 for account_id in ids(r)]


def test_exclusive_accounts_are_never_allocated_twice(server):
    load(server, standard=50)

    responses = at_once(100, lambda i: allocate(server, run_id=f"run-{i}", standard=1))

    assert statuses(responses) == {201: 50, 409: 50}
    assert len(set(accounts_of(responses))) == 50


def test_large_requests_are_all_or_nothing(server):
    load(server, standard=300)

    responses = at_once(5, lambda i: allocate(server, run_id=f"run-{i}", standard=100))

    assert statuses(responses) == {201: 3, 409: 2}
    assert len(set(accounts_of(responses))) == 300


def test_failed_mixed_requests_hold_nothing(server):
    load(server, standard=40, admin=10)

    responses = at_once(20, lambda i: allocate(server, run_id=f"run-{i}", standard=3, admin=1))

    assert statuses(responses) == {201: 10, 409: 10}  # limited by the 10 admins
    assert len(ids(allocate(server, standard=10))) == 10  # exactly 40 - 10 * 3
    assert allocate(server, standard=1).status_code == 409


def test_shared_accounts_never_exceed_max_holders(server):
    load(server, readonly=2)  # max_holders: 10

    responses = at_once(30, lambda i: allocate(server, run_id=f"run-{i}", readonly=1))

    assert statuses(responses) == {201: 20, 409: 10}
    assert Counter(accounts_of(responses)) == {"readonly-0": 10, "readonly-1": 10}


def test_simultaneous_retries_create_one_lease(server):
    load(server, standard=50)

    responses = at_once(30, lambda i: allocate(server, key="same-key", standard=1))

    assert statuses(responses) == {201: 1, 200: 29}
    assert len({r.json()["lease_id"] for r in responses}) == 1


def test_an_account_is_never_held_twice_while_leases_churn(server):
    load(server, standard=5)
    held, guard = set(), threading.Lock()
    violations, successes = [], []

    def suite(index):
        for _ in range(20):
            response = allocate(server, run_id=f"run-{index}", standard=2)
            if response.status_code == 409:
                continue
            taken = set(ids(response))
            with guard:
                violations.extend(held & taken)
                held.update(taken)
                successes.append(index)
            time.sleep(0.01)  # keep the lease while other suites allocate
            with guard:
                held.difference_update(taken)  # before the release is sent
            server.delete(f"/leases/{response.json()['lease_id']}").raise_for_status()

    at_once(10, suite)

    assert successes, "no allocation succeeded, so nothing was verified"
    assert violations == []


def test_inventory_replacement_during_allocations(server):
    load(server, generation=1, standard=50)

    def action(index):
        if index == 0:
            load(server, generation=2, standard=50)
            return None
        return allocate(server, run_id=f"run-{index}", standard=1)

    responses = at_once(61, action)[1:]

    assert set(statuses(responses)) <= {201, 409}
    still_active = []
    for response in (r for r in responses if r.status_code == 201):
        beat = server.post(f"/leases/{response.json()['lease_id']}/heartbeat")
        if beat.status_code == 200:
            still_active.append(response)
        else:
            assert beat.json()["code"] == "INVENTORY_REPLACED"
    holders = accounts_of(still_active)
    assert len(holders) == len(set(holders))
