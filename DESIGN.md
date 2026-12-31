# Account Pool Service: Design

Leases pre-provisioned test accounts to concurrent suites and recovers abandoned ones. Python, FastAPI, SQLite.

## Data model

- `accounts`: generation, account_id, type, payload, broken
- `leases`: lease_id, run_id, generation, idempotency_key, request_hash, ttl_seconds, expires_at, released_at
- `lease_accounts`: lease_id, account_id
- `meta`: current_generation

## API

- `POST /leases` (+ `Idempotency-Key`): `{run_id, ttl_seconds, items: [{type, count}]}` → `{lease_id, expires_at, accounts: [{account_id, type, payload}]}`
- `POST /leases/{id}/heartbeat` → `{expires_at}`
- `DELETE /leases/{id}`: release, optionally with `broken_account_ids` → `{lease_id, broken_marked}`
- `DELETE /runs/{run_id}/leases`: release all of a run's leases
- `PUT /inventory`: `{generation_id, accounts}`
- `GET /pool/status`: free, held and broken counts per type

Errors `{code, message, details}`: `409` pool exhausted (retry) or older generation; `410` lease no longer active; `422` invalid request or reused key with a different body; `404` unknown lease; `503` no inventory.

## Concurrency and lifecycle

- One `BEGIN IMMEDIATE` transaction per allocation prevents double allocation.
- A lease is active if unreleased, unexpired and of the current generation. There is no status column.
- Heartbeat (every TTL/3) sets `expires_at = now + ttl_seconds`. No background worker; expired leases are never revived.
- Inventory replacement is atomic under a higher generation, without draining: old leases become inactive.

## Assumptions and decisions

- External account creation and 24-hour trigger; one instance; trusted clients.
- Modes (`exclusive`, `shared` with optional `max_holders`) are set in `account_types.yaml`.
- Allocation is all-or-nothing, with no server-side queue.
- Release and retried requests are idempotent. `broken` accounts are not reallocated.
- The clock is injected, so tests never sleep.

## Limitations

- SQLite has one writer; for scale use PostgreSQL with `SKIP LOCKED`.
- Large requests may starve; a hung suite that keeps its heartbeat holds accounts until replacement.
- Recovered accounts may be dirty. Production needs authentication and metrics.
