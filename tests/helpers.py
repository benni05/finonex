"""Shortcuts shared by the tests."""


def load(client, generation=1, **counts):
    """Load an inventory, for example load(client, standard=2)."""
    accounts = [
        {"account_id": f"{account_type}-{i}", "type": account_type}
        for account_type, count in counts.items()
        for i in range(count)
    ]
    response = client.put("/inventory", json={"generation_id": generation, "accounts": accounts})
    assert response.status_code == 200, response.text


def allocate(client, ttl=60, key=None, run_id="run-1", **counts):
    items = [{"type": t, "count": n} for t, n in counts.items()]
    body = {"run_id": run_id, "ttl_seconds": ttl, "items": items}
    headers = {"Idempotency-Key": key} if key else {}
    return client.post("/leases", json=body, headers=headers)


def ids(response):
    assert response.status_code in (200, 201), response.text
    return [account["account_id"] for account in response.json()["accounts"]]
