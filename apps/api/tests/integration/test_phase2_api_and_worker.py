"""Integration tests for Phase 2 endpoints and async worker dispatch optimization."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from fuelnet.config.settings import get_settings
from fuelnet.main import create_app
from fuelnet.repositories.db import get_session_factory, reset_engine
from fuelnet.worker.runner import claim_next_job, process_job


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
def db_session():
    os.environ["DATABASE_URL"] = _resolve_default_db_url()
    get_settings.cache_clear()
    reset_engine()
    factory = get_session_factory()
    with factory() as session:
        session.execute(text("SELECT 1"))
        yield session


@pytest.fixture(scope="module")
def api_client(db_session):
    app = create_app()
    with TestClient(app) as client:
        yield client


def test_network_coverage_endpoint(api_client):
    r = api_client.get("/api/v1/network/coverage")
    assert r.status_code == 200
    body = r.json()
    assert body["meta"]["estimate"] is True
    assert body["meta"]["baseline"] == "SYNTHETIC"
    assert body["meta"]["assumptions"]["urban_congestion_multiplier"] == 1.6
    assert body["summary"]["cell_count"] >= 500
    assert body["summary"]["counts"]["HIGH_DEMAND_UNDERSERVED"] > 0
    assert body["summary"]["counts"]["LOW_DEMAND"] > 0
    assert len(body["features"]) == body["summary"]["cell_count"]


def test_advisor_alternatives_and_compare_consistency(api_client):
    alts = api_client.get("/api/v1/advisor/alternatives")
    assert alts.status_code == 200
    ab = alts.json()
    assert ab["meta"]["estimate"] is True
    assert len(ab["data"]["reality_checks"]) == 24
    assert len(ab["data"]["top_underserved_cells"]) > 0
    assert any(r["diagnosis"] == "CAPACITY_PRESSURE" for r in ab["data"]["reality_checks"])

    cmp_res = api_client.post(
        "/api/v1/advisor/compare",
        json={
            "station_code": "SYN-001",
            "service_time_reduction_pct": 15,
            "extra_gasoline_servers": 2,
            "outside_option_attractiveness": 0.65,
            "urban_congestion_multiplier": 1.6,
        },
    )
    assert cmp_res.status_code == 200
    cb = cmp_res.json()
    assert cb["meta"]["estimate"] is True
    opts = cb["data"]["options"]
    assert opts["new_station"]["demand_shift"]["conservation_check"] == "PASS"
    assert opts["operational_fix"]["meets_service_target"] is False
    assert opts["site_expansion"]["meets_service_target"] is True
    assert cb["data"]["recommended_option"] == "SITE_EXPANSION"
    assert opts["operational_fix"]["queue_relief_efficiency"]["util_drop_pct_per_100k_bhd"] is not None
    assert opts["site_expansion"]["queue_relief_efficiency"]["util_drop_pct_per_100k_bhd"] is not None
    assert opts["new_station"]["economics"]["estimate"] is True
    assert opts["new_station"]["economics"]["break_even_weekly_liters"] < 60_000.0
    assert opts["new_station"]["economics"]["incremental_weekly_liters"] == opts["new_station"]["demand_shift"]["net_new_weekly_volume_l"]


def test_inventory_alerts_and_station_forecast(api_client):
    r = api_client.get("/api/v1/inventory/alerts")
    assert r.status_code == 200
    body = r.json()
    assert body["summary"]["total_tanks"] == 72
    assert body["summary"]["critical_count"] > 0
    assert body["summary"]["schedule_soon_count"] > 0
    assert body["summary"]["healthy_count"] > 0

    inv = api_client.get("/api/v1/stations/SYN-001/inventory")
    assert inv.status_code == 200
    grades = inv.json()["data"]["grades"]
    assert len(grades) == 3
    assert grades[0]["safety_stock_p90_l"] is not None
    assert len(grades[0]["forecast_series"]) == 36


def test_dispatch_async_enqueue_worker_solve_and_retrieve(api_client, db_session):
    # Clear any stale queued jobs before claiming our newly submitted job.
    db_session.execute(text("DELETE FROM fnp.jobs WHERE status = 'QUEUED'"))
    db_session.commit()

    # Authenticate as planner before submitting a dispatch optimization job
    tok = api_client.post("/api/v1/auth/login", json={"username": "planner", "password": "planner123"}).json()["access_token"]
    planner_headers = {"Authorization": f"Bearer {tok}"}

    resp = api_client.post(
        "/api/v1/dispatch/runs",
        headers=planner_headers,
        json={
            "plan_date": "2026-04-05",
            "depot_code": "DEPOT-01",
            "planning_horizon_hours": 36,
            "solver": {"maximum_runtime_seconds": 3, "peak_penalty_enabled": True},
            "allow_noncritical_dropped_deliveries": True,
        },
    )
    assert resp.status_code == 202
    queued = resp.json()
    run_id = queued["run_id"]
    assert queued["status"] == "QUEUED"

    job = claim_next_job(db_session)
    assert job is not None
    assert job["job_type"] == "DISPATCH_OPTIMIZATION"
    process_job(db_session, job, graph=api_client.app.state.road_graph)

    detail = api_client.get(f"/api/v1/dispatch/runs/{run_id}")
    assert detail.status_code == 200
    db = detail.json()
    assert db["status"] == "COMPLETED"
    assert db["solver_status"] == "FEASIBLE"
    assert db["runtime_ms"] is not None and db["runtime_ms"] < 6000
    assert db["summary"]["validation_status"] == "PASS"
    assert len(db["routes"]) >= 1
    assert db["summary"]["total_fuel_delivered_l"] > 0

    # Regression guard: zero CRITICAL orders left unserved behind SCHEDULE_SOON orders.
    alerts_items = api_client.get("/api/v1/inventory/alerts").json()["items"]
    critical_codes = {i["station_code"] for i in alerts_items if i["alert_status"] == "CRITICAL"}
    unserved_critical = [u for u in db["unserved_orders"] if u.get("urgency") == "CRITICAL"]
    served_codes = {st["station_code"] for rt in db["routes"] for st in rt["stops"]}
    served_non_critical = served_codes - critical_codes
    if served_non_critical:
        assert len(unserved_critical) == 0, f"CRITICAL orders dropped while non-critical served: {unserved_critical}"

    lst = api_client.get("/api/v1/dispatch/runs")
    assert lst.status_code == 200
    assert any(item["run_id"] == run_id for item in lst.json()["items"])
