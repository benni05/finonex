"""Releasing a lease and reporting accounts that must not be handed out again."""
from helpers import allocate, ids, load


def release(client, lease_id, broken):
    return client.request("DELETE", f"/leases/{lease_id}", json={"broken_account_ids": broken})


def start_lease(client, **counts):
    return allocate(client, **counts).json()["lease_id"]


def test_broken_account_is_not_allocated_again(client):
    load(client, standard=2)
    lease_id = start_lease(client, standard=1)

    response = release(client, lease_id, ["standard-0"])

    assert response.status_code == 200
    assert response.json()["broken_marked"] == ["standard-0"]
    assert ids(allocate(client, standard=1)) == ["standard-1"]
    assert allocate(client, standard=1).status_code == 409


def test_request_that_broken_accounts_make_impossible_returns_422(client):
    load(client, standard=2)
    release(client, start_lease(client, standard=1), ["standard-0"])

    response = allocate(client, standard=2)

    assert response.status_code == 422
    assert response.json()["code"] == "REQUEST_EXCEEDS_INVENTORY"


def test_reporting_an_account_of_another_lease_changes_nothing(client):
    load(client, standard=2)
    mine = start_lease(client, standard=1)
    start_lease(client, standard=1)

    response = release(client, mine, ["standard-0", "standard-1"])

    assert response.status_code == 422
    assert response.json()["code"] == "ACCOUNT_NOT_IN_LEASE"
    assert client.post(f"/leases/{mine}/heartbeat").status_code == 200  # not released
    client.delete(f"/leases/{mine}")
    assert ids(allocate(client, standard=1)) == ["standard-0"]  # not marked


def test_report_from_an_expired_lease_is_ignored(client, clock):
    load(client, standard=1)
    old = start_lease(client, standard=1)
    clock.advance(60)
    allocate(client, standard=1)  # the account now belongs to someone else

    response = release(client, old, ["standard-0"])

    assert response.status_code == 200
    assert response.json()["broken_marked"] == []  # the caller can see it was ignored
    clock.advance(60)
    assert allocate(client, standard=1).status_code == 201


def test_broken_shared_account_gets_no_new_holders(client):
    load(client, viewer=1)
    first = start_lease(client, viewer=1)
    second = start_lease(client, viewer=1)

    release(client, first, ["viewer-0"])

    assert allocate(client, viewer=1).status_code == 422
    assert client.post(f"/leases/{second}/heartbeat").status_code == 200  # keeps its account


def test_new_inventory_clears_broken_accounts(client):
    load(client, generation=1, standard=1)
    release(client, start_lease(client, standard=1), ["standard-0"])
    load(client, generation=2, standard=1)

    assert ids(allocate(client, standard=1)) == ["standard-0"]
