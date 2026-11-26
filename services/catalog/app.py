"""Catalog microservice: owns products. First service extracted from the monolith."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException

app = FastAPI(title="Catalog service")

# Seeded from the monolith's product table during migration (same ids and prices,
# which the parity test checks).
PRODUCTS = {
    "p1": {"id": "p1", "name": "Notebook", "price_cents": 450, "currency": "USD"},
    "p2": {"id": "p2", "name": "Fountain pen", "price_cents": 2500, "currency": "USD"},
    "p3": {"id": "p3", "name": "Desk lamp", "price_cents": 3999, "currency": "USD"},
}


@app.get("/health")
def health():
    return {"status": "ok", "service": "catalog"}


@app.get("/products")
def list_products():
    return list(PRODUCTS.values())


@app.get("/products/{product_id}")
def get_product(product_id: str):
    if product_id not in PRODUCTS:
        raise HTTPException(404, "product not found")
    return PRODUCTS[product_id]
