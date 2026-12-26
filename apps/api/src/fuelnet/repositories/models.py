"""SQLAlchemy ORM models for the `fnp` schema (EPSG:32639 metric storage)."""
from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from geoalchemy2 import Geometry
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from fuelnet.repositories.db import Base

SCHEMA = "fnp"
SRID = 32639


class FuelGrade(Base):
    __tablename__ = "fuel_grades"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(50), nullable=False)


class DataSource(Base):
    __tablename__ = "data_sources"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(String(30), nullable=False)
    license_label: Mapped[str | None] = mapped_column(Text)
    attribution_text: Mapped[str | None] = mapped_column(Text)
    spatial_resolution: Mapped[str | None] = mapped_column(String(60))
    source_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    content_hash: Mapped[str | None] = mapped_column(String(64))


class ModelRun(Base):
    __tablename__ = "model_runs"
    __table_args__ = (
        CheckConstraint("is_estimate = TRUE", name="ck_model_runs_is_estimate"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    model_type: Mapped[str] = mapped_column(String(50), nullable=False)
    model_version: Mapped[str] = mapped_column(String(50), nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    data_window_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data_window_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    assumptions: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    provenance: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    synthetic_baseline: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_estimate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ScenarioDefinition(Base):
    __tablename__ = "scenario_definitions"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    generator_version: Mapped[str] = mapped_column(String(32), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    days: Mapped[int] = mapped_column(Integer, nullable=False)
    station_count: Mapped[int] = mapped_column(Integer, nullable=False)
    hourly_grade_rows: Mapped[int] = mapped_column(Integer, nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    dataset_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    manifest: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Governorate(Base):
    __tablename__ = "governorates"
    __table_args__ = (
        Index("ix_governorates_geom", "geom", postgresql_using="gist"),
        {"schema": SCHEMA},
    )

    code: Mapped[str] = mapped_column(String(30), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(80), nullable=False)
    population_reference: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    population_source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.data_sources.id")
    )
    is_synthetic_boundary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    geom: Mapped[Any] = mapped_column(Geometry("MULTIPOLYGON", srid=SRID), nullable=False)


class RoadNode(Base):
    __tablename__ = "road_nodes"
    __table_args__ = (
        Index("ix_road_nodes_geom", "geom", postgresql_using="gist"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    geom: Mapped[Any] = mapped_column(Geometry("POINT", srid=SRID), nullable=False)


class RoadSegment(Base):
    __tablename__ = "road_segments"
    __table_args__ = (
        CheckConstraint("speed_kph > 0", name="ck_road_segments_speed_positive"),
        CheckConstraint("one_way IN (-1, 0, 1)", name="ck_road_segments_one_way"),
        CheckConstraint("length_m > 0", name="ck_road_segments_length_positive"),
        Index("ix_road_segments_geom", "geom", postgresql_using="gist"),
        Index("ix_road_segments_class", "road_class"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.data_sources.id")
    )
    source_feature_id: Mapped[str | None] = mapped_column(Text)
    from_node_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey(f"{SCHEMA}.road_nodes.id"), nullable=False
    )
    to_node_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey(f"{SCHEMA}.road_nodes.id"), nullable=False
    )
    road_class: Mapped[str] = mapped_column(String(30), nullable=False)
    road_name: Mapped[str | None] = mapped_column(String(160))
    speed_kph: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    length_m: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    one_way: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    truck_access: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    geom: Mapped[Any] = mapped_column(Geometry("LINESTRING", srid=SRID), nullable=False)


class DemandCell(Base):
    __tablename__ = "demand_cells"
    __table_args__ = (
        CheckConstraint("confidence IS NULL OR (confidence BETWEEN 0 AND 1)", name="ck_demand_cells_confidence"),
        Index("ix_demand_cells_geom", "geom", postgresql_using="gist"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    cell_code: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    governorate_code: Mapped[str | None] = mapped_column(
        String(30), ForeignKey(f"{SCHEMA}.governorates.code")
    )
    geom: Mapped[Any] = mapped_column(Geometry("POLYGON", srid=SRID), nullable=False)
    area_km2: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    population_estimate: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=0)
    population_method: Mapped[str] = mapped_column(String(60), nullable=False)
    population_source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.data_sources.id")
    )
    population_density: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    road_exposure_index: Mapped[Decimal | None] = mapped_column(Numeric(12, 5))
    demand_index: Mapped[Decimal | None] = mapped_column(Numeric(8, 5))
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))


class Station(Base):
    __tablename__ = "stations"
    __table_args__ = (
        CheckConstraint("is_synthetic = TRUE", name="ck_stations_is_synthetic"),
        CheckConstraint(
            "snap_confidence IS NULL OR (snap_confidence BETWEEN 0 AND 1)",
            name="ck_stations_snap_confidence",
        ),
        Index("ix_stations_geom", "geom", postgresql_using="gist"),
        Index("ix_stations_cluster", "cluster_code"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    station_code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    cluster_code: Mapped[str] = mapped_column(String(60), nullable=False)
    governorate_code: Mapped[str | None] = mapped_column(
        String(30), ForeignKey(f"{SCHEMA}.governorates.code")
    )
    scenario_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey(f"{SCHEMA}.scenario_definitions.id")
    )
    geom: Mapped[Any] = mapped_column(Geometry("POINT", srid=SRID), nullable=False)
    input_geom: Mapped[Any] = mapped_column(Geometry("POINT", srid=SRID), nullable=False)
    snapped_road_segment_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey(f"{SCHEMA}.road_segments.id")
    )
    snap_offset_m: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    snap_confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    opening_hours: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    service_pools: Mapped[list[StationServicePool]] = relationship(
        back_populates="station", cascade="all, delete-orphan"
    )
    grade_assets: Mapped[list[StationGradeAsset]] = relationship(
        back_populates="station", cascade="all, delete-orphan"
    )


class StationServicePool(Base):
    """AD-006: Shared multi-grade gasoline pool (91/95) vs dedicated Diesel pool."""

    __tablename__ = "station_service_pools"
    __table_args__ = (
        UniqueConstraint("station_id", "pool_code", name="uq_station_pool_code"),
        CheckConstraint(
            "pool_type IN ('SHARED_MULTI_GRADE', 'DEDICATED_GRADE')",
            name="ck_pool_type",
        ),
        CheckConstraint("effective_servers > 0", name="ck_pool_effective_servers_positive"),
        CheckConstraint("mean_service_minutes > 0", name="ck_pool_mean_service_positive"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    station_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.stations.id", ondelete="CASCADE"), nullable=False
    )
    pool_code: Mapped[str] = mapped_column(String(40), nullable=False)
    pool_type: Mapped[str] = mapped_column(String(30), nullable=False)
    effective_servers: Mapped[int] = mapped_column(Integer, nullable=False)
    mean_service_minutes: Mapped[Decimal] = mapped_column(Numeric(8, 3), nullable=False)
    service_discipline: Mapped[str] = mapped_column(String(40), nullable=False, default="FCFS_SHARED")
    allocation_assumption: Mapped[str] = mapped_column(Text, nullable=False)

    station: Mapped[Station] = relationship(back_populates="service_pools")
    grade_assets: Mapped[list[StationGradeAsset]] = relationship(back_populates="service_pool")


class StationGradeAsset(Base):
    __tablename__ = "station_grade_assets"
    __table_args__ = (
        UniqueConstraint("station_id", "fuel_grade_id", name="uq_station_grade_asset"),
        CheckConstraint("pump_positions >= 0", name="ck_asset_pump_positions"),
        CheckConstraint("tank_capacity_l > 0", name="ck_asset_tank_capacity_positive"),
        CheckConstraint("safe_fill_ratio > 0 AND safe_fill_ratio <= 1", name="ck_asset_safe_fill_ratio"),
        Index("ix_station_grade_assets_lookup", "station_id", "fuel_grade_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    station_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.stations.id", ondelete="CASCADE"), nullable=False
    )
    fuel_grade_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.fuel_grades.id"), nullable=False
    )
    service_pool_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{SCHEMA}.station_service_pools.id", ondelete="CASCADE"),
        nullable=False,
    )
    pump_positions: Mapped[int] = mapped_column(Integer, nullable=False)
    tank_capacity_l: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    safe_fill_ratio: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False, default=Decimal("0.900"))
    safety_stock_ratio: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False, default=Decimal("0.200"))

    station: Mapped[Station] = relationship(back_populates="grade_assets")
    service_pool: Mapped[StationServicePool] = relationship(back_populates="grade_assets")
    fuel_grade: Mapped[FuelGrade] = relationship()


