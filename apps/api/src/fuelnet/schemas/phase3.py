"""Pydantic v2 contracts for Phase 3 (What-If Simulator & Land Watch)."""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from fuelnet.schemas.common import ResponseMeta

_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
ALLOWED_GRADES = {"91", "95", "DIESEL"}
ZONING_STATUS = Literal["Unverified", "Zoning Compatible", "Restricted", "Shortlisted"]


class WhatIfCandidateSite(BaseModel):
    longitude: float = Field(..., ge=50.2, le=50.9)
    latitude: float = Field(..., ge=25.7, le=26.4)
    snap_max_distance_m: float = Field(150.0, gt=10.0, le=1000.0)


class WhatIfOperatingHours(BaseModel):
    days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6], min_length=1)
    open: str = "05:00"
    close: str = "01:00"

    @field_validator("days")
    @classmethod
    def _validate_days(cls, v: list[int]) -> list[int]:
        if any(d < 0 or d > 6 for d in v):
            raise ValueError("days must contain ISO weekday numbers 0..6")
        return sorted(set(v))

    @field_validator("open", "close")
    @classmethod
    def _validate_hhmm(cls, v: str) -> str:
        if not _HHMM_RE.match(v):
            raise ValueError("open/close must be HH:MM (24-hour format)")
        return v


class WhatIfDesign(BaseModel):
    gasoline_servers: int = Field(6, ge=0, le=12)
    diesel_servers: int = Field(2, ge=0, le=6)
    fuel_grades: list[str] = Field(default_factory=lambda: ["91", "95", "DIESEL"], min_length=1)
    tank_capacity_l_by_grade: dict[str, float] = Field(
        default_factory=lambda: {"91": 60000.0, "95": 45000.0, "DIESEL": 40000.0}
    )
    operating_hours: WhatIfOperatingHours = Field(default_factory=WhatIfOperatingHours)

    @model_validator(mode="after")
    def _validate_bays_and_grades(self) -> WhatIfDesign:
        normalized = []
        for g in self.fuel_grades:
            gu = g.upper()
            if gu not in ALLOWED_GRADES:
                raise ValueError(f"Unknown fuel grade '{g}'; allowed: {sorted(ALLOWED_GRADES)}")
            if gu not in normalized:
                normalized.append(gu)
        self.fuel_grades = normalized

        has_gas = ("91" in normalized) or ("95" in normalized)
        has_diesel = "DIESEL" in normalized

        if has_gas and self.gasoline_servers < 1:
            raise ValueError("gasoline_servers must be >= 1 when fuel_grades includes '91' or '95'")
        if not has_gas and self.gasoline_servers != 0:
            raise ValueError("gasoline_servers must be 0 when neither '91' nor '95' is selected")
        if has_diesel and self.diesel_servers < 1:
            raise ValueError("diesel_servers must be >= 1 when fuel_grades includes 'DIESEL'")
        if not has_diesel and self.diesel_servers != 0:
            raise ValueError("diesel_servers must be 0 when 'DIESEL' is not selected")

        for g in normalized:
            cap = self.tank_capacity_l_by_grade.get(g)
            if cap is None or cap <= 0:
                raise ValueError(f"tank_capacity_l_by_grade['{g}'] must be > 0")
        return self


class WhatIfModelOptions(BaseModel):
    huff_alpha: float = Field(1.0, gt=0.0, le=3.0)
    travel_time_half_decay_minutes: float = Field(5.0, gt=0.5, le=30.0)
    urban_congestion_multiplier: float = Field(1.6, gt=0.5, le=4.0)
    outside_option_attractiveness: float = Field(0.65, ge=0.0, le=5.0)
    include_economics: bool = True
    save_scenario: bool = False
    scenario_name: str | None = Field(default=None, max_length=150)


class WhatIfRequest(BaseModel):
    scenario_id: str = "demo-42017"
    candidate_site: WhatIfCandidateSite
    design: WhatIfDesign = Field(default_factory=WhatIfDesign)
    model_options: WhatIfModelOptions = Field(default_factory=WhatIfModelOptions)


