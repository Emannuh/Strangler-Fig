"""Gateway behaviour: routing, weights, stickiness, fallback, read-through, admin."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


def gw(services) -> TestClient:
    return TestClient(services["gateway"].app)


def set_weight(services, prefix, weight):
    for r in services["gateway"].app.state.table.routes:
        if r.prefix == prefix:
            r.weight = weight


def test_unlisted_route_goes_to_legacy(services):
    r = gw(services).get("/customers/c1")
    assert r.status_code == 200
    assert r.headers["x-served-by"] == "legacy"


def test_fully_migrated_route_goes_to_new_service(services):
    r = gw(services).get("/products/p1")
    assert r.json()["name"] == "Notebook"
    assert r.headers["x-served-by"] == "catalog"


def test_weight_zero_and_hundred(services):
    set_weight(services, "/orders", 0)
    for i in range(20):
        r = gw(services).get("/orders/x", headers={"X-Client-ID": f"u{i}"})
        assert r.headers["x-served-by"] == "legacy"
    set_weight(services, "/orders", 100)
    r = gw(services).post("/orders", json={"customer_id": "c1",
                                           "items": [{"product_id": "p1", "quantity": 1}]},
                          headers={"X-Client-ID": "u1"})
    assert r.status_code == 201
    assert r.headers["x-served-by"] == "orders"


def test_partial_weight_splits_traffic_and_is_sticky(services):
    set_weight(services, "/orders", 25)
    req = {"customer_id": "c1", "items": [{"product_id": "p1", "quantity": 1}]}
    served = {}
    for i in range(400):
        cid = f"client-{i}"
        served[cid] = gw(services).post("/orders", json=req,
                                        headers={"X-Client-ID": cid}).headers["x-served-by"]
    share = sum(v == "orders" for v in served.values()) / len(served)
    assert 0.15 < share < 0.35
    for cid in list(served)[:20]:
        again = gw(services).post("/orders", json=req, headers={"X-Client-ID": cid})
        assert again.headers["x-served-by"] == served[cid]


def test_get_falls_back_to_legacy_when_new_service_down(services):
    services["down"].add("catalog")
    r = gw(services).get("/products/p2")
    assert r.status_code == 200
    assert r.headers["x-served-by"] == "legacy"
    assert r.headers["x-fallback"] == "true"


def test_post_never_retried_on_legacy(services):
    """Retrying a POST could create the order twice, so it must fail loudly."""
    set_weight(services, "/orders", 100)
    services["down"].add("orders")
    r = gw(services).post("/orders", json={"customer_id": "c1",
                                           "items": [{"product_id": "p1", "quantity": 1}]})
    assert r.status_code == 502
    assert services["legacy"].ORDERS == {}


def test_read_through_finds_order_created_before_migration(services):
    set_weight(services, "/orders", 0)
    created = gw(services).post("/orders", json={"customer_id": "c1",
                                                 "items": [{"product_id": "p1", "quantity": 1}]})
    oid = created.json()["id"]
    set_weight(services, "/orders", 100)
    r = gw(services).get(f"/orders/{oid}")
    assert r.status_code == 200
    assert r.headers["x-served-by"] == "legacy"
    assert r.headers["x-fallback"] == "true"


def test_query_string_and_404_pass_through(services):
    r = gw(services).get("/products/missing?verbose=1")
    assert r.status_code == 404
    assert r.headers["x-served-by"] == "catalog"


# ----------------------------------------------------------------- admin API

def test_admin_disabled_without_token(services, monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    r = gw(services).put("/_gateway/routes", json={"prefix": "/orders", "weight": 100})
    assert r.status_code == 403


def test_admin_rejects_bad_token(services, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    r = gw(services).put("/_gateway/routes", json={"prefix": "/orders", "weight": 100},
                         headers={"X-Admin-Token": "wrong"})
    assert r.status_code == 401


def test_admin_shifts_traffic(services, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    r = gw(services).put("/_gateway/routes", json={"prefix": "/orders", "weight": 100},
                         headers={"X-Admin-Token": "s3cret"})
    assert r.json()["weight"] == 100
    routes = gw(services).get("/_gateway/routes").json()["routes"]
    assert next(x for x in routes if x["prefix"] == "/orders")["weight"] == 100


@pytest.mark.parametrize("w", [-1, 101])
def test_admin_validates_weight(services, monkeypatch, w):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    r = gw(services).put("/_gateway/routes", json={"prefix": "/orders", "weight": w},
                         headers={"X-Admin-Token": "s3cret"})
    assert r.status_code == 422


def test_route_table_rejects_unknown_upstream(services):
    RouteTable = services["gateway"].RouteTable
    with pytest.raises(ValueError):
        RouteTable({"default_upstream": "legacy", "upstreams": {"legacy": "http://x"},
                    "routes": [{"prefix": "/a", "upstream": "ghost"}]})