class StationHourlyGrade(Base):
    __tablename__ = "station_hourly_grade"
    __table_args__ = (
        CheckConstraint("synthetic = TRUE", name="ck_station_hourly_synthetic"),
        CheckConstraint("arrivals_vehicles >= 0", name="ck_hourly_arrivals_nonneg"),
        CheckConstraint("served_vehicles >= 0", name="ck_hourly_served_nonneg"),
        CheckConstraint("liters_sold >= 0", name="ck_hourly_liters_nonneg"),
        CheckConstraint("stock_open_l >= 0", name="ck_hourly_stock_open_nonneg"),
        CheckConstraint("delivery_liters >= 0", name="ck_hourly_delivery_nonneg"),
        CheckConstraint("stock_close_l >= 0", name="ck_hourly_stock_close_nonneg"),
        Index("ix_station_hourly_time", "hour_start"),
        Index("ix_station_hourly_grade_time", "fuel_grade_id", "hour_start"),
        {"schema": SCHEMA},
    )

    station_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.stations.id", ondelete="CASCADE"), primary_key=True
    )
    fuel_grade_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.fuel_grades.id"), primary_key=True
    )
    hour_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    arrivals_vehicles: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False, default=0)
    served_vehicles: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False, default=0)
    liters_sold: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=0)
    stock_open_l: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=0)
    delivery_liters: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=0)
    stock_close_l: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=0)
    synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Depot(Base):
    __tablename__ = "depots"
    __table_args__ = (
        CheckConstraint("is_synthetic = TRUE", name="ck_depots_is_synthetic"),
        Index("ix_depots_geom", "geom", postgresql_using="gist"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    depot_code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    geom: Mapped[Any] = mapped_column(Geometry("POINT", srid=SRID), nullable=False)
    snapped_road_segment_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey(f"{SCHEMA}.road_segments.id")
    )
    loading_bays: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    reload_duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=35)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class FleetVehicle(Base):
    """AD-004: Recurring daily local TIME shift windows and multi-trip shift cap."""

    __tablename__ = "fleet_vehicles"
    __table_args__ = (
        CheckConstraint("synthetic = TRUE", name="ck_fleet_vehicles_synthetic"),
        CheckConstraint("max_stops > 0", name="ck_fleet_max_stops"),
        CheckConstraint("max_trips_per_shift BETWEEN 1 AND 5", name="ck_fleet_max_trips"),
        CheckConstraint("shift_end > shift_start", name="ck_fleet_shift_order"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vehicle_code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    depot_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.depots.id"), nullable=False
    )
    total_capacity_l: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    max_stops: Mapped[int] = mapped_column(Integer, nullable=False)
    max_trips_per_shift: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    shift_start: Mapped[time] = mapped_column(Time, nullable=False)
    shift_end: Mapped[time] = mapped_column(Time, nullable=False)
    shift_timezone: Mapped[str] = mapped_column(String(40), nullable=False, default="Asia/Bahrain")
    synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class FleetCompartment(Base):
    __tablename__ = "fleet_compartments"
    __table_args__ = (
        UniqueConstraint("vehicle_id", "compartment_number", name="uq_vehicle_compartment_num"),
        CheckConstraint("capacity_l > 0", name="ck_compartment_capacity_positive"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vehicle_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{SCHEMA}.fleet_vehicles.id", ondelete="CASCADE"),
        nullable=False,
    )
    compartment_number: Mapped[int] = mapped_column(Integer, nullable=False)
    capacity_l: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)


class CompartmentGradeCompatibility(Base):
    __tablename__ = "compartment_grade_compatibility"
    __table_args__ = {"schema": SCHEMA}

    compartment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{SCHEMA}.fleet_compartments.id", ondelete="CASCADE"),
        primary_key=True,
    )
    fuel_grade_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.fuel_grades.id"), primary_key=True
    )


