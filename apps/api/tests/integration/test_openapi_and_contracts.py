"""OpenAPI schema contract & ResponseMeta / X-Request-ID audit across analytical endpoints."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fuelnet.config.settings import get_settings
from fuelnet.main import create_app
from fuelnet.repositories.db import reset_engine


def _resolve_default_db_url() -> str:
    env_url = os.environ.get("DATABASE_URL")
    if env_url:
        return env_url
    env_file = Path(__file__).resolve().parents[4] / ".env"
    values: dict[str, str] = {}
    if env_file.exists():
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip()
    pwd = values.get("POSTGRES_PASSWORD", "fuelnet_dev_only")
    port = values.get("POSTGRES_HOST_PORT", "5436")
    return f"postgresql+psycopg://fuelnet:{pwd}@localhost:{port}/fuelnet"


@pytest.fixture(scope="module")
def api_client():
    os.environ["DATABASE_URL"] = _resolve_default_db_url()
    get_settings.cache_clear()
    reset_engine()
    app = create_app()
    with TestClient(app) as client:
        yield client


def _schema_has_meta(spec: dict, schema: dict) -> bool:
    if "$ref" in schema:
        ref_name = schema["$ref"].split("/")[-1]
        schema = spec["components"]["schemas"][ref_name]
    props = schema.get("properties", {})
    return "meta" in props


def test_openapi_declares_response_meta_on_analytical_endpoints(api_client):
    spec = api_client.app.openapi()
    assert spec["info"]["title"] == "Fuel Network Planner API"
    expected_paths = [
        ("/api/v1/network/metadata", "get"),
        ("/api/v1/network/governorates", "get"),
        ("/api/v1/network/roads", "get"),
        ("/api/v1/network/load", "get"),
        ("/api/v1/network/coverage", "get"),
        ("/api/v1/stations/{station_id}", "get"),
        ("/api/v1/stations/{station_id}/profile", "get"),
        ("/api/v1/stations/{station_id}/inventory", "get"),
        ("/api/v1/advisor/alternatives", "get"),
        ("/api/v1/advisor/compare", "post"),
        ("/api/v1/inventory/alerts", "get"),
        ("/api/v1/dispatch/runs", "get"),
        ("/api/v1/dispatch/runs/{run_id}", "get"),
        ("/api/v1/simulations/what-if", "post"),
        ("/api/v1/simulations/scenarios", "post"),
        ("/api/v1/simulations/scenarios", "get"),
        ("/api/v1/simulations/compare", "get"),
        ("/api/v1/simulations/scenarios/{scenario_id}", "get"),
        ("/api/v1/simulations/scenarios/{scenario_id}/zoning", "patch"),
        ("/api/v1/simulations/scenarios/{scenario_id}/exact-dispatch", "get"),
        ("/api/v1/land-signals", "get"),
        ("/api/v1/land-signals/ingest", "post"),
        ("/api/v1/land-signals/{signal_id}/zoning", "patch"),
    ]
    for path, method in expected_paths:
        op = spec["paths"][path][method]
        ok_code = "201" if "201" in op["responses"] else "200"
        schema = op["responses"][ok_code]["content"]["application/json"]["schema"]
        assert _schema_has_meta(spec, schema), f"{method.upper()} {path} missing ResponseMeta in OpenAPI schema"


@pytest.mark.parametrize(
    "endpoint",
    [
        "/api/v1/network/metadata",
        "/api/v1/network/governorates",
        "/api/v1/network/roads?limit=5",
        "/api/v1/network/load",
        "/api/v1/network/coverage",
        "/api/v1/stations/SYN-001",
        "/api/v1/stations/SYN-001/profile",
        "/api/v1/stations/SYN-001/inventory",
        "/api/v1/advisor/alternatives",
        "/api/v1/inventory/alerts",
        "/api/v1/dispatch/runs",
        "/api/v1/simulations/scenarios",
        "/api/v1/land-signals",
    ],
)
def test_analytical_endpoints_return_meta_and_request_id(api_client, endpoint):
    r = api_client.get(endpoint, headers={"X-Request-ID": "audit-req-check"})
    assert r.status_code == 200
    assert r.headers.get("X-Request-ID") == "audit-req-check"
    meta = r.json()["meta"]
    assert meta["estimate"] is True
    assert meta["baseline"] == "SYNTHETIC"
    assert isinstance(meta["model_version"], str) and meta["model_version"]
    assert isinstance(meta["assumptions"], dict)
