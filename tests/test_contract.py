"""API-first contract tests: every service must satisfy api/openapi.yaml."""

from __future__ import annotations

import jsonschema
import pytest
from fastapi.testclient import TestClient


def validate(spec: dict, schema_name: str, instance) -> None:
    schema = {"$ref": f"#/components/schemas/{schema_name}", "components": spec["components"]}
    jsonschema.validate(instance, schema)


def validate_list(spec: dict, schema_name: str, instance) -> None:
    schema = {"type": "array", "items": {"$ref": f"#/components/schemas/{schema_name}"},
              "components": spec["components"]}
    jsonschema.validate(instance, schema)


@pytest.mark.parametrize("svc", ["legacy", "catalog"])
def test_products_match_contract(services, openapi, svc):
    c = TestClient(services[svc].app)
    validate_list(openapi, "Product", c.get("/products").json())
    validate(openapi, "Product", c.get("/products/p1").json())
    r = c.get("/products/nope")
    assert r.status_code == 404
    validate(openapi, "Error", r.json())


def test_customers_match_contract(services, openapi):
    c = TestClient(services["legacy"].app)
    validate(openapi, "Customer", c.get("/customers/c1").json())
    assert c.get("/customers/nope").status_code == 404


@pytest.mark.parametrize("svc", ["legacy", "orders"])
def test_orders_match_contract(services, openapi, svc):
    c = TestClient(services[svc].app)
    req = {"customer_id": "c1", "items": [{"product_id": "p1", "quantity": 2},
                                          {"product_id": "p3", "quantity": 1}]}
    validate(openapi, "OrderRequest", req)
    r = c.post("/orders", json=req)
    assert r.status_code == 201
    order = r.json()
    validate(openapi, "Order", order)
    assert order["total_cents"] == 2 * 450 + 3999
    assert c.get(f"/orders/{order['id']}").json() == order


@pytest.mark.parametrize("svc", ["legacy", "orders"])
@pytest.mark.parametrize("bad", [
    {"customer_id": "ghost", "items": [{"product_id": "p1", "quantity": 1}]},
    {"customer_id": "c1", "items": [{"product_id": "ghost", "quantity": 1}]},
    {"customer_id": "c1", "items": [{"product_id": "p1", "quantity": 0}]},
    {"customer_id": "c1", "items": []},
])
def test_orders_reject_invalid(services, svc, bad):
    assert TestClient(services[svc].app).post("/orders", json=bad).status_code == 422
