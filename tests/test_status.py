from helpers import allocate, ids, load


def status(client):
    response = client.get("/pool/status")
    assert response.status_code == 200, response.text
    return response.json()["types"]


def counts(free, held=0, broken=0):
    return {"free": free, "held": held, "broken": broken}


def test_status_before_any_inventory(client):
    response = client.get("/pool/status")

    assert response.status_code == 503
    assert response.json()["code"] == "INVENTORY_NOT_LOADED"


def test_counts_are_per_type(client):
    load(client, standard=5, admin=2)
    allocate(client, standard=3)

    assert status(client) == {"admin": counts(free=2), "standard": counts(free=2, held=3)}


def test_a_shared_account_is_counted_once_however_many_hold_it(client):
    load(client, readonly=2)
    for _ in range(3):
        allocate(client, readonly=2)

    assert status(client) == {"readonly": counts(free=0, held=2)}


def test_released_and_expired_leases_count_as_free(client, clock):
    load(client, standard=3)
    released = allocate(client, standard=1).json()["lease_id"]
    allocate(client, ttl=10, standard=1)
    client.delete(f"/leases/{released}")
    clock.advance(10)

    assert status(client) == {"standard": counts(free=3)}


def test_a_broken_account_is_only_counted_as_broken(client):
    load(client, readonly=2)
    first = allocate(client, readonly=1)
    allocate(client, readonly=2)  # the same account is also held by another lease
    client.request("DELETE", f"/leases/{first.json()['lease_id']}",
                   json={"broken_account_ids": ids(first)})

    assert status(client) == {"readonly": counts(free=0, held=1, broken=1)}


def test_replacement_resets_the_counts(client):
    load(client, generation=1, standard=2)
    allocate(client, standard=2)
    load(client, generation=2, standard=4)

    body = client.get("/pool/status").json()

    assert body == {"generation_id": 2, "types": {"standard": counts(free=4)}}
