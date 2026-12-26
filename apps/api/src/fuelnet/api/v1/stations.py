"""Phase 1 station detail, 24-hour profile, and synthetic inventory endpoints."""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from fuelnet.api.v1.data_loaders import compute_all_inventory_forecasts
from fuelnet.api.v1.helpers import build_meta, load_station_pools, pool_result_to_schema
from fuelnet.repositories.db import get_db
from fuelnet.schemas.stations import (
    GradeInventorySnapshot,
    HourlyProfilePoint,
    StationAssetInfo,
    StationDetailData,
    StationDetailResponse,
    StationInventoryData,
    StationInventoryResponse,
    StationProfileData,
    StationProfileResponse,
)
from fuelnet.services.queueing import evaluate_station_pools

router = APIRouter(prefix="/stations", tags=["stations"])


def _resolve_station(db: Session, station_ref: str) -> dict[str, Any]:
    is_uuid = False
    try:
        uuid.UUID(station_ref)
        is_uuid = True
    except ValueError:
        pass

    where = "s.id = CAST(:ref AS uuid)" if is_uuid else "UPPER(s.station_code) = UPPER(:ref)"
    row = db.execute(
        text(
            f"""
            SELECT
                s.id::text AS id,
                s.station_code,
                s.display_name,
                s.cluster_code,
                s.governorate_code,
                s.scenario_id,
                s.snapped_road_segment_id,
                s.snap_offset_m,
                s.snap_confidence,
                s.opening_hours,
                s.is_synthetic,
                rs.road_class AS snapped_road_class,
                rs.road_name AS snapped_road_name,
                ST_X(ST_Transform(s.geom, 4326)) AS lon,
                ST_Y(ST_Transform(s.geom, 4326)) AS lat
            FROM fnp.stations s
            LEFT JOIN fnp.road_segments rs ON rs.id = s.snapped_road_segment_id
            WHERE {where}
            """
        ),
        {"ref": station_ref},
    ).mappings().first()

    if row is None:
        raise HTTPException(status_code=404, detail=f"Station '{station_ref}' not found")
    return dict(row)


@router.get("/{station_id}", response_model=StationDetailResponse)
def get_station_detail(station_id: str, db: Session = Depends(get_db)) -> StationDetailResponse:
    st = _resolve_station(db, station_id)
    pools = load_station_pools(db, [st["id"]]).get(st["id"], [])

    asset_rows = db.execute(
        text(
            """
            SELECT
                fg.code AS grade,
                fg.display_name,
                sp.pool_code,
                sp.pool_type,
                ga.pump_positions,
                ga.tank_capacity_l,
                ga.safe_fill_ratio,
                ga.safety_stock_ratio
            FROM fnp.station_grade_assets ga
            JOIN fnp.fuel_grades fg ON fg.id = ga.fuel_grade_id
            JOIN fnp.station_service_pools sp ON sp.id = ga.service_pool_id
            WHERE ga.station_id = CAST(:sid AS uuid)
            ORDER BY fg.code
            """
        ),
        {"sid": st["id"]},
    ).mappings().all()

    assets = [
        StationAssetInfo(
            grade=r["grade"],
            display_name=r["display_name"],
            pool_code=r["pool_code"],
            pool_type=r["pool_type"],
            pump_positions=int(r["pump_positions"]),
            tank_capacity_l=float(r["tank_capacity_l"]),
            safe_fill_ratio=float(r["safe_fill_ratio"]),
            safe_fill_capacity_l=round(float(r["tank_capacity_l"]) * float(r["safe_fill_ratio"]), 2),
            safety_stock_ratio=float(r["safety_stock_ratio"]),
            safety_stock_l=round(float(r["tank_capacity_l"]) * float(r["safety_stock_ratio"]), 2),
        )
        for r in asset_rows
    ]

    return StationDetailResponse(
        meta=build_meta(db, scenario_id=st.get("scenario_id")),
        data=StationDetailData(
            station_id=st["id"],
            station_code=st["station_code"],
            name=st["display_name"],
            cluster=st["cluster_code"],
            governorate_code=st["governorate_code"],
            longitude=float(st["lon"]),
            latitude=float(st["lat"]),
            snapped_road_segment_id=int(st["snapped_road_segment_id"]) if st["snapped_road_segment_id"] else None,
            snapped_road_class=st["snapped_road_class"],
            snapped_road_name=st["snapped_road_name"],
            snap_offset_m=float(st["snap_offset_m"]) if st["snap_offset_m"] is not None else None,
            snap_confidence=float(st["snap_confidence"]) if st["snap_confidence"] is not None else None,
            opening_hours=st["opening_hours"],
            is_synthetic=bool(st["is_synthetic"]),
            service_pools=[
                {
                    "pool_code": p.pool_code,
                    "pool_type": p.pool_type,
                    "fuel_grades": list(p.fuel_grades),
                    "effective_servers": p.effective_servers,
                    "mean_service_minutes": p.mean_service_minutes,
                    "service_discipline": p.service_discipline,
                    "allocation_assumption": p.allocation_assumption,
                }
                for p in pools
            ],
            grade_assets=assets,
        ),
    )


