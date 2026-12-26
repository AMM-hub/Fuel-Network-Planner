"""Deterministic grade-level inventory forecasting & P90 safety-stock alerts (Section 4.6)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

MODEL_VERSION = "forecast-1.0.0"
LOCAL_TZ = ZoneInfo("Asia/Bahrain")

CRITICAL_TTS_HOURS = 12.0
SCHEDULE_SOON_TTS_HOURS = 24.0


@dataclass(frozen=True)
class InventoryForecastResult:
    station_code: str
    grade: str
    current_stock_l: float
    tank_capacity_l: float
    safe_fill_capacity_l: float
    configured_safety_stock_l: float
    p90_lead_time_demand_l: float
    effective_safety_stock_l: float
    target_stock_l: float
    forecast_mean_hourly_burn_l: float
    time_to_safety_stock_hours: float | None
    alert_status: str  # CRITICAL | SCHEDULE_SOON | HEALTHY | NOT_APPLICABLE
    projected_stock_at_arrival_l: float
    projected_ullage_at_arrival_l: float
    recommended_delivery_l: float
    forecast_series: list[dict[str, Any]]


def classify_tts(
    current_stock_l: float,
    safety_stock_l: float,
    mean_hourly_burn_l: float,
) -> tuple[float | None, str]:
    """Compute Time To Safety Stock (hours) and alert status."""
    burn = float(mean_hourly_burn_l)
    if burn <= 0.0:
        return None, "NOT_APPLICABLE"
    if current_stock_l <= safety_stock_l:
        return 0.0, "CRITICAL"
    tts = (float(current_stock_l) - float(safety_stock_l)) / burn
    if tts < CRITICAL_TTS_HOURS:
        return round(tts, 2), "CRITICAL"
    if tts <= SCHEDULE_SOON_TTS_HOURS:
        return round(tts, 2), "SCHEDULE_SOON"
    return round(tts, 2), "HEALTHY"


def forecast_station_grade_inventory(
    station_code: str,
    grade: str,
    current_stock_l: float,
    as_of_dt: datetime,
    tank_capacity_l: float,
    safe_fill_ratio: float,
    safety_stock_ratio: float,
    hourly_cohort_burn: dict[tuple[bool, int], float],
    daily_burn_totals: list[float],
    horizon_hours: int = 36,
    arrival_lead_hours: int = 8,
    scheduled_deliveries_by_offset: dict[int, float] | None = None,
    target_fill_ratio: float = 0.85,
) -> InventoryForecastResult:
    """Project deterministic hourly inventory forward from `as_of_dt`."""
    safe_fill_cap = float(tank_capacity_l) * float(safe_fill_ratio)
    configured_ss = float(tank_capacity_l) * float(safety_stock_ratio)

    if daily_burn_totals:
        p90_24h = float(np.percentile(np.asarray(daily_burn_totals, dtype=np.float64), 90))
    else:
        p90_24h = 0.0
    # Bound effective safety stock cleanly below 75% of safe-fill so tanks retain operational buffer.
    effective_ss = min(safe_fill_cap * 0.75, max(configured_ss, p90_24h))
    target_stock = min(safe_fill_cap, float(tank_capacity_l) * float(target_fill_ratio))

    base_local = as_of_dt.astimezone(LOCAL_TZ) if as_of_dt.tzinfo else as_of_dt.replace(tzinfo=LOCAL_TZ)
    deliveries = scheduled_deliveries_by_offset or {}

    stock = max(0.0, min(safe_fill_cap, float(current_stock_l)))
    series: list[dict[str, Any]] = []
    projected_burns: list[float] = []
    projected_at_arrival = stock

    for step in range(1, horizon_hours + 1):
        ts = base_local + timedelta(hours=step)
        is_weekend = ts.weekday() in (4, 5)
        burn = max(0.0, float(hourly_cohort_burn.get((is_weekend, ts.hour), 0.0)))
        delivery = max(0.0, float(deliveries.get(step, 0.0)))
        next_stock = max(0.0, min(safe_fill_cap, stock - burn + delivery))
        projected_burns.append(burn)
        if step == min(arrival_lead_hours, horizon_hours):
            projected_at_arrival = next_stock
        series.append(
            {
                "hour_offset": step,
                "hour_start": ts.isoformat(),
                "forecast_burn_l": round(burn, 2),
                "scheduled_delivery_l": round(delivery, 2),
                "projected_stock_l": round(next_stock, 2),
                "safety_stock_l": round(effective_ss, 2),
            }
        )
        stock = next_stock

    mean_hr_burn = float(np.mean(projected_burns)) if projected_burns else 0.0
    tts, status = classify_tts(float(current_stock_l), effective_ss, mean_hr_burn)

    ullage_at_arrival = max(0.0, safe_fill_cap - projected_at_arrival)
    rec_delivery = min(ullage_at_arrival, max(0.0, target_stock - projected_at_arrival))

    return InventoryForecastResult(
        station_code=station_code,
        grade=grade,
        current_stock_l=round(float(current_stock_l), 2),
        tank_capacity_l=round(float(tank_capacity_l), 2),
        safe_fill_capacity_l=round(safe_fill_cap, 2),
        configured_safety_stock_l=round(configured_ss, 2),
        p90_lead_time_demand_l=round(p90_24h, 2),
        effective_safety_stock_l=round(effective_ss, 2),
        target_stock_l=round(target_stock, 2),
        forecast_mean_hourly_burn_l=round(mean_hr_burn, 2),
        time_to_safety_stock_hours=tts,
        alert_status=status,
        projected_stock_at_arrival_l=round(projected_at_arrival, 2),
        projected_ullage_at_arrival_l=round(ullage_at_arrival, 2),
        recommended_delivery_l=round(rec_delivery, 2),
        forecast_series=series,
    )
