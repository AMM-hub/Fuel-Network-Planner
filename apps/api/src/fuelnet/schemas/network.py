"""Network-level API schemas (load map, metadata, governorates, roads)."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from fuelnet.schemas.common import ResponseMeta


class PoolLoadMetric(BaseModel):
    pool_code: str
    pool_type: str
    fuel_grades: list[str]
    service_discipline: str
    allocation_assumption: str
    effective_servers: int
    mean_service_minutes: float
    service_rate_per_server_per_hour: float
    service_capacity_vehicles_per_hour: float
    arrival_rate_vehicles_per_hour: float
    utilization: float | None
    utilization_pct: float | None
    status: str
    queue_state: str
    wait_time_minutes: float | None
    system_time_minutes: float | None
    queue_length_vehicles: float | None
    probability_wait: float | None
    reason: str | None = None


class GradeLoadMetric(BaseModel):
    grade: str
    pool_code: str
    pool_type: str
    arrival_rate_vehicles_per_hour: float
    pool_arrival_rate_vehicles_per_hour: float
    pool_capacity_vehicles_per_hour: float
    effective_servers: int
    utilization: float | None
    utilization_pct: float | None
    status: str
    queue_state: str
    wait_time_minutes: float | None
    allocation_assumption: str


class StationLoadProperties(BaseModel):
    station_id: str
    station_code: str
    name: str
    cluster: str
    governorate_code: str | None
    snapped_road_class: str | None
    snapped_road_name: str | None
    snap_offset_m: float | None
    snap_confidence: float | None
    limiting_pool_code: str
    utilization: float | None
    utilization_pct: float | None
    status: str
    arrival_rate_vehicles_per_hour: float
    service_capacity_vehicles_per_hour: float
    queue_state: str
    wait_time_minutes: float | None
    pool_metrics: list[PoolLoadMetric]
    fuel_grade_metrics: list[GradeLoadMetric]
    estimate: bool = True
    baseline: str = "SYNTHETIC"


class GeoJSONPoint(BaseModel):
    type: str = "Point"
    coordinates: list[float]


class StationLoadFeature(BaseModel):
    type: str = "Feature"
    geometry: GeoJSONPoint
    properties: StationLoadProperties


class NetworkLoadSummary(BaseModel):
    station_count: int
    green_count: int
    amber_count: int
    red_count: int
    unstable_count: int
    unavailable_count: int
    hour_local: int
    day_type: str
    fuel_grade_filter: str


class NetworkLoadResponse(BaseModel):
    meta: ResponseMeta
    summary: NetworkLoadSummary
    type: str = "FeatureCollection"
    features: list[StationLoadFeature] = Field(default_factory=list)


class GeoJSONFeatureCollection(BaseModel):
    meta: ResponseMeta
    type: str = "FeatureCollection"
    features: list[dict[str, Any]] = Field(default_factory=list)


class NetworkMetadataResponse(BaseModel):
    meta: ResponseMeta
    data: dict[str, Any]


class HealthResponse(BaseModel):
    status: str
    service: str = "api"
    database_connected: bool
    postgis_version: str | None = None
    road_graph: dict[str, Any] = Field(default_factory=dict)
