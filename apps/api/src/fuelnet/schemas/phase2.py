"""Pydantic v2 contracts for Phase 2 endpoints (Coverage, Advisor, Inventory, Dispatch)."""
from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, Field

from fuelnet.schemas.common import ResponseMeta


class CoverageResponse(BaseModel):
    meta: ResponseMeta
    summary: dict[str, Any]
    type: str = "FeatureCollection"
    features: list[dict[str, Any]] = Field(default_factory=list)


class AdvisorAlternativesResponse(BaseModel):
    meta: ResponseMeta
    data: dict[str, Any]


class AdvisorCompareRequest(BaseModel):
    station_code: str = "SYN-001"
    service_time_reduction_pct: float = Field(15.0, ge=0.0, le=40.0)
    extra_gasoline_servers: int = Field(2, ge=0, le=8)
    extra_diesel_servers: int = Field(0, ge=0, le=4)
    extra_tank_capacity_l_by_grade: dict[str, float] = Field(
        default_factory=lambda: {"91": 20000.0, "95": 15000.0, "DIESEL": 10000.0}
    )
    candidate_cell_code: str | None = None
    candidate_longitude: float | None = None
    candidate_latitude: float | None = None
    candidate_gasoline_servers: int = Field(6, ge=2, le=12)
    candidate_diesel_servers: int = Field(2, ge=0, le=6)
    huff_alpha: float = Field(1.0, gt=0.0, le=3.0)
    travel_time_half_decay_minutes: float = Field(5.0, gt=0.5, le=30.0)
    urban_congestion_multiplier: float = Field(1.6, gt=0.5, le=4.0)
    outside_option_attractiveness: float = Field(0.65, ge=0.0, le=5.0)
    margin_bhd_per_l: float = Field(0.022, ge=0.0, le=0.5)
    discount_rate: float = Field(0.08, ge=0.0, lt=0.5)
    horizon_years: int = Field(10, ge=1, le=30)
    target_max_utilization: float = Field(0.85, gt=0.4, lt=1.0)
    target_max_wait_minutes: float = Field(10.0, gt=0.0, le=60.0)


class AdvisorCompareResponse(BaseModel):
    meta: ResponseMeta
    data: dict[str, Any]


class InventoryAlertsResponse(BaseModel):
    meta: ResponseMeta
    summary: dict[str, Any]
    items: list[dict[str, Any]] = Field(default_factory=list)


class DispatchSolverOptions(BaseModel):
    maximum_runtime_seconds: int = Field(3, ge=1, le=10)
    peak_penalty_enabled: bool = True
    urban_congestion_multiplier: float = Field(1.6, gt=0.5, le=4.0)


class DispatchRunRequest(BaseModel):
    scenario_id: str | None = None
    plan_date: date = date(2026, 4, 5)
    depot_code: str = "DEPOT-01"
    planning_horizon_hours: int = Field(36, ge=12, le=72)
    solver: DispatchSolverOptions = Field(default_factory=DispatchSolverOptions)
    allow_noncritical_dropped_deliveries: bool = True


class DispatchRunQueuedResponse(BaseModel):
    run_id: str
    job_id: str
    status: str = "QUEUED"
    estimate: bool = True
    baseline: str = "SYNTHETIC"
    message: str = "Dispatch optimization queued."


class DispatchRunListResponse(BaseModel):
    meta: ResponseMeta
    items: list[dict[str, Any]] = Field(default_factory=list)


class DispatchRunDetailResponse(BaseModel):
    meta: ResponseMeta
    run_id: str
    plan_date: str
    status: str
    solver_status: str | None
    runtime_ms: int | None
    objective_value: float | None
    depot: dict[str, Any] | None = None
    summary: dict[str, Any] | None = None
    routes: list[dict[str, Any]] = Field(default_factory=list)
    unserved_orders: list[dict[str, Any]] = Field(default_factory=list)
    assumptions: dict[str, Any] = Field(default_factory=dict)
    created_at: str | None = None
