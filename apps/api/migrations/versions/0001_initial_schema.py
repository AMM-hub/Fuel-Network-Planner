"""Initial Fuel Network Planner fnp schema (EPSG:32639).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-25
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE SCHEMA IF NOT EXISTS fnp;

CREATE TABLE fnp.fuel_grades (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code VARCHAR(20) UNIQUE NOT NULL,
    display_name VARCHAR(50) NOT NULL
);

CREATE TABLE fnp.data_sources (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_key VARCHAR(100) UNIQUE NOT NULL,
    source_url TEXT,
    source_type VARCHAR(30) NOT NULL,
    license_label TEXT,
    attribution_text TEXT,
    spatial_resolution VARCHAR(60),
    source_date TIMESTAMPTZ,
    fetched_at TIMESTAMPTZ,
    content_hash VARCHAR(64)
);

CREATE TABLE fnp.model_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    model_type VARCHAR(50) NOT NULL,
    model_version VARCHAR(50) NOT NULL,
    input_hash VARCHAR(64) NOT NULL,
    data_window_start TIMESTAMPTZ,
    data_window_end TIMESTAMPTZ,
    assumptions JSONB NOT NULL,
    provenance JSONB NOT NULL,
    synthetic_baseline BOOLEAN NOT NULL DEFAULT TRUE,
    is_estimate BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_model_runs_is_estimate CHECK (is_estimate = TRUE)
);

CREATE TABLE fnp.scenario_definitions (
    id VARCHAR(64) PRIMARY KEY,
    display_name VARCHAR(120) NOT NULL,
    description TEXT,
    seed INTEGER NOT NULL,
    generator_version VARCHAR(32) NOT NULL,
    start_date DATE NOT NULL,
    days INTEGER NOT NULL,
    station_count INTEGER NOT NULL,
    hourly_grade_rows INTEGER NOT NULL,
    config_hash VARCHAR(64) NOT NULL,
    dataset_hash VARCHAR(64) NOT NULL,
    is_synthetic BOOLEAN NOT NULL DEFAULT TRUE,
    manifest JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE fnp.governorates (
    code VARCHAR(30) PRIMARY KEY,
    display_name VARCHAR(80) NOT NULL,
    population_reference NUMERIC(14,2) NOT NULL,
    population_source_id UUID REFERENCES fnp.data_sources(id),
    is_synthetic_boundary BOOLEAN NOT NULL DEFAULT TRUE,
    geom geometry(MultiPolygon, 32639) NOT NULL
);
CREATE INDEX ix_governorates_geom ON fnp.governorates USING GIST (geom);

CREATE TABLE fnp.road_nodes (
    id BIGINT PRIMARY KEY,
    geom geometry(Point, 32639) NOT NULL
);
CREATE INDEX ix_road_nodes_geom ON fnp.road_nodes USING GIST (geom);

CREATE TABLE fnp.road_segments (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_id UUID REFERENCES fnp.data_sources(id),
    source_feature_id TEXT,
    from_node_id BIGINT NOT NULL REFERENCES fnp.road_nodes(id),
    to_node_id BIGINT NOT NULL REFERENCES fnp.road_nodes(id),
    road_class VARCHAR(30) NOT NULL,
    road_name VARCHAR(160),
    speed_kph NUMERIC(6,2) NOT NULL,
    length_m NUMERIC(12,2) NOT NULL,
    one_way SMALLINT NOT NULL DEFAULT 0,
    truck_access BOOLEAN NOT NULL DEFAULT TRUE,
    geom geometry(LineString, 32639) NOT NULL,
    CONSTRAINT ck_road_segments_speed_positive CHECK (speed_kph > 0),
    CONSTRAINT ck_road_segments_one_way CHECK (one_way IN (-1, 0, 1)),
    CONSTRAINT ck_road_segments_length_positive CHECK (length_m > 0)
);
CREATE INDEX ix_road_segments_geom ON fnp.road_segments USING GIST (geom);
CREATE INDEX ix_road_segments_class ON fnp.road_segments (road_class);

CREATE TABLE fnp.demand_cells (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    cell_code VARCHAR(100) UNIQUE NOT NULL,
    governorate_code VARCHAR(30) REFERENCES fnp.governorates(code),
    geom geometry(Polygon, 32639) NOT NULL,
    area_km2 NUMERIC(10,5) NOT NULL,
    population_estimate NUMERIC(14,2) NOT NULL DEFAULT 0,
    population_method VARCHAR(60) NOT NULL,
    population_source_id UUID REFERENCES fnp.data_sources(id),
    population_density NUMERIC(14,4),
    road_exposure_index NUMERIC(12,5),
    demand_index NUMERIC(8,5),
    confidence NUMERIC(4,3),
    CONSTRAINT ck_demand_cells_confidence CHECK (confidence IS NULL OR (confidence BETWEEN 0 AND 1))
);
CREATE INDEX ix_demand_cells_geom ON fnp.demand_cells USING GIST (geom);

CREATE TABLE fnp.stations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    station_code VARCHAR(40) UNIQUE NOT NULL,
    display_name VARCHAR(100) NOT NULL,
    cluster_code VARCHAR(60) NOT NULL,
    governorate_code VARCHAR(30) REFERENCES fnp.governorates(code),
    scenario_id VARCHAR(64) REFERENCES fnp.scenario_definitions(id),
    geom geometry(Point, 32639) NOT NULL,
    input_geom geometry(Point, 32639) NOT NULL,
    snapped_road_segment_id BIGINT REFERENCES fnp.road_segments(id),
    snap_offset_m NUMERIC(8,2),
    snap_confidence NUMERIC(4,3),
    opening_hours JSONB NOT NULL,
    is_synthetic BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_stations_is_synthetic CHECK (is_synthetic = TRUE),
    CONSTRAINT ck_stations_snap_confidence CHECK (snap_confidence IS NULL OR (snap_confidence BETWEEN 0 AND 1))
);
CREATE INDEX ix_stations_geom ON fnp.stations USING GIST (geom);
CREATE INDEX ix_stations_cluster ON fnp.stations (cluster_code);

CREATE TABLE fnp.station_service_pools (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    station_id UUID NOT NULL REFERENCES fnp.stations(id) ON DELETE CASCADE,
    pool_code VARCHAR(40) NOT NULL,
    pool_type VARCHAR(30) NOT NULL,
    effective_servers INTEGER NOT NULL,
    mean_service_minutes NUMERIC(8,3) NOT NULL,
    service_discipline VARCHAR(40) NOT NULL DEFAULT 'FCFS_SHARED',
    allocation_assumption TEXT NOT NULL,
    CONSTRAINT uq_station_pool_code UNIQUE (station_id, pool_code),
    CONSTRAINT ck_pool_type CHECK (pool_type IN ('SHARED_MULTI_GRADE', 'DEDICATED_GRADE')),
    CONSTRAINT ck_pool_effective_servers_positive CHECK (effective_servers > 0),
    CONSTRAINT ck_pool_mean_service_positive CHECK (mean_service_minutes > 0)
);

CREATE TABLE fnp.station_grade_assets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    station_id UUID NOT NULL REFERENCES fnp.stations(id) ON DELETE CASCADE,
    fuel_grade_id UUID NOT NULL REFERENCES fnp.fuel_grades(id),
    service_pool_id UUID NOT NULL REFERENCES fnp.station_service_pools(id) ON DELETE CASCADE,
    pump_positions INTEGER NOT NULL,
    tank_capacity_l NUMERIC(14,2) NOT NULL,
    safe_fill_ratio NUMERIC(4,3) NOT NULL DEFAULT 0.900,
    safety_stock_ratio NUMERIC(4,3) NOT NULL DEFAULT 0.200,
    CONSTRAINT uq_station_grade_asset UNIQUE (station_id, fuel_grade_id),
    CONSTRAINT ck_asset_pump_positions CHECK (pump_positions >= 0),
    CONSTRAINT ck_asset_tank_capacity_positive CHECK (tank_capacity_l > 0),
    CONSTRAINT ck_asset_safe_fill_ratio CHECK (safe_fill_ratio > 0 AND safe_fill_ratio <= 1)
);
CREATE INDEX ix_station_grade_assets_lookup ON fnp.station_grade_assets (station_id, fuel_grade_id);

CREATE TABLE fnp.station_hourly_grade (
    station_id UUID NOT NULL REFERENCES fnp.stations(id) ON DELETE CASCADE,
    fuel_grade_id UUID NOT NULL REFERENCES fnp.fuel_grades(id),
    hour_start TIMESTAMPTZ NOT NULL,
    arrivals_vehicles NUMERIC(12,3) NOT NULL DEFAULT 0,
    served_vehicles NUMERIC(12,3) NOT NULL DEFAULT 0,
    liters_sold NUMERIC(14,2) NOT NULL DEFAULT 0,
    stock_open_l NUMERIC(14,2) NOT NULL DEFAULT 0,
    delivery_liters NUMERIC(14,2) NOT NULL DEFAULT 0,
    stock_close_l NUMERIC(14,2) NOT NULL DEFAULT 0,
    synthetic BOOLEAN NOT NULL DEFAULT TRUE,
    PRIMARY KEY (station_id, fuel_grade_id, hour_start),
    CONSTRAINT ck_station_hourly_synthetic CHECK (synthetic = TRUE),
    CONSTRAINT ck_hourly_arrivals_nonneg CHECK (arrivals_vehicles >= 0),
    CONSTRAINT ck_hourly_served_nonneg CHECK (served_vehicles >= 0),
    CONSTRAINT ck_hourly_liters_nonneg CHECK (liters_sold >= 0),
    CONSTRAINT ck_hourly_stock_open_nonneg CHECK (stock_open_l >= 0),
    CONSTRAINT ck_hourly_delivery_nonneg CHECK (delivery_liters >= 0),
    CONSTRAINT ck_hourly_stock_close_nonneg CHECK (stock_close_l >= 0)
);
CREATE INDEX ix_station_hourly_time ON fnp.station_hourly_grade (hour_start);
CREATE INDEX ix_station_hourly_grade_time ON fnp.station_hourly_grade (fuel_grade_id, hour_start);

CREATE TABLE fnp.depots (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    depot_code VARCHAR(40) UNIQUE NOT NULL,
    display_name VARCHAR(100) NOT NULL,
    geom geometry(Point, 32639) NOT NULL,
    snapped_road_segment_id BIGINT REFERENCES fnp.road_segments(id),
    loading_bays INTEGER NOT NULL DEFAULT 4,
    reload_duration_minutes INTEGER NOT NULL DEFAULT 35,
    is_synthetic BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT ck_depots_is_synthetic CHECK (is_synthetic = TRUE)
);
CREATE INDEX ix_depots_geom ON fnp.depots USING GIST (geom);

CREATE TABLE fnp.fleet_vehicles (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    vehicle_code VARCHAR(40) UNIQUE NOT NULL,
    depot_id UUID NOT NULL REFERENCES fnp.depots(id),
    total_capacity_l NUMERIC(14,2) NOT NULL,
    max_stops INTEGER NOT NULL,
    max_trips_per_shift INTEGER NOT NULL DEFAULT 2,
    shift_start TIME NOT NULL,
    shift_end TIME NOT NULL,
    shift_timezone VARCHAR(40) NOT NULL DEFAULT 'Asia/Bahrain',
    synthetic BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT ck_fleet_vehicles_synthetic CHECK (synthetic = TRUE),
    CONSTRAINT ck_fleet_max_stops CHECK (max_stops > 0),
    CONSTRAINT ck_fleet_max_trips CHECK (max_trips_per_shift BETWEEN 1 AND 5),
    CONSTRAINT ck_fleet_shift_order CHECK (shift_end > shift_start)
);

CREATE TABLE fnp.fleet_compartments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    vehicle_id UUID NOT NULL REFERENCES fnp.fleet_vehicles(id) ON DELETE CASCADE,
    compartment_number INTEGER NOT NULL,
    capacity_l NUMERIC(14,2) NOT NULL,
    CONSTRAINT uq_vehicle_compartment_num UNIQUE (vehicle_id, compartment_number),
    CONSTRAINT ck_compartment_capacity_positive CHECK (capacity_l > 0)
);

CREATE TABLE fnp.compartment_grade_compatibility (
    compartment_id UUID NOT NULL REFERENCES fnp.fleet_compartments(id) ON DELETE CASCADE,
    fuel_grade_id UUID NOT NULL REFERENCES fnp.fuel_grades(id),
    PRIMARY KEY (compartment_id, fuel_grade_id)
);

CREATE TABLE fnp.dispatch_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    model_run_id UUID REFERENCES fnp.model_runs(id),
    plan_date DATE NOT NULL,
    status VARCHAR(25) NOT NULL,
    solver_status VARCHAR(30),
    objective_value NUMERIC(18,4),
    runtime_ms INTEGER,
    assumptions JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX ix_dispatch_runs_date_status ON fnp.dispatch_runs (plan_date, status);

CREATE TABLE fnp.dispatch_routes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dispatch_run_id UUID NOT NULL REFERENCES fnp.dispatch_runs(id) ON DELETE CASCADE,
    vehicle_id UUID NOT NULL REFERENCES fnp.fleet_vehicles(id),
    trip_number INTEGER NOT NULL DEFAULT 1,
    route_sequence INTEGER NOT NULL,
    total_distance_km NUMERIC(12,3),
    total_duration_minutes NUMERIC(12,2),
    CONSTRAINT uq_dispatch_vehicle_trip UNIQUE (dispatch_run_id, vehicle_id, trip_number),
    CONSTRAINT uq_dispatch_route_sequence UNIQUE (dispatch_run_id, route_sequence),
    CONSTRAINT ck_dispatch_trip_number_positive CHECK (trip_number >= 1)
);

CREATE TABLE fnp.dispatch_stops (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    route_id UUID NOT NULL REFERENCES fnp.dispatch_routes(id) ON DELETE CASCADE,
    station_id UUID NOT NULL REFERENCES fnp.stations(id),
    sequence_number INTEGER NOT NULL,
    window_start TIMESTAMPTZ NOT NULL,
    window_end TIMESTAMPTZ NOT NULL,
    arrival_time TIMESTAMPTZ,
    service_start TIMESTAMPTZ,
    departure_time TIMESTAMPTZ,
    CONSTRAINT uq_route_stop_sequence UNIQUE (route_id, sequence_number),
    CONSTRAINT ck_dispatch_stop_window CHECK (window_end >= window_start)
);

CREATE TABLE fnp.dispatch_deliveries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    stop_id UUID NOT NULL REFERENCES fnp.dispatch_stops(id) ON DELETE CASCADE,
    fuel_grade_id UUID NOT NULL REFERENCES fnp.fuel_grades(id),
    liters NUMERIC(14,2) NOT NULL,
    CONSTRAINT uq_stop_delivery_grade UNIQUE (stop_id, fuel_grade_id),
    CONSTRAINT ck_delivery_liters_positive CHECK (liters > 0)
);

CREATE TABLE fnp.dispatch_compartment_loads (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    route_id UUID NOT NULL REFERENCES fnp.dispatch_routes(id) ON DELETE CASCADE,
    compartment_id UUID NOT NULL REFERENCES fnp.fleet_compartments(id),
    fuel_grade_id UUID NOT NULL REFERENCES fnp.fuel_grades(id),
    loaded_liters NUMERIC(14,2) NOT NULL,
    CONSTRAINT uq_route_compartment_load UNIQUE (route_id, compartment_id),
    CONSTRAINT ck_compartment_load_nonneg CHECK (loaded_liters >= 0)
);

CREATE TABLE fnp.simulation_scenarios (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    model_run_id UUID NOT NULL REFERENCES fnp.model_runs(id),
    scenario_name VARCHAR(150) NOT NULL,
    base_scenario_id UUID,
    request_payload JSONB NOT NULL,
    result_payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE fnp.news_sources (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_name VARCHAR(120) NOT NULL,
    feed_url TEXT NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    terms_reference TEXT,
    last_fetched_at TIMESTAMPTZ
);

CREATE TABLE fnp.ingested_articles (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    news_source_id UUID REFERENCES fnp.news_sources(id),
    canonical_url TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    raw_excerpt TEXT NOT NULL,
    published_at TIMESTAMPTZ,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    content_hash VARCHAR(64) NOT NULL,
    CONSTRAINT ck_ingested_url_scheme CHECK (canonical_url ~ '^https?://')
);

CREATE TABLE fnp.land_signals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    news_source_id UUID REFERENCES fnp.news_sources(id),
    ingested_article_id UUID NOT NULL REFERENCES fnp.ingested_articles(id),
    source_url TEXT NOT NULL,
    source_title TEXT NOT NULL,
    headline TEXT NOT NULL,
    area VARCHAR(150),
    signal_type VARCHAR(50) NOT NULL,
    nearest_station_id UUID REFERENCES fnp.stations(id),
    impact_horizon VARCHAR(60),
    published_at TIMESTAMPTZ,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    evidence_excerpt TEXT NOT NULL,
    ai_summary TEXT NOT NULL,
    geom geometry(Point, 32639),
    CONSTRAINT uq_land_signal_source_url UNIQUE (news_source_id, source_url),
    CONSTRAINT ck_land_signals_url_scheme CHECK (source_url ~ '^https?://')
);
CREATE INDEX ix_land_signals_geom ON fnp.land_signals USING GIST (geom);
CREATE INDEX ix_land_signals_published_at ON fnp.land_signals (published_at);
CREATE INDEX ix_land_signals_type_published ON fnp.land_signals (signal_type, published_at);

CREATE TABLE fnp.zoning_reviews (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    signal_id UUID REFERENCES fnp.land_signals(id),
    scenario_id UUID REFERENCES fnp.simulation_scenarios(id),
    parcel_reference TEXT,
    status VARCHAR(30) NOT NULL DEFAULT 'Unverified',
    reviewer_reference TEXT,
    official_reference_url TEXT,
    reviewed_at TIMESTAMPTZ,
    notes TEXT,
    CONSTRAINT ck_zoning_target_exclusive CHECK (
        (signal_id IS NOT NULL AND scenario_id IS NULL) OR
        (signal_id IS NULL AND scenario_id IS NOT NULL)
    ),
    CONSTRAINT ck_zoning_status_enum CHECK (
        status IN ('Unverified', 'Zoning Compatible', 'Restricted', 'Shortlisted')
    )
);

CREATE TABLE fnp.jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    job_type VARCHAR(60) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'QUEUED',
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    result JSONB,
    error_message TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    available_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    locked_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_jobs_status CHECK (status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'FAILED'))
);
CREATE INDEX ix_jobs_status_available ON fnp.jobs (status, available_at);
        """
    )


