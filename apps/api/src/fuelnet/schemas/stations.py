"""Station detail, hourly profile, and inventory API schemas."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from fuelnet.schemas.common import ResponseMeta
from fuelnet.schemas.network import PoolLoadMetric


class StationAssetInfo(BaseModel):
    grade: str
    display_name: str
    pool_code: str
    pool_type: str
    pump_positions: int
    tank_capacity_l: float
    safe_fill_ratio: float
    safe_fill_capacity_l: float
    safety_stock_ratio: float
    safety_stock_l: float


class StationDetailData(BaseModel):
    station_id: str
    station_code: str
    name: str
    cluster: str
    governorate_code: str | None
    longitude: float
    latitude: float
    snapped_road_segment_id: int | None
    snapped_road_class: str | None
    snapped_road_name: str | None
    snap_offset_m: float | None
    snap_confidence: float | None
    opening_hours: dict[str, Any]
    is_synthetic: bool = True
    service_pools: list[dict[str, Any]]
    grade_assets: list[StationAssetInfo]


class StationDetailResponse(BaseModel):
    meta: ResponseMeta
    data: StationDetailData


class HourlyProfilePoint(BaseModel):
    hour_local: int
    label: str
    arrivals_by_grade: dict[str, float]
    liters_by_grade: dict[str, float]
    total_arrivals_vehicles_per_hour: float
    limiting_pool_code: str
    utilization: float | None
    utilization_pct: float | None
    status: str
    queue_state: str
    wait_time_minutes: float | None
    pools: list[PoolLoadMetric]


class StationProfileData(BaseModel):
    station_id: str
    station_code: str
    name: str
    cluster: str
    weekday: list[HourlyProfilePoint]
    weekend: list[HourlyProfilePoint]


class StationProfileResponse(BaseModel):
    meta: ResponseMeta
    data: StationProfileData


class GradeInventorySnapshot(BaseModel):
    grade: str
    hour_start: str
    stock_open_l: float
    delivery_liters: float
    liters_sold: float
    stock_close_l: float
    tank_capacity_l: float
    safe_fill_capacity_l: float
    safety_stock_l: float
    fill_pct: float
    safety_stock_p90_l: float | None = None
    time_to_safety_stock_hours: float | None = None
    alert_status: str | None = None
    recommended_delivery_l: float | None = None
    forecast_series: list[dict[str, Any]] = Field(default_factory=list)
    recent_series: list[dict[str, Any]] = Field(default_factory=list)


class StationInventoryData(BaseModel):
    station_id: str
    station_code: str
    name: str
    as_of: str | None
    grades: list[GradeInventorySnapshot]


class StationInventoryResponse(BaseModel):
    meta: ResponseMeta
    data: StationInventoryData
