"""Legacy monolith: products, customers and orders in one process.

This is the system being strangled. It is deliberately left unchanged while
new services take over its routes behind the gateway.
"""

from __future__ import annotations

import uuid

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="Legacy monolith")

PRODUCTS = {
    "p1": {"id": "p1", "name": "Notebook", "price_cents": 450, "currency": "USD"},
    "p2": {"id": "p2", "name": "Fountain pen", "price_cents": 2500, "currency": "USD"},
    "p3": {"id": "p3", "name": "Desk lamp", "price_cents": 3999, "currency": "USD"},
}
CUSTOMERS = {
    "c1": {"id": "c1", "name": "Amina Otieno", "email": "amina@example.com"},
    "c2": {"id": "c2", "name": "Brian Mwangi", "email": "brian@example.com"},
}
ORDERS: dict[str, dict] = {}


class Item(BaseModel):
    product_id: str
    quantity: int = Field(ge=1)


class OrderRequest(BaseModel):
    customer_id: str
    items: list[Item] = Field(min_length=1)


@app.get("/health")
def health():
    return {"status": "ok", "service": "legacy"}


@app.get("/products")
def list_products():
    return list(PRODUCTS.values())


@app.get("/products/{product_id}")
def get_product(product_id: str):
    if product_id not in PRODUCTS:
        raise HTTPException(404, "product not found")
    return PRODUCTS[product_id]


@app.get("/customers/{customer_id}")
def get_customer(customer_id: str):
    if customer_id not in CUSTOMERS:
        raise HTTPException(404, "customer not found")
    return CUSTOMERS[customer_id]


@app.post("/orders", status_code=201)
def create_order(req: OrderRequest):
    if req.customer_id not in CUSTOMERS:
        raise HTTPException(422, "unknown customer")
    items = []
    for it in req.items:
        product = PRODUCTS.get(it.product_id)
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