def downgrade() -> None:
    op.execute(
        """
DROP TABLE IF EXISTS fnp.jobs CASCADE;
DROP TABLE IF EXISTS fnp.zoning_reviews CASCADE;
DROP TABLE IF EXISTS fnp.land_signals CASCADE;
DROP TABLE IF EXISTS fnp.ingested_articles CASCADE;
DROP TABLE IF EXISTS fnp.news_sources CASCADE;
DROP TABLE IF EXISTS fnp.simulation_scenarios CASCADE;
DROP TABLE IF EXISTS fnp.dispatch_compartment_loads CASCADE;
DROP TABLE IF EXISTS fnp.dispatch_deliveries CASCADE;
DROP TABLE IF EXISTS fnp.dispatch_stops CASCADE;
DROP TABLE IF EXISTS fnp.dispatch_routes CASCADE;
DROP TABLE IF EXISTS fnp.dispatch_runs CASCADE;
DROP TABLE IF EXISTS fnp.compartment_grade_compatibility CASCADE;
DROP TABLE IF EXISTS fnp.fleet_compartments CASCADE;
DROP TABLE IF EXISTS fnp.fleet_vehicles CASCADE;
DROP TABLE IF EXISTS fnp.depots CASCADE;
DROP TABLE IF EXISTS fnp.station_hourly_grade CASCADE;
DROP TABLE IF EXISTS fnp.station_grade_assets CASCADE;
DROP TABLE IF EXISTS fnp.station_service_pools CASCADE;
DROP TABLE IF EXISTS fnp.stations CASCADE;
DROP TABLE IF EXISTS fnp.demand_cells CASCADE;
DROP TABLE IF EXISTS fnp.road_segments CASCADE;
DROP TABLE IF EXISTS fnp.road_nodes CASCADE;
DROP TABLE IF EXISTS fnp.governorates CASCADE;
DROP TABLE IF EXISTS fnp.scenario_definitions CASCADE;
DROP TABLE IF EXISTS fnp.model_runs CASCADE;
DROP TABLE IF EXISTS fnp.data_sources CASCADE;
DROP TABLE IF EXISTS fnp.fuel_grades CASCADE;
        """
    )
