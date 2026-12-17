# Strangler Fig Architecture

A gateway sits in front of a legacy monolith and new microservices. Routes move from the monolith to the new services one at a time, by percentage, while clients keep calling the same API.

---

## Services

```mermaid
flowchart LR
    C["Clients<br/>X-Client-ID"] --> G["Gateway :8080<br/>FastAPI + httpx"]
    ADM["Operator"] -- "PUT /_gateway/routes<br/>X-Admin-Token" --> G

    G --> L["legacy :8001<br/>products · customers · orders"]
    G --> CAT["catalog :8002<br/>products"]
    G --> O["orders :8003<br/>orders"]

    O -- "CATALOG_URL<br/>prices" --> CAT
    O -- "CUSTOMERS_URL<br/>customer lookup" --> L

    SPEC[["api/openapi.yaml<br/>the contract"]] -. "tested against" .-> L
    SPEC -. "tested against" .-> CAT
    SPEC -. "tested against" .-> O
```

| Service | Path | Owns |
|---|---|---|
| `gateway` | `services/gateway` | Routing table (`routes.yaml`), canary split, fallback, admin API, `X-Served-By` header |
| `legacy` | `services/legacy` | The monolith: products, customers and orders |
| `catalog` | `services/catalog` | Products (fully migrated) |
| `orders` | `services/orders` | Orders (canary at 25%). Calls catalog for prices and legacy for customers |

Each service is its own container built from its own `Dockerfile`, wired together in `docker-compose.yml`.

## How the gateway routes a request

```mermaid
flowchart TB
    R["Incoming request"] --> M{"Longest prefix match<br/>in routes.yaml?"}
    M -- "no" --> LEG["Send to legacy<br/>default_upstream"]
    M -- "yes" --> H["bucket = sha256(prefix:client id) mod 100"]
    H --> W{"bucket below weight?"}
    W -- "no" --> LEG
    W -- "yes" --> NEW["Send to new service"]
    NEW --> E{"Error, 5xx or 404?"}
    E -- "no" --> OK["Return response<br/>X-Served-By: new service"]
    E -- "yes" --> S{"GET or HEAD?"}
    S -- "no" --> ERR["Return as-is<br/>never retry a write"]
    S -- "yes" --> F{"fallback for errors / 5xx<br/>read_through for 404"}
    F -- "enabled" --> RETRY["Retry on legacy<br/>X-Fallback: true"]
    F -- "disabled" --> ERR
    LEG --> OK2["Return response<br/>X-Served-By: legacy"]
```

- **Sticky canary:** the hash of route prefix plus `X-Client-ID` puts each client permanently on one side, so a user does not flip between implementations. Requests without the header get a random key.
- **Safe fallback:** only `GET`/`HEAD` are retried on legacy, so a failed `POST /orders` can never create a duplicate order.
- **Read-through:** a `404` from the new service on a `read_through` route is retried on legacy, so records created before the migration are still found.
- **Runtime shifting:** `PUT /_gateway/routes` changes a route's weight live. It is disabled unless `ADMIN_TOKEN` is set.

## Migration timeline

```mermaid
flowchart LR
    P0["Phase 0<br/>gateway in front<br/>all legacy"] --> P1["Phase 1<br/>/products to catalog 100%"]
    P1 --> P2["Phase 2 · current<br/>/orders 25% to orders"]
    P2 --> P3["Phase 3<br/>/orders 100%"]
    P3 --> P4["Phase 4<br/>customers service<br/>retire monolith"]
```

## Testing strategy

| Test | File | Guards against |
|---|---|---|
| Contract | `tests/test_contract.py` | Any service drifting from `api/openapi.yaml` |
| Parity | `tests/test_parity.py` | A new service answering differently from the legacy code it replaces |
| Gateway | `tests/test_gateway.py` | Routing, weights, stickiness, fallback, read-through and admin API regressions |

All three run every service in-process, so no Docker is needed for the unit suite.

## CI pipeline

Defined in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml). Runs on every push to `main` and on every pull request.

```mermaid
flowchart LR
    PUSH["push to main / PR"] --> T

    subgraph T["Job 1 · test"]
        direction TB
        T1["Python 3.12"] --> T2["pip install<br/>requirements-dev.txt"] --> T3["pytest -q<br/>contract, parity, gateway"]
    end

    T -- "pass" --> C

    subgraph C["Job 2 · compose smoke test"]
        direction TB
        C1["docker compose up --build<br/>4 containers"] --> C2["Wait for /_gateway/health"]
        C2 --> C3["/products/p1 served by catalog"]
        C3 --> C4["/customers/c1 served by legacy"]
        C4 --> C5["docker compose down<br/>always"]
    end
```

The smoke test checks the real containers end to end through the gateway, using the `X-Served-By` header to prove each route lands where `routes.yaml` says.