class WhatIfResponse(BaseModel):
    meta: ResponseMeta
    status: str
    input_hash: str
    saved_scenario_id: str | None = None
    candidate_site: dict[str, Any]
    demand_shift: dict[str, Any] | None = None
    queue_relief: dict[str, Any] | None = None
    tanker_impact: dict[str, Any] | None = None
    economics: dict[str, Any] | None = None
    zoning: dict[str, Any]


class SaveScenarioRequest(BaseModel):
    scenario_name: str = Field(..., min_length=2, max_length=150)
    request: WhatIfRequest


class ZoningReviewRequest(BaseModel):
    status: ZONING_STATUS
    parcel_reference: str | None = Field(default=None, max_length=120)
    reviewer_reference: str | None = Field(
        default=None,
        max_length=120,
        description="Ignored server-side; reviewer identity is derived strictly from the authenticated token.",
    )
    official_reference_url: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("official_reference_url")
    @classmethod
    def _validate_url(cls, v: str | None) -> str | None:
        if v and not (v.startswith("https://") or v.startswith("http://")):
            raise ValueError("official_reference_url must begin with http:// or https://")
        return v


class ZoningReviewItem(BaseModel):
    id: str
    status: str
    parcel_reference: str | None
    reviewer_reference: str | None
    reviewed_by_user_id: str | None = None
    official_reference_url: str | None
    reviewed_at: str | None
    notes: str | None
    created_at: str


class ExactDispatchQueuedResponse(BaseModel):
    comparison_id: str
    scenario_id: str
    job_id: str
    status: str = "QUEUED"
    estimate: bool = True
    message: str = "Scenario exact OR-Tools dispatch comparison queued."


class LandWatchIngestRequest(BaseModel):
    feed_url: str | None = None
    run_async: bool = False


class LandWatchIngestResponse(BaseModel):
    meta: ResponseMeta
    result: dict[str, Any]


class LandSignalsResponse(BaseModel):
    meta: ResponseMeta
    upda_portal_url: str
    items: list[dict[str, Any]] = Field(default_factory=list)


class ScenarioSavedResponse(BaseModel):
    meta: ResponseMeta
    id: str
    scenario_name: str
    current_zoning_status: str
    result_payload: dict[str, Any]


class ScenarioListResponse(BaseModel):
    meta: ResponseMeta
    items: list[dict[str, Any]] = Field(default_factory=list)


class ScenarioCompareResponse(BaseModel):
    meta: ResponseMeta
    scenarios: list[dict[str, Any]] = Field(default_factory=list)


class ScenarioDetailResponse(BaseModel):
    meta: ResponseMeta
    id: str
    scenario_name: str
    baseline_scenario_key: str
    model_version: str
    input_hash: str
    assumptions: dict[str, Any]
    request_payload: dict[str, Any]
    result_payload: dict[str, Any]
    current_zoning_status: str
    zoning_review_history: list[dict[str, Any]] = Field(default_factory=list)
    exact_dispatch_comparison: dict[str, Any] | None = None
    created_at: str | None = None


class ZoningReviewResponse(BaseModel):
    meta: ResponseMeta
    scenario_id: str | None = None
    signal_id: str | None = None
    current_zoning_status: str
    zoning_review_history: list[dict[str, Any]] = Field(default_factory=list)


class ExactDispatchDetailResponse(BaseModel):
    meta: ResponseMeta
    id: str
    scenario_id: str
    status: str
    solver_status: str | None = None
    runtime_ms: int | None = None
    baseline_summary: dict[str, Any] | None = None
    post_intervention_summary: dict[str, Any] | None = None
    delta_summary: dict[str, Any] | None = None
    post_intervention_routes: list[dict[str, Any]] | None = None
    unserved_orders: list[dict[str, Any]] | None = None
    assumptions: dict[str, Any] | None = None
    created_at: str | None = None
