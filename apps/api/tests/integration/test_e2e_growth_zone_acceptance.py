"""Cross-component 'Underserved Growth Zone' end-to-end backend acceptance test."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from fuelnet.config.settings import get_settings
from fuelnet.main import create_app
from fuelnet.repositories.db import get_session_factory, reset_engine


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
        yield session


@pytest.fixture(scope="module")
def api_client(db_session):
    app = create_app()
    with TestClient(app) as client:
        yield client


def test_underserved_growth_zone_full_pipeline_acceptance(api_client, db_session):
    scen_id: str | None = None
    try:
        # 1. Coverage Gap -> pick highest-CGI HIGH_DEMAND_UNDERSERVED cell
        cov = api_client.get("/api/v1/network/coverage")
        assert cov.status_code == 200
        underserved = [
            f for f in cov.json()["features"]
            if f["properties"]["classification"] == "HIGH_DEMAND_UNDERSERVED"
        ]
        assert underserved, "Expected at least one HIGH_DEMAND_UNDERSERVED cell"
        top_feat = max(underserved, key=lambda f: f["properties"]["coverage_gap_index"])
        top_cell_code = top_feat["properties"]["cell_id"]

        # 2. Low-Sales Reality Check & Coverage Distinction
        alts = api_client.get("/api/v1/advisor/alternatives")
        assert alts.status_code == 200
        rc = alts.json()["data"]["reality_checks"]
        cov_counts = alts.json()["data"]["coverage_counts"]
        assert len(rc) == 24
        assert cov_counts["HIGH_DEMAND_UNDERSERVED"] > 0
        assert cov_counts["LOW_DEMAND"] > 0
        assert any(r["diagnosis"] == "CAPACITY_PRESSURE" for r in rc)
        assert any(r["diagnosis"] == "LOW_DEMAND" for r in rc)
        assert alts.json()["meta"]["assumptions"]["station_low_demand_threshold"] == 0.4
        top_match = next(c for c in alts.json()["data"]["top_underserved_cells"] if c["cell_code"] == top_cell_code)

        # 3. 3-Option Expand vs. Build Advisor
        cmp_res = api_client.post(
            "/api/v1/advisor/compare",
            json={
                "station_code": "SYN-001",
                "candidate_cell_code": top_cell_code,
                "service_time_reduction_pct": 15,
                "extra_gasoline_servers": 2,
                "outside_option_attractiveness": 0.65,
            },
        )
        assert cmp_res.status_code == 200
        opts = cmp_res.json()["data"]["options"]
        assert {"operational_fix", "site_expansion", "new_station"} <= set(opts.keys())
        assert opts["new_station"]["demand_shift"]["conservation_check"] == "PASS"

        # 4. What-If Simulator on that growth-zone cell -> Huff + Queue + Tanker reconciliation
        wi_req = {
            "scenario_id": "demo-42017",
            "candidate_site": {
                "longitude": top_match["longitude"],
                "latitude": top_match["latitude"],
                "snap_max_distance_m": 600.0,
            },
            "design": {
                "gasoline_servers": 6,
                "diesel_servers": 2,
                "fuel_grades": ["91", "95", "DIESEL"],
                "tank_capacity_l_by_grade": {"91": 60000.0, "95": 45000.0, "DIESEL": 40000.0},
                "operating_hours": {"days": [0, 1, 2, 3, 4, 5, 6], "open": "05:00", "close": "01:00"},
            },
            "model_options": {
                "huff_alpha": 1.0,
                "travel_time_half_decay_minutes": 5.0,
                "urban_congestion_multiplier": 1.6,
                "outside_option_attractiveness": 0.65,
                "include_economics": True,
                "save_scenario": False,
            },
        }
        wi = api_client.post("/api/v1/simulations/what-if", json=wi_req)
        assert wi.status_code == 200
        wib = wi.json()
        assert wib["status"] == "COMPLETED"
        assert wib["demand_shift"]["conservation_check"] == "PASS"
        assert wib["demand_shift"]["weekly_candidate_volume_l"] == pytest.approx(
            wib["demand_shift"]["cannibalized_weekly_volume_l"] + wib["demand_shift"]["net_new_weekly_volume_l"],
            abs=0.5,
        )
        assert wib["tanker_impact"]["reconciliation_check"] == "PASS"
        assert wib["tanker_impact"]["estimation_method"] == "FAST_MARGINAL_ROUTE_ESTIMATE"
        assert wib["queue_relief"]["new_station"]["peak_utilization_pct"] >= 0.0

        # Authenticate as admin for protected mutations (ingest, save scenario, zoning review)
        tok = api_client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        admin_h = {"Authorization": f"Bearer {tok}"}

        # 5. Land Watch grounded intelligence
        ing = api_client.post("/api/v1/land-signals/ingest", headers=admin_h, json={"run_async": False})
        assert ing.status_code == 200
        assert ing.json()["result"]["signals_validated"] == 6
        ls = api_client.get("/api/v1/land-signals")
        assert ls.status_code == 200
        assert len(ls.json()["items"]) == 6
        assert any(s["nearest_station_code"] is not None for s in ls.json()["items"])

        # 6. Immutable Saved Scenario + Append-Only Human Zoning Gate
        saved = api_client.post(
            "/api/v1/simulations/scenarios",
            headers=admin_h,
            json={"scenario_name": f"Acceptance Growth Zone {top_cell_code}", "request": wi_req},
        )
        assert saved.status_code == 201
        scen_id = saved.json()["id"]

        r1 = api_client.patch(
            f"/api/v1/simulations/scenarios/{scen_id}/zoning",
            headers=admin_h,
            json={"status": "Shortlisted", "parcel_reference": "GZ-101", "notes": "Acceptance review 1."},
        )
        assert r1.status_code == 200
        r2 = api_client.patch(
            f"/api/v1/simulations/scenarios/{scen_id}/zoning",
            headers=admin_h,
            json={"status": "Zoning Compatible", "parcel_reference": "GZ-101", "notes": "Acceptance review 2."},
        )
        assert r2.status_code == 200

        det = api_client.get(f"/api/v1/simulations/scenarios/{scen_id}")
        assert det.status_code == 200
        db_row = det.json()
        assert db_row["input_hash"]
        assert db_row["model_version"] == "simulator-1.0.0"
        assert db_row["assumptions"]["all_values_are_estimates"] is True
        assert db_row["current_zoning_status"] == "Zoning Compatible"
        assert [h["status"] for h in db_row["zoning_review_history"]] == [
            "Zoning Compatible",
            "Shortlisted",
            "Unverified",
        ]
    finally:
        if scen_id:
            db_session.execute(text("DELETE FROM fnp.zoning_reviews WHERE scenario_id = CAST(:sid AS uuid)"), {"sid": scen_id})
            db_session.execute(text("DELETE FROM fnp.simulation_scenarios WHERE id = CAST(:sid AS uuid)"), {"sid": scen_id})
            db_session.commit()
