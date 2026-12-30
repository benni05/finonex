"""Stands in for the external provisioning process: loads a fake inventory.

Usage: python examples/load_stub_inventory.py [--url URL] [--generation N]
"""
import argparse
import json
import time
import urllib.request

COUNTS = {"admin": 20, "standard": 1000, "readonly": 50, "viewer": 10}


def build_accounts() -> list[dict]:
    return [
        {
            "account_id": f"{account_type}-{i:04d}",
            "type": account_type,
            "payload": {"username": f"{account_type}{i}@example.test"},
        }
        for account_type, count in COUNTS.items()
        for i in range(1, count + 1)
    ]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--generation", type=int, default=int(time.time()))
    args = parser.parse_args()

    body = {"generation_id": args.generation, "accounts": build_accounts()}
    request = urllib.request.Request(
        f"{args.url}/inventory",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="PUT",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        print(response.read().decode())


if __name__ == "__main__":
    main()
