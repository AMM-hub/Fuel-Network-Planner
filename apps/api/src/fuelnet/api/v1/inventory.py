"""Network-wide inventory forecasting & safety-stock alerts endpoint."""
from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from fuelnet.api.v1.data_loaders import compute_all_inventory_forecasts
from fuelnet.api.v1.helpers import build_meta
from fuelnet.repositories.db import get_db
from fuelnet.schemas.phase2 import InventoryAlertsResponse
from fuelnet.services.forecasting import MODEL_VERSION as FORECAST_MODEL_VERSION

router = APIRouter(prefix="/inventory", tags=["inventory"])


@router.get("/alerts", response_model=InventoryAlertsResponse)
def inventory_alerts(
    horizon_hours: int = Query(36, ge=12, le=72),
    arrival_lead_hours: int = Query(8, ge=1, le=24),
    db: Session = Depends(get_db),
) -> InventoryAlertsResponse:
    as_of_iso, forecasts = compute_all_inventory_forecasts(
        db, horizon_hours=horizon_hours, arrival_lead_hours=arrival_lead_hours
    )
    counts = Counter(f.alert_status for f in forecasts)
    rank_order = {"CRITICAL": 0, "SCHEDULE_SOON": 1, "HEALTHY": 2, "NOT_APPLICABLE": 3}
    sorted_fc = sorted(
        forecasts,
        key=lambda f: (
            rank_order.get(f.alert_status, 9),
            f.time_to_safety_stock_hours if f.time_to_safety_stock_hours is not None else 9999.0,
        ),
    )

    items = [
        {
            "station_code": f.station_code,
            "grade": f.grade,
            "current_stock_l": f.current_stock_l,
            "tank_capacity_l": f.tank_capacity_l,
            "safe_fill_capacity_l": f.safe_fill_capacity_l,
            "effective_safety_stock_l": f.effective_safety_stock_l,
            "p90_lead_time_demand_l": f.p90_lead_time_demand_l,
            "forecast_mean_hourly_burn_l": f.forecast_mean_hourly_burn_l,
            "time_to_safety_stock_hours": f.time_to_safety_stock_hours,
            "alert_status": f.alert_status,
            "projected_stock_at_arrival_l": f.projected_stock_at_arrival_l,
            "projected_ullage_at_arrival_l": f.projected_ullage_at_arrival_l,
            "recommended_delivery_l": f.recommended_delivery_l,
            "forecast_series": f.forecast_series,
        }
        for f in sorted_fc
    ]
    return InventoryAlertsResponse(
        meta=build_meta(
            db,
            model_version=FORECAST_MODEL_VERSION,
            extra_assumptions={
                "horizon_hours": horizon_hours,
                "arrival_lead_hours": arrival_lead_hours,
                "safety_stock_method": "max(configured tank_capacity * safety_stock_ratio, historical P90 24h burn), capped at 75% safe-fill",
                "tts_thresholds_hours": {"CRITICAL": "< 12", "SCHEDULE_SOON": "12 - 24", "HEALTHY": "> 24"},
            },
        ),
        summary={
            "as_of": as_of_iso,
            "total_tanks": len(items),
            "critical_count": counts.get("CRITICAL", 0),
            "schedule_soon_count": counts.get("SCHEDULE_SOON", 0),
            "healthy_count": counts.get("HEALTHY", 0),
            "not_applicable_count": counts.get("NOT_APPLICABLE", 0),
            "total_recommended_delivery_l": round(sum(i["recommended_delivery_l"] for i in items if i["alert_status"] in ("CRITICAL", "SCHEDULE_SOON")), 1),
        },
        items=items,
    )
