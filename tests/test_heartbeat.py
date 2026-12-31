import pytest

from helpers import allocate, load


def heartbeat(client, lease_id):
    return client.post(f"/leases/{lease_id}/heartbeat")


def start_lease(client, ttl=60):
    load(client, standard=1)
    return allocate(client, ttl=ttl, standard=1).json()["lease_id"]


def test_heartbeat_sets_expiry_to_now_plus_ttl(client, clock):
    lease_id = start_lease(client, ttl=60)
    clock.advance(20)

    response = heartbeat(client, lease_id)

    assert response.status_code == 200
    assert response.json() == {"expires_at": clock.now() + 60}  # not old expiry + 60


def test_heartbeats_keep_a_long_run_alive(client, clock):
    lease_id = start_lease(client, ttl=60)
    for _ in range(10):  # 400 seconds, far beyond one TTL
        clock.advance(40)
        assert heartbeat(client, lease_id).status_code == 200

    assert allocate(client, standard=1).status_code == 409


def test_account_is_freed_one_ttl_after_the_last_heartbeat(client, clock):
    lease_id = start_lease(client, ttl=60)
    clock.advance(20)
    heartbeat(client, lease_id)

    clock.advance(59)
    assert allocate(client, standard=1).status_code == 409
    clock.advance(1)
    assert allocate(client, standard=1).status_code == 201


def test_expired_lease_is_not_revived(client, clock):
    lease_id = start_lease(client, ttl=60)
    clock.advance(60)

    response = heartbeat(client, lease_id)

    assert response.status_code == 410
    assert response.json()["code"] == "LEASE_EXPIRED"
    assert allocate(client, standard=1).status_code == 201


@pytest.mark.parametrize(
    "end_lease, code",
    [
        (lambda client, lease_id: client.delete(f"/leases/{lease_id}"), "LEASE_RELEASED"),
        (lambda client, lease_id: load(client, generation=2, standard=1), "INVENTORY_REPLACED"),
    ],
    ids=["released", "inventory-replaced"],
)
def test_heartbeat_on_an_inactive_lease_returns_410(client, end_lease, code):
    lease_id = start_lease(client)
    end_lease(client, lease_id)

    response = heartbeat(client, lease_id)

    assert response.status_code == 410
    assert response.json()["code"] == code


def test_heartbeat_on_an_unknown_lease_returns_404(client):
    assert heartbeat(client, "nope").status_code == 404
