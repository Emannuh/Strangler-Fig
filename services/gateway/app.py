"""Strangler Fig gateway.

Every client request enters here. A route table decides, per path prefix,
what share of traffic goes to a new microservice instead of the legacy
monolith. Clients never see the migration: the public API stays the same.

Features:
  * longest-prefix routing with a per-route traffic weight (0-100 %)
  * sticky routing: the same X-Client-ID always lands on the same side
  * fallback to legacy for safe (GET) requests when the new service errors
  * read-through: a GET that 404s on the new service is retried on legacy,
    so data created before the migration is still found
  * admin API to shift traffic at runtime, protected by a token
  * X-Served-By response header, so you can watch the migration happen
"""

from __future__ import annotations

import hashlib
import hmac
import os
import uuid
from pathlib import Path

import httpx
import yaml
from fastapi import FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

ROUTES_FILE = Path(os.getenv("ROUTES_FILE", Path(__file__).with_name("routes.yaml")))
HOP_BY_HOP = {"connection", "keep-alive", "transfer-encoding", "content-length",
              "content-encoding", "host", "upgrade", "te", "trailer"}
SAFE_METHODS = {"GET", "HEAD"}


class Route(BaseModel):
    prefix: str
    upstream: str
    weight: int = Field(default=0, ge=0, le=100)
    fallback: bool = True
    read_through: bool = False


class RouteTable:
    def __init__(self, cfg: dict) -> None:
        self.default: str = cfg["default_upstream"]
        self.upstreams: dict[str, str] = {
            name: os.getenv(f"UPSTREAM_{name.upper()}", url)
            for name, url in cfg["upstreams"].items()
        }
        self.routes: list[Route] = [Route(**r) for r in cfg.get("routes", [])]
        for r in self.routes:
            if r.upstream not in self.upstreams:
                raise ValueError(f"route {r.prefix} points at unknown upstream {r.upstream}")

    @classmethod
    def load(cls, path: Path = ROUTES_FILE) -> "RouteTable":
        return cls(yaml.safe_load(path.read_text(encoding="utf-8")))

    def match(self, path: str) -> Route | None:
        best = None
        for r in self.routes:
            if path == r.prefix or path.startswith(r.prefix.rstrip("/") + "/"):
                if best is None or len(r.prefix) > len(best.prefix):
                    best = r
        return best

    def choose(self, path: str, client_key: str) -> tuple[str, Route | None]:
        route = self.match(path)
        if route is None:
            return self.default, None
        bucket = int(hashlib.sha256(f"{route.prefix}:{client_key}".encode()).hexdigest(), 16) % 100
        return (route.upstream if bucket < route.weight else self.default), route


app = FastAPI(title="Strangler Fig gateway")
app.state.table = RouteTable.load()


def _client() -> httpx.AsyncClient:
    if getattr(app.state, "client", None) is None:
        app.state.client = httpx.AsyncClient(timeout=5.0)
    return app.state.client


def _check_admin(token: str | None) -> None:
    expected = os.getenv("ADMIN_TOKEN", "")
    if not expected:
        raise HTTPException(403, "admin API disabled (ADMIN_TOKEN not set)")
    if not token or not hmac.compare_digest(token, expected):
        raise HTTPException(401, "invalid admin token")


# ------------------------------------------------------------------ admin API

class WeightUpdate(BaseModel):
    prefix: str
    weight: int = Field(ge=0, le=100)


@app.get("/_gateway/health")
def health():
    return {"status": "ok", "service": "gateway"}


@app.get("/_gateway/routes")
def get_routes():
    t: RouteTable = app.state.table
    return {"default_upstream": t.default,
            "routes": [r.model_dump() for r in t.routes]}


@app.put("/_gateway/routes")
def set_weight(update: WeightUpdate, x_admin_token: str | None = Header(default=None)):
    _check_admin(x_admin_token)
    for r in app.state.table.routes:
        if r.prefix == update.prefix:
            r.weight = update.weight
            return r.model_dump()
    raise HTTPException(404, "no such route")


# ---------------------------------------------------------------------- proxy

async def _forward(upstream: str, request: Request, path: str, body: bytes) -> httpx.Response:
    url = app.state.table.upstreams[upstream] + path
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP}
    return await _client().request(request.method, url, params=request.query_params,
                                   headers=headers, content=body)


@app.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"])
async def proxy(full_path: str, request: Request):
    path = "/" + full_path
    table: RouteTable = app.state.table
    client_key = request.headers.get("x-client-id") or uuid.uuid4().hex
    upstream, route = table.choose(path, client_key)
    body = await request.body()
    fell_back = False

    try:
        resp = await _forward(upstream, request, path, body)
        should_retry = (
            upstream != table.default
            and route is not None
            and request.method in SAFE_METHODS
            and ((route.fallback and resp.status_code >= 500)
                 or (route.read_through and resp.status_code == 404))
        )
    except httpx.HTTPError:
        resp = None
        should_retry = (upstream != table.default and route is not None
                        and route.fallback and request.method in SAFE_METHODS)

    if should_retry:
        try:
            resp = await _forward(table.default, request, path, body)
            upstream, fell_back = table.default, True
        except httpx.HTTPError:
            resp = None

    if resp is None:
        raise HTTPException(502, "upstream unavailable")

    headers = {k: v for k, v in resp.headers.items() if k.lower() not in HOP_BY_HOP}
    headers["X-Served-By"] = upstream
    if fell_back:
        headers["X-Fallback"] = "true"
    return Response(content=resp.content, status_code=resp.status_code, headers=headers)