class DispatchRun(Base):
    __tablename__ = "dispatch_runs"
    __table_args__ = (
        Index("ix_dispatch_runs_date_status", "plan_date", "status"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    model_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.model_runs.id")
    )
    plan_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(25), nullable=False)
    solver_status: Mapped[str | None] = mapped_column(String(30))
    objective_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    runtime_ms: Mapped[int | None] = mapped_column(Integer)
    assumptions: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    unserved_orders: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DispatchRoute(Base):
    """AD-004: Multiple depot reload trips per vehicle per dispatch run."""

    __tablename__ = "dispatch_routes"
    __table_args__ = (
        UniqueConstraint("dispatch_run_id", "vehicle_id", "trip_number", name="uq_dispatch_vehicle_trip"),
        UniqueConstraint("dispatch_run_id", "route_sequence", name="uq_dispatch_route_sequence"),
        CheckConstraint("trip_number >= 1", name="ck_dispatch_trip_number_positive"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    dispatch_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{SCHEMA}.dispatch_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    vehicle_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.fleet_vehicles.id"), nullable=False
    )
    trip_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    route_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    total_distance_km: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    total_duration_minutes: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))


class DispatchStop(Base):
    __tablename__ = "dispatch_stops"
    __table_args__ = (
        UniqueConstraint("route_id", "sequence_number", name="uq_route_stop_sequence"),
        CheckConstraint("window_end >= window_start", name="ck_dispatch_stop_window"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    route_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{SCHEMA}.dispatch_routes.id", ondelete="CASCADE"),
        nullable=False,
    )
    station_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.stations.id"), nullable=False
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    arrival_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    service_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    departure_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    congestion_band: Mapped[str | None] = mapped_column(String(30))
    peak_penalty_incurred: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)


