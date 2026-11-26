"""Orders microservice: owns orders.

It does not own customers or products. It asks the catalog service for prices
and, because customers have not been migrated yet, asks the legacy monolith
for customers. That dependency on the monolith is normal mid-migration.
"""

from __future__ import annotations

import os
import uuid

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

CATALOG_URL = os.getenv("CATALOG_URL", "http://catalog:8000")
CUSTOMERS_URL = os.getenv("CUSTOMERS_URL", "http://legacy:8000")

app = FastAPI(title="Orders service")
ORDERS: dict[str, dict] = {}


class Item(BaseModel):
    product_id: str
    quantity: int = Field(ge=1)


class OrderRequest(BaseModel):
    customer_id: str
    items: list[Item] = Field(min_length=1)


def _client() -> httpx.AsyncClient:
    if getattr(app.state, "client", None) is None:
        app.state.client = httpx.AsyncClient(timeout=3.0)
    return app.state.client


async def _fetch(url: str) -> dict | None:
    try:
        r = await _client().get(url)
    except httpx.HTTPError:
        raise HTTPException(503, "dependency unavailable")
    if r.status_code == 404:
        return None
    if r.status_code != 200:
        raise HTTPException(503, "dependency unavailable")
    return r.json()


@app.get("/health")
def health():
    return {"status": "ok", "service": "orders"}


@app.post("/orders", status_code=201)
async def create_order(req: OrderRequest):
    if await _fetch(f"{CUSTOMERS_URL}/customers/{req.customer_id}") is None:
        raise HTTPException(422, "unknown customer")
    items = []
    for it in req.items:
        product = await _fetch(f"{CATALOG_URL}/products/{it.product_id}")
        if product is None:
            raise HTTPException(422, f"unknown product {it.product_id}")
        items.append({"product_id": it.product_id, "quantity": it.quantity,
                      "unit_price_cents": product["price_cents"]})
    order = {
        "id": "o-" + uuid.uuid4().hex[:10],
        "customer_id": req.customer_id,
        "items": items,
        "total_cents": sum(i["quantity"] * i["unit_price_cents"] for i in items),
        "currency": "USD",
        "status": "created",
    }
    ORDERS[order["id"]] = order
    return order


@app.get("/orders/{order_id}")
def get_order(order_id: str):
    if order_id not in ORDERS:
        raise HTTPException(404, "order not found")
    return ORDERS[order_id]
