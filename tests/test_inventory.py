import sqlite3

import pytest


def inventory(generation, *ids, account_type="standard"):
    return {
        "generation_id": generation,
        "accounts": [{"account_id": i, "type": account_type} for i in ids],
    }


def stored(db_path):
    with sqlite3.connect(db_path) as connection:
        return sorted(connection.execute("SELECT generation, account_id FROM accounts"))


def test_newer_generation_replaces_all_accounts(client, db_path):
    client.put("/inventory", json=inventory(1, "a", "b"))
    response = client.put("/inventory", json=inventory(2, "c"))

    assert response.status_code == 200
    assert response.json() == {"generation_id": 2, "accounts": 1}
    assert stored(db_path) == [(2, "c")]


def test_repeating_the_current_generation_changes_nothing(client, db_path):
    client.put("/inventory", json=inventory(1, "a"))
    response = client.put("/inventory", json=inventory(1, "other"))

    assert response.status_code == 200
    assert stored(db_path) == [(1, "a")]


def test_older_generation_is_rejected(client, db_path):
    client.put("/inventory", json=inventory(2, "a"))
    response = client.put("/inventory", json=inventory(1, "b"))

    assert response.status_code == 409
    assert response.json()["code"] == "INVENTORY_GENERATION_TOO_OLD"
    assert stored(db_path) == [(2, "a")]


@pytest.mark.parametrize(
    "body, code",
    [
        (inventory(2, "x", account_type="nope"), "INVALID_INVENTORY"),
        (inventory(2, "x", "x"), "INVALID_INVENTORY"),
        (inventory(2), "INVALID_REQUEST"),
    ],
    ids=["unknown-type", "duplicate-id", "empty"],
)
def test_rejected_inventory_keeps_the_previous_one(client, db_path, body, code):
    client.put("/inventory", json=inventory(1, "a"))
    response = client.put("/inventory", json=body)

    assert response.status_code == 422
    assert response.json()["code"] == code
    assert stored(db_path) == [(1, "a")]


def test_replacement_deactivates_open_leases(client):
    client.put("/inventory", json=inventory(1, "a"))
    request = {"run_id": "run-1", "items": [{"type": "standard", "count": 1}]}
    old = client.post("/leases", json=request).json()["lease_id"]

    client.put("/inventory", json=inventory(2, "a"))
    new = client.post("/leases", json=request)
    release = client.request("DELETE", f"/leases/{old}", json={"broken_account_ids": ["a"]})

    assert new.status_code == 201
    assert release.status_code == 200  # a no-op
    assert client.post(f"/leases/{old}/heartbeat").json()["code"] == "INVENTORY_REPLACED"
    assert client.post(f"/leases/{new.json()['lease_id']}/heartbeat").status_code == 200
    client.delete(f"/leases/{new.json()['lease_id']}")
    assert client.post("/leases", json=request).status_code == 201  # "a" was not marked
