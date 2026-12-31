"""A request that is sent again with the same Idempotency-Key."""
from fastapi.testclient import TestClient

from account_pool.api import create_app

from helpers import allocate, ids, load


def test_retry_returns_the_same_lease_without_allocating_again(client):
    load(client, standard=2)
    first = allocate(client, key="k1", standard=1)
    retry = allocate(client, key="k1", standard=1)

    assert (first.status_code, retry.status_code) == (201, 200)
    assert retry.json() == first.json()
    assert allocate(client, standard=1).status_code == 201  # one account is still free


def test_retry_succeeds_even_when_the_pool_is_now_full(client):
    load(client, standard=1)
    first = ids(allocate(client, key="k1", standard=1))

    assert ids(allocate(client, key="k1", standard=1)) == first


def test_order_of_items_does_not_change_the_request(client):
    load(client, standard=1, admin=1)
    first = allocate(client, key="k1", standard=1, admin=1)
    retry = allocate(client, key="k1", admin=1, standard=1)

    assert retry.status_code == 200
    assert retry.json() == first.json()


def test_same_key_with_a_different_request_is_rejected(client):
    load(client, standard=2)
    allocate(client, key="k1", standard=1)

    response = allocate(client, key="k1", standard=2)

    assert response.status_code == 422
    assert response.json()["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_retry_after_expiry_returns_410(client, clock):
    load(client, standard=1)
    allocate(client, ttl=60, key="k1", standard=1)
    clock.advance(60)

    response = allocate(client, ttl=60, key="k1", standard=1)

    assert response.status_code == 410
    assert response.json()["code"] == "LEASE_EXPIRED"


def test_a_failed_request_does_not_use_up_the_key(client):
    load(client, standard=1)
    holder = allocate(client, standard=1).json()["lease_id"]
    assert allocate(client, key="k1", standard=1).status_code == 409

    client.delete(f"/leases/{holder}")

    assert allocate(client, key="k1", standard=1).status_code == 201


def test_different_keys_create_different_leases(client):
    load(client, standard=2)
    first = ids(allocate(client, key="k1", standard=1))
    second = ids(allocate(client, key="k2", standard=1))

    assert first != second


def test_retry_succeeds_after_its_type_was_removed_from_the_config(
    client, db_path, clock, tmp_path
):
    load(client, viewer=1)
    first = allocate(client, key="k1", viewer=1)

    config = tmp_path / "account_types.yaml"
    config.write_text("types: {standard: {mode: exclusive}}")
    restarted = TestClient(create_app(db_path=db_path, config_path=str(config), clock=clock))
    retry = allocate(restarted, key="k1", viewer=1)

    assert retry.status_code == 200
    assert retry.json() == first.json()
    assert allocate(restarted, key="k2", viewer=1).json()["code"] == "UNKNOWN_ACCOUNT_TYPE"
