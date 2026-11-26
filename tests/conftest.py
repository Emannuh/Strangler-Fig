"""Load every service in-process and wire them together without Docker.

Each service has its own app.py, so they are imported under unique module
names. A host-based transport lets the gateway and orders service call the
others over "HTTP" exactly as they would in Docker Compose.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import httpx
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SERVICES = ROOT / "services"


def load_service(name: str):
    mod_name = f"svc_{name}"
    spec = importlib.util.spec_from_file_location(mod_name, SERVICES / name / "app.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


class HostRouter(httpx.AsyncBaseTransport):
    """Send each request to the in-process ASGI app named by its host."""

    def __init__(self, apps: dict[str, object], down: set[str] | None = None) -> None:
        self.transports = {h: httpx.ASGITransport(app=a) for h, a in apps.items()}
        self.down = down if down is not None else set()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host in self.down or host not in self.transports:
            raise httpx.ConnectError(f"{host} unreachable", request=request)
        return await self.transports[host].handle_async_request(request)


@pytest.fixture
def services():
    legacy = load_service("legacy")
    catalog = load_service("catalog")
    orders = load_service("orders")
    gateway = load_service("gateway")
    down: set[str] = set()
    router = HostRouter({"legacy": legacy.app, "catalog": catalog.app, "orders": orders.app}, down)
    orders.app.state.client = httpx.AsyncClient(transport=router)
    gateway.app.state.client = httpx.AsyncClient(transport=router)
    return {"legacy": legacy, "catalog": catalog, "orders": orders,
            "gateway": gateway, "down": down}


@pytest.fixture(scope="session")
def openapi():
    return yaml.safe_load((ROOT / "api" / "openapi.yaml").read_text(encoding="utf-8"))
