"""Parity tests: a new service must answer exactly like the code it replaces
before traffic is shifted to it."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_catalog_matches_legacy_products(services):
    legacy = TestClient(services["legacy"].app)
    catalog = TestClient(services["catalog"].app)
    assert catalog.get("/products").json() == legacy.get("/products").json()
    for pid in ("p1", "p2", "p3", "missing"):
        a, b = legacy.get(f"/products/{pid}"), catalog.get(f"/products/{pid}")
        assert (a.status_code, a.json()) == (b.status_code, b.json())


def test_orders_totals_match_legacy(services):
    req = {"customer_id": "c2", "items": [{"product_id": "p2", "quantity": 3}]}
    a = TestClient(services["legacy"].app).post("/orders", json=req).json()
    b = TestClient(services["orders"].app).post("/orders", json=req).json()
    for key in ("customer_id", "items", "total_cents", "currency", "status"):
        assert a[key] == b[key]