@router.get("/{station_id}/profile", response_model=StationProfileResponse)
def get_station_profile(
    station_id: str,
    fuel_grade: str = Query("ALL"),
    db: Session = Depends(get_db),
) -> StationProfileResponse:
    st = _resolve_station(db, station_id)
    pools = load_station_pools(db, [st["id"]]).get(st["id"], [])
    grade_filter = fuel_grade.upper()

    rows = db.execute(
        text(
            """
            SELECT
                CASE
                    WHEN EXTRACT(DOW FROM (sh.hour_start AT TIME ZONE 'Asia/Bahrain')) IN (5, 6) THEN 'weekend'
                    ELSE 'weekday'
                END AS day_type,
                EXTRACT(HOUR FROM (sh.hour_start AT TIME ZONE 'Asia/Bahrain'))::int AS hour_local,
                fg.code AS fuel_grade,
                AVG(sh.arrivals_vehicles) AS mean_arrivals,
                AVG(sh.liters_sold) AS mean_liters
            FROM fnp.station_hourly_grade sh
            JOIN fnp.fuel_grades fg ON fg.id = sh.fuel_grade_id
            WHERE sh.station_id = CAST(:sid AS uuid)
            GROUP BY 1, 2, 3
            ORDER BY 1, 2, 3
            """
        ),
        {"sid": st["id"]},
    ).mappings().all()

    buckets: dict[str, dict[int, tuple[dict[str, float], dict[str, float]]]] = {
        "weekday": {h: ({}, {}) for h in range(24)},
        "weekend": {h: ({}, {}) for h in range(24)},
    }
    for r in rows:
        arr_d, lit_d = buckets[r["day_type"]][int(r["hour_local"])]
        arr_d[r["fuel_grade"]] = float(r["mean_arrivals"])
        lit_d[r["fuel_grade"]] = float(r["mean_liters"])

    def _build_series(day_type: str) -> list[HourlyProfilePoint]:
        pts: list[HourlyProfilePoint] = []
        for h in range(24):
            arr_d, lit_d = buckets[day_type][h]
            summary = evaluate_station_pools(pools, arr_d, active_grade_filter=grade_filter)
            pts.append(
                HourlyProfilePoint(
                    hour_local=h,
                    label=f"{h:02d}:00",
                    arrivals_by_grade={k: round(v, 3) for k, v in sorted(arr_d.items())},
                    liters_by_grade={k: round(v, 2) for k, v in sorted(lit_d.items())},
                    total_arrivals_vehicles_per_hour=round(summary.total_arrival_rate_vehicles_per_hour, 3),
                    limiting_pool_code=summary.limiting_pool_code,
                    utilization=round(summary.utilization, 5) if summary.utilization is not None else None,
                    utilization_pct=round(summary.utilization * 100.0, 2) if summary.utilization is not None else None,
                    status=summary.status,
                    queue_state=summary.queue_state,
                    wait_time_minutes=round(summary.wait_time_minutes, 3) if summary.wait_time_minutes is not None else None,
                    pools=[pool_result_to_schema(p) for p in summary.pools],
                )
            )
        return pts

    return StationProfileResponse(
        meta=build_meta(db, scenario_id=st.get("scenario_id"), extra_assumptions={"fuel_grade_filter": grade_filter}),
        data=StationProfileData(
            station_id=st["id"],
            station_code=st["station_code"],
            name=st["display_name"],
            cluster=st["cluster_code"],
            weekday=_build_series("weekday"),
            weekend=_build_series("weekend"),
        ),
    )