class DispatchDelivery(Base):
    __tablename__ = "dispatch_deliveries"
    __table_args__ = (
        UniqueConstraint("stop_id", "fuel_grade_id", name="uq_stop_delivery_grade"),
        CheckConstraint("liters > 0", name="ck_delivery_liters_positive"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    stop_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{SCHEMA}.dispatch_stops.id", ondelete="CASCADE"),
        nullable=False,
    )
    fuel_grade_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.fuel_grades.id"), nullable=False
    )
    liters: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)


class DispatchCompartmentLoad(Base):
    __tablename__ = "dispatch_compartment_loads"
    __table_args__ = (
        UniqueConstraint("route_id", "compartment_id", name="uq_route_compartment_load"),
        CheckConstraint("loaded_liters >= 0", name="ck_compartment_load_nonneg"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    route_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{SCHEMA}.dispatch_routes.id", ondelete="CASCADE"),
        nullable=False,
    )
    compartment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.fleet_compartments.id"), nullable=False
    )
    fuel_grade_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.fuel_grades.id"), nullable=False
    )
    loaded_liters: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)


class SimulationScenario(Base):
    __tablename__ = "simulation_scenarios"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    model_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.model_runs.id"), nullable=False
    )
    scenario_name: Mapped[str] = mapped_column(String(150), nullable=False)
    base_scenario_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    baseline_scenario_key: Mapped[str] = mapped_column(String(64), nullable=False, default="demo-42017")
    model_version: Mapped[str] = mapped_column(String(50), nullable=False, default="simulator-1.0.0")
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    assumptions: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    request_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    result_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SimulationDispatchComparison(Base):
    """Scenario-scoped exact OR-Tools comparison (never pollutes fnp.stations)."""

    __tablename__ = "simulation_dispatch_comparisons"
    __table_args__ = (
        Index("ix_sim_dispatch_scenario", "scenario_id", "created_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    scenario_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{SCHEMA}.simulation_scenarios.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(25), nullable=False, default="QUEUED")
    solver_status: Mapped[str | None] = mapped_column(String(30))
    runtime_ms: Mapped[int | None] = mapped_column(Integer)
    baseline_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    post_intervention_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    delta_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    post_intervention_routes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    unserved_orders: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    assumptions: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NewsSource(Base):
    __tablename__ = "news_sources"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_name: Mapped[str] = mapped_column(String(120), nullable=False)
    feed_url: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    terms_reference: Mapped[str | None] = mapped_column(Text)
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IngestedArticle(Base):
    """AD-008: Allowlist of canonical URLs fetched by the worker before LLM summarization."""

    __tablename__ = "ingested_articles"
    __table_args__ = (
        CheckConstraint("canonical_url ~ '^https?://'", name="ck_ingested_url_scheme"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    news_source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.news_sources.id")
    )
    canonical_url: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    raw_excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class LandSignal(Base):
    __tablename__ = "land_signals"
    __table_args__ = (
        UniqueConstraint("news_source_id", "source_url", name="uq_land_signal_source_url"),
        CheckConstraint("source_url ~ '^https?://'", name="ck_land_signals_url_scheme"),
        Index("ix_land_signals_geom", "geom", postgresql_using="gist"),
        Index("ix_land_signals_published_at", "published_at"),
        Index("ix_land_signals_type_published", "signal_type", "published_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    news_source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.news_sources.id")
    )
    ingested_article_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.ingested_articles.id"), nullable=False
    )
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    source_title: Mapped[str] = mapped_column(Text, nullable=False)
    headline: Mapped[str] = mapped_column(Text, nullable=False)
    area: Mapped[str | None] = mapped_column(String(150))
    signal_type: Mapped[str] = mapped_column(String(50), nullable=False)
    nearest_station_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.stations.id")
    )
    nearest_overloaded_station_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.stations.id")
    )
    distance_to_station_km: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    impact_horizon: Mapped[str | None] = mapped_column(String(60))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    evidence_excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    ai_summary: Mapped[str] = mapped_column(Text, nullable=False)
    summarizer_mode: Mapped[str] = mapped_column(String(30), nullable=False, default="DETERMINISTIC_EXTRACTIVE")
    validation_status: Mapped[str] = mapped_column(String(20), nullable=False, default="VALIDATED")
    geom: Mapped[Any] = mapped_column(Geometry("POINT", srid=SRID))


class ZoningReview(Base):
    __tablename__ = "zoning_reviews"
    __table_args__ = (
        CheckConstraint(
            "(signal_id IS NOT NULL AND scenario_id IS NULL) OR (signal_id IS NULL AND scenario_id IS NOT NULL)",
            name="ck_zoning_target_exclusive",
        ),
        CheckConstraint(
            "status IN ('Unverified', 'Zoning Compatible', 'Restricted', 'Shortlisted')",
            name="ck_zoning_status_enum",
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    signal_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.land_signals.id")
    )
    scenario_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.simulation_scenarios.id")
    )
    parcel_reference: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="Unverified")
    reviewer_reference: Mapped[str | None] = mapped_column(Text)
    official_reference_url: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Job(Base):
    """Lightweight PostgreSQL-backed job queue (SELECT ... FOR UPDATE SKIP LOCKED)."""

    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'FAILED')",
            name="ck_jobs_status",
        ),
        Index("ix_jobs_status_available", "status", "available_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_type: Mapped[str] = mapped_column(String(60), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="QUEUED")
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_message: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
