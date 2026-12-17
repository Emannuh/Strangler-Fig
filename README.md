# Strangler Fig migration demo

An **API-first microservices backend** that is migrated off a legacy monolith using the **Strangler Fig pattern**. A gateway sits in front of everything, and traffic moves to new services one route at a time (by percentage, with automatic fallback) while clients keep using the same API.

```mermaid
flowchart LR
    C[Clients] --> G[Strangler gateway<br/>routes.yaml]
    G -- "/customers (not migrated)" --> L[Legacy monolith<br/>products · customers · orders]
    G -- "/products 100%" --> CAT[Catalog service]
    G -- "/orders 25%" --> O[Orders service]
    G -. "/orders 75%" .-> L
    O -- prices --> CAT
    O -- customers --> L
    G -. "fallback on error,<br/>read-through on 404" .-> L
```

See **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** for the routing decision flow, migration timeline, testing strategy and CI pipeline.

## What it shows

| Concept | Where |
|---|---|
| **API-first**: the contract is written before the code, and every service is tested against it | [api/openapi.yaml](api/openapi.yaml), [tests/test_contract.py](tests/test_contract.py) |
| **Strangler facade**: one entry point, routes moved one by one | [services/gateway/app.py](services/gateway/app.py), [routes.yaml](services/gateway/routes.yaml) |
| **Canary by percentage**, sticky per client (`X-Client-ID`) | `weight` in `routes.yaml` |
| **Safe fallback**: a failing new service falls back to legacy for GET requests only (never retries a POST, which could duplicate an order) | `fallback` |
| **Read-through**: a GET that 404s on the new service is retried on legacy, so records created before the migration are still found | `read_through` |
| **Parity testing**: a new service must answer exactly like the code it replaces | [tests/test_parity.py](tests/test_parity.py) |
| **Runtime traffic shifting** through a token-protected admin API | `PUT /_gateway/routes` |
| **Observability**: every response says who served it | `X-Served-By`, `X-Fallback` headers |

## Migration phases

| Phase | `/products` | `/orders` | `/customers` |
|---|---|---|---|
| 0. Gateway in front, nothing moved | legacy | legacy | legacy |
| 1. Extract catalog | **catalog 100%** | legacy | legacy |
| **2. Extract orders (current state)** | catalog | **orders 25%**, legacy 75% | legacy |
| 3. Orders complete | catalog | orders 100% | legacy |
| 4. Extract customers, retire monolith | catalog | orders | customers service |

## Run it

With Docker:

```bash
cp .env.example .env          # set ADMIN_TOKEN
docker compose up --build
```

Without Docker (tests run every service in-process):

```bash
python -m venv .venv && source .venv/Scripts/activate   # Windows Git Bash
pip install -r requirements-dev.txt
pytest -q
```

## Try the migration

```bash
# Migrated route
curl -i localhost:8080/products/p1                 # X-Served-By: catalog

# Not migrated yet
curl -i localhost:8080/customers/c1                # X-Served-By: legacy

# Canary: about 25% of clients hit the new orders service
for i in $(seq 1 20); do
  curl -s -o /dev/null -D - -X POST localhost:8080/orders \
    -H "Content-Type: application/json" -H "X-Client-ID: user$i" \
    -d '{"customer_id":"c1","items":[{"product_id":"p2","quantity":1}]}' \
  | grep -i x-served-by
done

# Shift all orders traffic to the new service, live
curl -X PUT localhost:8080/_gateway/routes \
  -H "X-Admin-Token: $ADMIN_TOKEN" -H "Content-Type: application/json" \
  -d '{"prefix":"/orders","weight":100}'

# Kill the catalog service: reads fall back to the monolith
docker compose stop catalog
curl -i localhost:8080/products/p1                 # X-Served-By: legacy, X-Fallback: true
```

Each service also exposes its own interactive docs at `/docs` (legacy on :8001, catalog on :8002, orders on :8003).

## Design notes and trade-offs

- **Data ownership during migration.** While `/orders` is split 25/75, new orders live in two stores. Sticky routing keeps each client on one side, and read-through lets the new service "see" legacy orders. A real migration would add a backfill job or change-data-capture before reaching 100%.
- **POST requests are never retried** on the other side. A timeout does not prove the order was not created, so retrying could charge a customer twice. The gateway returns 502 instead.
- **The admin API is off unless `ADMIN_TOKEN` is set**, and compares tokens in constant time. Route weights changed at runtime are not persisted; `routes.yaml` is the source of truth on restart.
- In-memory storage keeps the demo dependency-free. Each service would own its own database in production.
- Containers run as a non-root user.

## Tests

29 tests: contract (every service against the OpenAPI spec), parity (catalog vs legacy, orders vs legacy), and gateway behaviour (routing, weights, stickiness, fallback, read-through, POST safety, admin auth and validation). CI runs them plus a Docker Compose smoke test on every push.