@router.get("/{station_id}/inventory", response_model=StationInventoryResponse)
def get_station_inventory(
    station_id: str,
    hours: int = Query(72, ge=12, le=240),
    db: Session = Depends(get_db),
) -> StationInventoryResponse:
    st = _resolve_station(db, station_id)

    asset_rows = db.execute(
        text(
            """
            SELECT
                fg.id::text AS grade_id,
                fg.code AS grade,
                ga.tank_capacity_l,
                ga.safe_fill_ratio,
                ga.safety_stock_ratio
            FROM fnp.station_grade_assets ga
            JOIN fnp.fuel_grades fg ON fg.id = ga.fuel_grade_id
            WHERE ga.station_id = CAST(:sid AS uuid)
            ORDER BY fg.code
            """
        ),
        {"sid": st["id"]},
    ).mappings().all()

    _, fc_list = compute_all_inventory_forecasts(db, station_code=st["station_code"], horizon_hours=36)
    fc_by_grade = {f.grade: f for f in fc_list}

    snapshots: list[GradeInventorySnapshot] = []
    as_of: str | None = None

    for a in asset_rows:
        series_rows = db.execute(
            text(
                """
                SELECT hour_start, stock_open_l, delivery_liters, liters_sold, stock_close_l
                FROM fnp.station_hourly_grade
                WHERE station_id = CAST(:sid AS uuid)
                  AND fuel_grade_id = CAST(:gid AS uuid)
                ORDER BY hour_start DESC
                LIMIT :lim
                """
            ),
            {"sid": st["id"], "gid": a["grade_id"], "lim": hours},
        ).mappings().all()

        if not series_rows:
            continue
        series_rows = list(reversed(series_rows))
        latest = series_rows[-1]
        latest_iso = latest["hour_start"].isoformat()
        as_of = latest_iso

        cap = float(a["tank_capacity_l"])
        safe_fill = round(cap * float(a["safe_fill_ratio"]), 2)
        safety_stock = round(cap * float(a["safety_stock_ratio"]), 2)
        close_l = float(latest["stock_close_l"])
        fc = fc_by_grade.get(a["grade"])

        snapshots.append(
            GradeInventorySnapshot(
                grade=a["grade"],
                hour_start=latest_iso,
                stock_open_l=float(latest["stock_open_l"]),
                delivery_liters=float(latest["delivery_liters"]),
                liters_sold=float(latest["liters_sold"]),
                stock_close_l=close_l,
                tank_capacity_l=cap,
                safe_fill_capacity_l=safe_fill,
                safety_stock_l=safety_stock,
                fill_pct=round((close_l / cap) * 100.0, 2) if cap > 0 else 0.0,
                safety_stock_p90_l=fc.effective_safety_stock_l if fc else None,
                time_to_safety_stock_hours=fc.time_to_safety_stock_hours if fc else None,
                alert_status=fc.alert_status if fc else None,
                recommended_delivery_l=fc.recommended_delivery_l if fc else None,
                forecast_series=fc.forecast_series if fc else [],
                recent_series=[
                    {
                        "hour_start": r["hour_start"].isoformat(),
                        "stock_close_l": float(r["stock_close_l"]),
                        "delivery_liters": float(r["delivery_liters"]),
                        "liters_sold": float(r["liters_sold"]),
                    }
                    for r in series_rows
                ],
            )
        )

    return StationInventoryResponse(
        meta=build_meta(
            db,
            model_version="forecast-1.0.0",
            scenario_id=st.get("scenario_id"),
            extra_assumptions={"note": "Includes deterministic 36-hour burn-down forecast & P90 lead-time safety stock (Phase 2)."},
        ),
        data=StationInventoryData(
            station_id=st["id"],
            station_code=st["station_code"],
            name=st["display_name"],
            as_of=as_of,
            grades=snapshots,
        ),
    )
