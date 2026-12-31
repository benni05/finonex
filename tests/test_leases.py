"""Allocation and release. account_types.yaml: standard/admin are exclusive,
readonly is shared (max 10 holders), viewer is shared without a limit."""
import pytest


def load(client, generation=1, **counts):
    accounts = [
        {"account_id": f"{account_type}-{i}", "type": account_type}
        for account_type, count in counts.items()
        for i in range(count)
    ]
    response = client.put("/inventory", json={"generation_id": generation, "accounts": accounts})
    assert response.status_code == 200, response.text


def allocate(client, ttl=60, **counts):
    items = [{"type": t, "count": n} for t, n in counts.items()]
    return client.post("/leases", json={"run_id": "run-1", "ttl_seconds": ttl, "items": items})


def ids(response):
    assert response.status_code == 201, response.text
    return [account["account_id"] for account in response.json()["accounts"]]


def test_exclusive_account_is_not_given_twice(client):
    load(client, standard=2)
    first = ids(allocate(client, standard=1))
    second = ids(allocate(client, standard=1))
    third = allocate(client, standard=1)

    assert set(first).isdisjoint(second)
    assert third.status_code == 409
    assert third.json()["code"] == "NOT_ENOUGH_FREE_ACCOUNTS"


def test_released_account_is_available_again(client):
    load(client, standard=1)
    lease = allocate(client, standard=1).json()

    assert client.delete(f"/leases/{lease['lease_id']}").status_code == 200
    assert ids(allocate(client, standard=1)) == ["standard-0"]


def test_releasing_twice_succeeds_and_does_not_free_the_new_holder(client):
    load(client, standard=1)
    old = allocate(client, standard=1).json()["lease_id"]
    client.delete(f"/leases/{old}")
    allocate(client, standard=1)

    assert client.delete(f"/leases/{old}").status_code == 200
    assert allocate(client, standard=1).status_code == 409


def test_releasing_an_unknown_lease_returns_404(client):
    response = client.delete("/leases/nope")
    assert response.status_code == 404
    assert response.json()["code"] == "LEASE_NOT_FOUND"


@pytest.mark.parametrize("seconds, status", [(59, 409), (60, 201)], ids=["before", "at-expiry"])
def test_account_is_freed_when_the_lease_expires(client, clock, seconds, status):
    load(client, standard=1)
    allocate(client, ttl=60, standard=1)
    clock.advance(seconds)

    assert allocate(client, standard=1).status_code == status


def test_failed_mixed_request_takes_nothing(client):
    load(client, standard=2, admin=1)
    allocate(client, admin=1)

    assert allocate(client, standard=2, admin=1).status_code == 409
    assert len(ids(allocate(client, standard=2))) == 2


def test_one_lease_never_holds_the_same_shared_account_twice(client):
    load(client, viewer=3)
    assert len(set(ids(allocate(client, viewer=3)))) == 3


def test_shared_holders_are_spread_evenly(client):
    load(client, viewer=2)
    taken = [ids(allocate(client, viewer=1))[0] for _ in range(4)]
    assert sorted(taken) == ["viewer-0", "viewer-0", "viewer-1", "viewer-1"]


def test_shared_account_stops_at_max_holders(client):
    load(client, readonly=1)
    for _ in range(10):
        assert ids(allocate(client, readonly=1)) == ["readonly-0"]

    assert allocate(client, readonly=1).status_code == 409


@pytest.mark.parametrize(
    "counts, code",
    [({"nope": 1}, "UNKNOWN_ACCOUNT_TYPE"), ({"standard": 3}, "REQUEST_EXCEEDS_INVENTORY"),
     ({"admin": 1}, "REQUEST_EXCEEDS_INVENTORY"), ({"standard": 0}, "INVALID_REQUEST")],
    ids=["unknown-type", "more-than-inventory", "type-not-in-inventory", "zero-count"],
)
def test_impossible_requests_return_422(client, counts, code):
    load(client, standard=2)
    response = allocate(client, **counts)

    assert response.status_code == 422
    assert response.json()["code"] == code


def test_duplicate_type_in_one_request_is_rejected(client):
    load(client, standard=2)
    item = {"type": "standard", "count": 1}
    response = client.post("/leases", json={"run_id": "run-1", "items": [item, item]})

    assert response.status_code == 422


def test_allocation_before_any_inventory_returns_503(client):
    response = allocate(client, standard=1)
    assert response.status_code == 503
    assert response.json()["code"] == "INVENTORY_NOT_LOADED"


def test_new_inventory_ignores_old_leases(client):
    load(client, generation=1, standard=1)
    old = allocate(client, standard=1).json()["lease_id"]
    load(client, generation=2, standard=1)  # same account id, new generation

    assert ids(allocate(client, standard=1)) == ["standard-0"]
    assert client.delete(f"/leases/{old}").status_code == 200
    assert allocate(client, standard=1).status_code == 409


def test_allocation_returns_payload_and_expiry(client, clock):
    account = {"account_id": "standard-0", "type": "standard", "payload": {"username": "u0"}}
    client.put("/inventory", json={"generation_id": 1, "accounts": [account]})

    lease = allocate(client, ttl=30, standard=1).json()

    assert lease["accounts"] == [account]
    assert lease["expires_at"] == clock.now() + 30


def test_releasing_a_shared_lease_frees_only_its_own_slot(client):
    load(client, readonly=1)
    leases = [allocate(client, readonly=1).json()["lease_id"] for _ in range(10)]

    client.delete(f"/leases/{leases[0]}")

    assert allocate(client, readonly=1).status_code == 201
    assert allocate(client, readonly=1).status_code == 409


@pytest.mark.parametrize("ttl", [0, 601], ids=["too-short", "too-long"])
def test_ttl_out_of_range_is_rejected(client, ttl):
    load(client, standard=1)
    response = allocate(client, ttl=ttl, standard=1)

    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_REQUEST"
