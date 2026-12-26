"""Integration tests for Phase 3 What-If Simulator, Immutable Scenarios, Exact Dispatch, and Land Watch."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from fuelnet.config.settings import get_settings
from fuelnet.main import create_app
from fuelnet.repositories.db import get_session_factory, reset_engine
from fuelnet.worker.runner import process_job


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


def _sample_onshore_request(open_hhmm: str = "05:00", close_hhmm: str = "01:00", gas_servers: int = 6) -> dict:
    return {
        "scenario_id": "demo-42017",
        "candidate_site": {"longitude": 50.5380, "latitude": 26.2360, "snap_max_distance_m": 250.0},
        "design": {
            "gasoline_servers": gas_servers,
            "diesel_servers": 2,
            "fuel_grades": ["91", "95", "DIESEL"],
            "tank_capacity_l_by_grade": {"91": 60000.0, "95": 45000.0, "DIESEL": 40000.0},
            "operating_hours": {"days": [0, 1, 2, 3, 4, 5, 6], "open": open_hhmm, "close": close_hhmm},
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


def test_what_if_onshore_conservation_operating_hours_and_offshore_rejection(api_client):
    r_long = api_client.post("/api/v1/simulations/what-if", json=_sample_onshore_request("05:00", "01:00"))
    assert r_long.status_code == 200
    b_long = r_long.json()
    assert b_long["meta"]["estimate"] is True
    assert b_long["meta"]["baseline"] == "SYNTHETIC"
    assert b_long["status"] == "COMPLETED"
    assert b_long["candidate_site"]["snapped"] is True
    assert b_long["candidate_site"]["routing_accessible"] is True
    assert b_long["demand_shift"]["conservation_check"] == "PASS"
    assert b_long["demand_shift"]["open_hours_per_day"] == pytest.approx(20.0)
    assert b_long["demand_shift"]["weekly_candidate_volume_l"] == pytest.approx(
        b_long["demand_shift"]["cannibalized_weekly_volume_l"] + b_long["demand_shift"]["net_new_weekly_volume_l"],
        abs=0.5,
    )
    assert b_long["tanker_impact"]["reconciliation_check"] == "PASS"
    assert b_long["tanker_impact"]["estimation_method"] == "FAST_MARGINAL_ROUTE_ESTIMATE"
    assert b_long["tanker_impact"]["exact_vrp_reoptimization"] == "NOT_RUN"
    assert b_long["queue_relief"]["new_station"]["peak_utilization_pct"] >= 0.0
    assert b_long["economics"]["npv_bhd"] is not None

    # Operating hours MUST actively change Huff attractiveness and captured volume.
    r_short = api_client.post("/api/v1/simulations/what-if", json=_sample_onshore_request("08:00", "18:00"))
    assert r_short.status_code == 200
    b_short = r_short.json()
    assert b_short["demand_shift"]["open_hours_per_day"] == pytest.approx(10.0)
    assert b_short["demand_shift"]["weekly_candidate_volume_l"] < b_long["demand_shift"]["weekly_candidate_volume_l"]

    # Offshore Gulf coordinates MUST be cleanly rejected (snapped=False).
    offshore_req = _sample_onshore_request()
    offshore_req["candidate_site"] = {"longitude": 50.80, "latitude": 26.35, "snap_max_distance_m": 150.0}
    r_off = api_client.post("/api/v1/simulations/what-if", json=offshore_req)
    assert r_off.status_code == 200
    b_off = r_off.json()
    assert b_off["status"] == "REJECTED"
    assert b_off["candidate_site"]["snapped"] is False
    assert b_off["demand_shift"] is None


def test_scenarios_compare_append_only_zoning_and_exact_dispatch_without_station_pollution(api_client, db_session):
    p_tok = api_client.post("/api/v1/auth/login", json={"username": "planner", "password": "planner123"}).json()["access_token"]
    r_tok = api_client.post("/api/v1/auth/login", json={"username": "reviewer", "password": "reviewer123"}).json()["access_token"]
    planner_h = {"Authorization": f"Bearer {p_tok}"}
    reviewer_h = {"Authorization": f"Bearer {r_tok}"}

    created_ids: list[str] = []
    try:
        # Save 2 immutable scenarios
        s1 = api_client.post(
            "/api/v1/simulations/scenarios",
            headers=planner_h,
            json={"scenario_name": "Pytest Scenario A (6 gas bays)", "request": _sample_onshore_request(gas_servers=6)},
        )
        assert s1.status_code == 201
        id1 = s1.json()["id"]
        created_ids.append(id1)

        s2 = api_client.post(
            "/api/v1/simulations/scenarios",
            headers=planner_h,
            json={"scenario_name": "Pytest Scenario B (4 gas bays)", "request": _sample_onshore_request(gas_servers=4)},
        )
        assert s2.status_code == 201
        id2 = s2.json()["id"]
        created_ids.append(id2)

        # Compare both saved scenarios
        cmp_r = api_client.get(f"/api/v1/simulations/compare?ids={id1},{id2}")
        assert cmp_r.status_code == 200
        scens = cmp_r.json()["scenarios"]
        assert len(scens) == 2
        assert scens[0]["weekly_candidate_volume_l"] > scens[1]["weekly_candidate_volume_l"]

        # Append-only zoning review audit trail (Initial Unverified + 2 human transitions = 3 rows)
        z1 = api_client.patch(
            f"/api/v1/simulations/scenarios/{id1}/zoning",
            headers=reviewer_h,
            json={
                "status": "Shortlisted",
                "parcel_reference": "BLK-410-P1",
                "reviewer_reference": "Test Planner",
                "notes": "Initial UPDA shortlist check.",
            },
        )
        assert z1.status_code == 200
        z2 = api_client.patch(
            f"/api/v1/simulations/scenarios/{id1}/zoning",
            headers=reviewer_h,
            json={
                "status": "Zoning Compatible",
                "parcel_reference": "BLK-410-P1",
                "reviewer_reference": "Test Planner",
                "official_reference_url": "https://planning.bh/en/",
                "notes": "Confirmed commercial corridor parcel.",
            },
        )
        assert z2.status_code == 200
        assert z2.json()["current_zoning_status"] == "Zoning Compatible"
        history = z2.json()["zoning_review_history"]
        assert len(history) == 3
        assert history[0]["status"] == "Zoning Compatible"
        assert history[1]["status"] == "Shortlisted"
        assert history[2]["status"] == "Unverified"

        # Exact OR-Tools dispatch comparison (Adjustment #1: ZERO writes to fnp.stations!)
        station_count_before = db_session.execute(text("SELECT COUNT(*) FROM fnp.stations")).scalar_one()
        assert station_count_before == 24

        q_res = api_client.post(f"/api/v1/simulations/scenarios/{id1}/exact-dispatch", headers=planner_h)
        assert q_res.status_code == 202
        job_id = q_res.json()["job_id"]

        # Claim this exact job atomically (so a concurrent worker cannot cause a flaky None).
        # If an already-running worker container grabbed it first, wait for completion instead.
        import time

        job_row = db_session.execute(
            text(
                """
                UPDATE fnp.jobs
                SET status = 'RUNNING', attempts = attempts + 1, locked_at = NOW()
                WHERE id = CAST(:jid AS uuid) AND status = 'QUEUED'
                RETURNING id::text AS id, job_type, payload, attempts, max_attempts
                """
            ),
            {"jid": job_id},
        ).mappings().first()
        db_session.commit()

        if job_row is not None:
            process_job(db_session, dict(job_row), graph=api_client.app.state.road_graph)
        else:
            deadline = time.time() + 30.0
            while time.time() < deadline:
                st = db_session.execute(
                    text("SELECT status FROM fnp.jobs WHERE id = CAST(:jid AS uuid)"),
                    {"jid": job_id},
                ).scalar()
                if st in ("COMPLETED", "FAILED"):
                    break
                time.sleep(0.5)

        comp_res = api_client.get(f"/api/v1/simulations/scenarios/{id1}/exact-dispatch")
        assert comp_res.status_code == 200
        comp = comp_res.json()
        assert comp["status"] == "COMPLETED"
        assert comp["solver_status"] in ("FEASIBLE", "OPTIMAL")
        assert comp["delta_summary"]["candidate_station_inserted_into_fnp_stations"] is False
        assert comp["assumptions"]["fnp_stations_untouched"] is True

        station_count_after = db_session.execute(text("SELECT COUNT(*) FROM fnp.stations")).scalar_one()
        assert station_count_after == 24

        # Immutable detail snapshot returns both zoning history and exact comparison
        detail = api_client.get(f"/api/v1/simulations/scenarios/{id1}")
        assert detail.status_code == 200
        assert detail.json()["current_zoning_status"] == "Zoning Compatible"
        assert detail.json()["exact_dispatch_comparison"]["status"] == "COMPLETED"
    finally:
        for sid in created_ids:
            db_session.execute(
                text("DELETE FROM fnp.jobs WHERE job_type = 'SCENARIO_EXACT_DISPATCH' AND payload->>'scenario_id' = :sid"),
                {"sid": sid},
            )
            db_session.execute(text("DELETE FROM fnp.simulation_dispatch_comparisons WHERE scenario_id = CAST(:sid AS uuid)"), {"sid": sid})
            db_session.execute(text("DELETE FROM fnp.zoning_reviews WHERE scenario_id = CAST(:sid AS uuid)"), {"sid": sid})
            db_session.execute(text("DELETE FROM fnp.simulation_scenarios WHERE id = CAST(:sid AS uuid)"), {"sid": sid})
        db_session.commit()


def test_land_watch_ingest_and_append_only_zoning(api_client, db_session):
    a_tok = api_client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
    admin_h = {"Authorization": f"Bearer {a_tok}"}
    ing = api_client.post("/api/v1/land-signals/ingest", headers=admin_h, json={"run_async": False})
    assert ing.status_code == 200
    res = ing.json()["result"]
    assert res["articles_ingested"] == 6
    assert res["signals_validated"] == 6
    assert res["signals_rejected"] == 0

    lst = api_client.get("/api/v1/land-signals")
    assert lst.status_code == 200
    body = lst.json()
    assert body["meta"]["estimate"] is True
    assert len(body["items"]) >= 6
    sig = body["items"][0]
    sig_id = sig["id"]
    assert sig["validation_status"] == "VALIDATED"
    assert sig["source_url"].startswith("https://")
    assert sig["evidence_excerpt"]
    assert sig["nearest_station_code"] is not None

    # Clean prior test reviews for this signal if re-run, then append 2 transitions and assert both remain.
    db_session.execute(text("DELETE FROM fnp.zoning_reviews WHERE signal_id = CAST(:sid AS uuid)"), {"sid": sig_id})
    db_session.commit()
    try:
        r1 = api_client.patch(
            f"/api/v1/land-signals/{sig_id}/zoning",
            headers=admin_h,
            json={"status": "Shortlisted", "reviewer_reference": "Pytest Planner", "notes": "First review."},
        )
        assert r1.status_code == 200
        r2 = api_client.patch(
            f"/api/v1/land-signals/{sig_id}/zoning",
            headers=admin_h,
            json={"status": "Restricted", "reviewer_reference": "Pytest Planner", "notes": "Zoning buffer restriction."},
        )
        assert r2.status_code == 200
        assert r2.json()["current_zoning_status"] == "Restricted"
        hist = r2.json()["zoning_review_history"]
        assert len(hist) == 2
        assert hist[0]["status"] == "Restricted"
        assert hist[1]["status"] == "Shortlisted"
    finally:
        db_session.execute(text("DELETE FROM fnp.zoning_reviews WHERE signal_id = CAST(:sid AS uuid)"), {"sid": sig_id})
        db_session.commit()
