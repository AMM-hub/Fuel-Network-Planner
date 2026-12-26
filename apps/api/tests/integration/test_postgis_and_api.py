"""Integration tests covering all Phase 1 PostGIS, road graph, snapping, and API gates."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from fuelnet.config.settings import get_settings
from fuelnet.domain.geography.road_graph import DirectedRoadGraph
from fuelnet.domain.geography.snapping import snap_point_to_road
from fuelnet.domain.synthetic.generator import seed_demo_to_db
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


DB_URL = _resolve_default_db_url()


@pytest.fixture(scope="module")
def db_session():
    os.environ["DATABASE_URL"] = DB_URL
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


def test_postgis_schema_indexes_and_valid_geometries(db_session):
    expected_gist = {
        "ix_governorates_geom",
        "ix_road_nodes_geom",
        "ix_road_segments_geom",
        "ix_demand_cells_geom",
        "ix_stations_geom",
        "ix_depots_geom",
        "ix_land_signals_geom",
    }
    expected_btree = {
        "ix_road_segments_class",
        "ix_station_hourly_time",
        "ix_station_hourly_grade_time",
        "ix_station_grade_assets_lookup",
        "ix_dispatch_runs_date_status",
        "ix_land_signals_published_at",
        "ix_land_signals_type_published",
    }
    rows = db_session.execute(
        text("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'fnp'")
    ).all()
    idx_map = {r.indexname: r.indexdef for r in rows}

    for name in expected_gist:
        assert name in idx_map, f"Missing GiST index: {name}"
        assert "using gist" in idx_map[name].lower()
    for name in expected_btree:
        assert name in idx_map, f"Missing B-tree index: {name}"

    # Verify AD-004 schema rules (TIME shift windows & multi-trip uniqueness)
    col_types = {
        r.column_name: r.data_type
        for r in db_session.execute(
            text(
                """
                SELECT column_name, data_type
                FROM information_schema.columns
                WHERE table_schema = 'fnp' AND table_name = 'fleet_vehicles'
                """
            )
        ).all()
    }
    assert col_types["shift_start"] == "time without time zone"
    assert col_types["shift_end"] == "time without time zone"

    uq_def = db_session.execute(
        text(
            """
            SELECT pg_get_constraintdef(c.oid)
            FROM pg_constraint c
            JOIN pg_class t ON t.oid = c.conrelid
            JOIN pg_namespace n ON n.oid = t.relnamespace
            WHERE n.nspname = 'fnp' AND t.relname = 'dispatch_routes' AND c.conname = 'uq_dispatch_vehicle_trip'
            """
        )
    ).scalar_one()
    assert "dispatch_run_id" in uq_def and "vehicle_id" in uq_def and "trip_number" in uq_def

    # Zero invalid geometries & all SRID 32639
    invalid = db_session.execute(
        text(
            """
            SELECT
                (SELECT COUNT(*) FROM fnp.governorates WHERE NOT ST_IsValid(geom) OR ST_SRID(geom) <> 32639) +
                (SELECT COUNT(*) FROM fnp.road_nodes WHERE NOT ST_IsValid(geom) OR ST_SRID(geom) <> 32639) +
                (SELECT COUNT(*) FROM fnp.road_segments WHERE NOT ST_IsValid(geom) OR ST_SRID(geom) <> 32639) +
                (SELECT COUNT(*) FROM fnp.demand_cells WHERE NOT ST_IsValid(geom) OR ST_SRID(geom) <> 32639) +
                (SELECT COUNT(*) FROM fnp.stations WHERE NOT ST_IsValid(geom) OR ST_SRID(geom) <> 32639) +
                (SELECT COUNT(*) FROM fnp.depots WHERE NOT ST_IsValid(geom) OR ST_SRID(geom) <> 32639)
            """
        )
    ).scalar_one()
    assert invalid == 0


def test_seeded_completeness_and_osm_snapping(db_session):
    assert db_session.execute(text("SELECT COUNT(*) FROM fnp.governorates")).scalar_one() == 4
    assert db_session.execute(text("SELECT COUNT(*) FROM fnp.road_segments")).scalar_one() > 1000
    assert db_session.execute(text("SELECT COUNT(*) FROM fnp.stations")).scalar_one() == 24
    assert db_session.execute(text("SELECT COUNT(*) FROM fnp.stations WHERE snapped_road_segment_id IS NULL")).scalar_one() == 0
    assert db_session.execute(text("SELECT COUNT(*) FROM fnp.station_service_pools")).scalar_one() == 48
    assert db_session.execute(text("SELECT COUNT(*) FROM fnp.station_hourly_grade")).scalar_one() == 155_520
    assert db_session.execute(text("SELECT COUNT(*) FROM fnp.fleet_vehicles")).scalar_one() == 5

    # Offshore Gulf point must be rejected by snapping
    offshore = snap_point_to_road(db_session, longitude=50.90, latitude=26.20, max_distance_m=150.0)
    assert offshore.snapped is False
    assert offshore.rejection_reason is not None

    # Central Manama road point must snap cleanly
    onshore = snap_point_to_road(db_session, longitude=50.585, latitude=26.224, max_distance_m=250.0)
    assert onshore.snapped is True
    assert onshore.offset_m is not None and onshore.offset_m <= 250.0
    assert onshore.confidence is not None and 0.0 <= onshore.confidence <= 1.0


def test_in_memory_directed_road_graph_and_latency(db_session):
    graph = DirectedRoadGraph.from_db(db_session)
    assert graph.is_loaded is True
    meta = graph.metadata()
    assert meta.node_count > 1000
    assert meta.directed_edge_count > 1000

    # Pick two station-snapped coordinates and measure shortest-path latency
    pts = db_session.execute(
        text("SELECT ST_X(geom) AS x, ST_Y(geom) AS y FROM fnp.stations ORDER BY station_code LIMIT 2")
    ).all()
    src = graph.nearest_node_id(float(pts[0].x), float(pts[0].y))
    dst = graph.nearest_node_id(float(pts[1].x), float(pts[1].y))

    # Warm call + timed call
    _ = graph.shortest_path_minutes(src, dst)
    t0 = time.perf_counter()
    dist = graph.shortest_path_minutes(src, dst)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert dist is None or dist >= 0.0
    assert elapsed_ms < 50.0, f"Unexpectedly slow Dijkstra lookup: {elapsed_ms:.2f} ms"


def test_api_health_and_metadata(api_client):
    h = api_client.get("/health")
    assert h.status_code == 200
    hb = h.json()
    assert hb["status"] == "ok"
    assert hb["database_connected"] is True
    assert hb["road_graph"]["loaded"] is True

    m = api_client.get("/api/v1/network/metadata")
    assert m.status_code == 200
    mb = m.json()
    assert mb["meta"]["estimate"] is True
    assert mb["meta"]["baseline"] == "SYNTHETIC"
    assert mb["data"]["governorate_count"] == 4
    assert mb["data"]["fleet_vehicle_count"] == 5
    assert "OpenStreetMap" in mb["data"]["osm_attribution"]


def test_api_governorates_and_roads(api_client):
    g = api_client.get("/api/v1/network/governorates")
    assert g.status_code == 200
    gb = g.json()
    assert gb["type"] == "FeatureCollection"
    assert len(gb["features"]) == 4

    r = api_client.get("/api/v1/network/roads", params={"road_class": "motorway,trunk", "limit": 200})
    assert r.status_code == 200
    rb = r.json()
    assert rb["type"] == "FeatureCollection"
    assert len(rb["features"]) > 0


def test_api_network_load_peak_vs_offpeak_and_unstable_guard(api_client):
    peak = api_client.get("/api/v1/network/load", params={"hour": 7, "day_type": "weekday", "fuel_grade": "ALL"})
    assert peak.status_code == 200
    pb = peak.json()
    assert pb["meta"]["estimate"] is True
    assert pb["meta"]["baseline"] == "SYNTHETIC"
    assert pb["meta"]["assumptions_available"] is True
    assert len(pb["features"]) == 24

    # At least SYN-001 should be overloaded / UNSTABLE at weekday 07:00 peak
    syn001_peak = next(f for f in pb["features"] if f["properties"]["station_code"] == "SYN-001")
    assert syn001_peak["properties"]["status"] == "RED"
    assert syn001_peak["properties"]["queue_state"] == "UNSTABLE"
    assert syn001_peak["properties"]["wait_time_minutes"] is None
    assert len(syn001_peak["properties"]["pool_metrics"]) == 2
    pool_codes = {p["pool_code"] for p in syn001_peak["properties"]["pool_metrics"]}
    assert pool_codes == {"GASOLINE_SHARED", "DIESEL_DEDICATED"}

    # Overnight 03:00 should be calm (GREEN) with finite wait
    offpeak = api_client.get("/api/v1/network/load", params={"hour": 3, "day_type": "weekday", "fuel_grade": "ALL"})
    assert offpeak.status_code == 200
    ob = offpeak.json()
    assert ob["summary"]["green_count"] >= 20
    syn001_night = next(f for f in ob["features"] if f["properties"]["station_code"] == "SYN-001")
    assert syn001_night["properties"]["status"] == "GREEN"
    assert syn001_night["properties"]["queue_state"] == "FINITE"
    assert syn001_night["properties"]["wait_time_minutes"] is not None

    # Grade filter accepts 91, 95, DIESEL
    diesel = api_client.get("/api/v1/network/load", params={"hour": 7, "day_type": "weekday", "fuel_grade": "DIESEL"})
    assert diesel.status_code == 200
    d_props = diesel.json()["features"][0]["properties"]
    assert d_props["limiting_pool_code"] == "DIESEL_DEDICATED"


def test_api_station_detail_profile_and_inventory(api_client):
    det = api_client.get("/api/v1/stations/SYN-001")
    assert det.status_code == 200
    db = det.json()
    assert db["meta"]["estimate"] is True
    assert db["data"]["is_synthetic"] is True
    assert db["data"]["snapped_road_segment_id"] is not None
    assert len(db["data"]["service_pools"]) == 2
    assert len(db["data"]["grade_assets"]) == 3

    prof = api_client.get("/api/v1/stations/SYN-001/profile")
    assert prof.status_code == 200
    pb = prof.json()
    assert len(pb["data"]["weekday"]) == 24
    assert len(pb["data"]["weekend"]) == 24
    assert any(pt["queue_state"] == "UNSTABLE" and pt["wait_time_minutes"] is None for pt in pb["data"]["weekday"])

    inv = api_client.get("/api/v1/stations/SYN-001/inventory", params={"hours": 48})
    assert inv.status_code == 200
    ib = inv.json()
    assert len(ib["data"]["grades"]) == 3
    assert len(ib["data"]["grades"][0]["recent_series"]) == 48


def test_seed_demo_reproducibility_check(db_session):
    # Re-run with --reset and verify dataset_hash matches original manifest.
    data_dir = get_settings().data_dir
    prev_hash = db_session.execute(
        text("SELECT dataset_hash FROM fnp.scenario_definitions WHERE id = 'demo-42017'")
    ).scalar_one()
    manifest = seed_demo_to_db(db_session, data_dir=data_dir, seed=42017, start="2026-01-05", days=90, stations_count=24, reset=True)
    assert manifest["dataset_hash"] == prev_hash
    assert manifest["integrity_checks"]["status"] == "PASS"
