"""DELETE /runs/{run_id}/leases: cleanup by the orchestration layer."""
import pytest

from helpers import allocate, load


def release_run(client, run_id):
    response = client.delete(f"/runs/{run_id}/leases")
    assert response.status_code == 200, response.text
    return response.json()["released"]


def test_releases_all_leases_of_one_run_only(client):
    load(client, standard=3)
    allocate(client, run_id="a", standard=1)
    allocate(client, run_id="a", standard=1)
    other = allocate(client, run_id="b", standard=1).json()["lease_id"]

    assert release_run(client, "a") == 2

    assert client.post(f"/leases/{other}/heartbeat").status_code == 200
    assert allocate(client, standard=2).status_code == 201


def test_is_idempotent(client):
    load(client, standard=1)
    allocate(client, run_id="a", standard=1)

    assert release_run(client, "a") == 1
    assert release_run(client, "a") == 0
    assert release_run(client, "never-seen") == 0


def test_does_not_count_expired_leases(client, clock):
    load(client, standard=1)
    allocate(client, run_id="a", standard=1)
    clock.advance(60)

    assert release_run(client, "a") == 0


@pytest.mark.parametrize("url_run_id", ["team/A", "team%2FA"], ids=["plain", "encoded"])
def test_run_id_may_contain_a_slash(client, url_run_id):
    load(client, standard=1)
    allocate(client, run_id="team/A", standard=1)

    assert release_run(client, url_run_id) == 1
