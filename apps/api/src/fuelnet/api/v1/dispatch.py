"""Async multi-compartment CVRPTW dispatch endpoints (`/api/v1/dispatch/*`)."""
from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from fuelnet.api.v1.helpers import build_meta
from fuelnet.config.settings import get_settings
from fuelnet.repositories.db import get_db
from fuelnet.security.auth import AuthenticatedUser, require_roles
from fuelnet.schemas.phase2 import (
    DispatchRunDetailResponse,
    DispatchRunListResponse,
    DispatchRunQueuedResponse,
    DispatchRunRequest,
)
from fuelnet.services.routing import MODEL_VERSION as CVRPTW_MODEL_VERSION

router = APIRouter(prefix="/dispatch", tags=["dispatch"])


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED, response_model=DispatchRunQueuedResponse)
def submit_dispatch_run(
    payload: DispatchRunRequest,
    current_user: AuthenticatedUser = Depends(require_roles("planner", "admin")),
    db: Session = Depends(get_db),
) -> DispatchRunQueuedResponse:
    settings = get_settings()
    sid = payload.scenario_id or settings.default_scenario_id
    run_id = uuid.uuid4()
    job_id = uuid.uuid4()

    initial_assumptions = {
        "scenario_id": sid,
        "depot_code": payload.depot_code,
        "planning_horizon_hours": payload.planning_horizon_hours,
        "maximum_runtime_seconds": payload.solver.maximum_runtime_seconds,
        "peak_penalty_enabled": payload.solver.peak_penalty_enabled,
        "urban_congestion_multiplier": payload.solver.urban_congestion_multiplier,
        "allow_noncritical_dropped_deliveries": payload.allow_noncritical_dropped_deliveries,
        "requested_by": current_user.audit_label,
        "model_version": CVRPTW_MODEL_VERSION,
        "estimate": True,
        "baseline": "SYNTHETIC",
    }

    db.execute(
        text(
            """
            INSERT INTO fnp.dispatch_runs (id, plan_date, status, assumptions, unserved_orders)
            VALUES (:id, :plan_date, 'QUEUED', CAST(:assumptions AS jsonb), '[]'::jsonb)
            """
        ),
        {
            "id": run_id,
            "plan_date": payload.plan_date,
            "assumptions": json.dumps(initial_assumptions),
        },
    )
    job_payload = {
        "dispatch_run_id": str(run_id),
        "plan_date": payload.plan_date.isoformat(),
        "scenario_id": sid,
        "depot_code": payload.depot_code,
        "planning_horizon_hours": payload.planning_horizon_hours,
        "maximum_runtime_seconds": payload.solver.maximum_runtime_seconds,
        "peak_penalty_enabled": payload.solver.peak_penalty_enabled,
        "urban_congestion_multiplier": payload.solver.urban_congestion_multiplier,
        "allow_dropped_deliveries": payload.allow_noncritical_dropped_deliveries,
    }
    db.execute(
        text(
            """
            INSERT INTO fnp.jobs (id, job_type, status, payload, max_attempts)
            VALUES (:id, 'DISPATCH_OPTIMIZATION', 'QUEUED', CAST(:payload AS jsonb), :max_attempts)
            """
        ),
        {
            "id": job_id,
            "payload": json.dumps(job_payload),
            "max_attempts": settings.worker_max_attempts,
        },
    )
    db.commit()

    return DispatchRunQueuedResponse(
        run_id=str(run_id),
        job_id=str(job_id),
        status="QUEUED",
        estimate=True,
        baseline="SYNTHETIC",
        message="Dispatch optimization queued.",
    )


@router.get("/runs", response_model=DispatchRunListResponse)
def list_dispatch_runs(db: Session = Depends(get_db)) -> DispatchRunListResponse:
    rows = db.execute(
        text(
            """
            SELECT
                id::text AS run_id,
                plan_date,
                status,
                solver_status,
                objective_value,
                runtime_ms,
                summary,
                created_at
            FROM fnp.dispatch_runs
            ORDER BY created_at DESC
            LIMIT 30
            """
        )
    ).mappings().all()

    items = [
        {
            "run_id": r["run_id"],
            "plan_date": r["plan_date"].isoformat(),
            "status": r["status"],
            "solver_status": r["solver_status"],
            "objective_value": float(r["objective_value"]) if r["objective_value"] is not None else None,
            "runtime_ms": int(r["runtime_ms"]) if r["runtime_ms"] is not None else None,
            "summary": r["summary"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        }
        for r in rows
    ]
    return DispatchRunListResponse(
        meta=build_meta(db, model_version=CVRPTW_MODEL_VERSION),
        items=items,
    )


@router.get("/runs/{run_id}", response_model=DispatchRunDetailResponse)
def get_dispatch_run(run_id: str, db: Session = Depends(get_db)) -> DispatchRunDetailResponse:
    try:
        uuid.UUID(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid dispatch run UUID") from exc

    run = db.execute(
        text(
            """
            SELECT
                id::text AS id,
                plan_date,
                status,
                solver_status,
                objective_value,
                runtime_ms,
                summary,
                unserved_orders,
                assumptions,
                created_at
            FROM fnp.dispatch_runs
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": run_id},
    ).mappings().first()
    if run is None:
        raise HTTPException(status_code=404, detail=f"Dispatch run '{run_id}' not found")

    depot_code = (run["assumptions"] or {}).get("depot_code", "DEPOT-01")
    depot_row = db.execute(
        text(
            """
            SELECT
                depot_code, display_name, reload_duration_minutes,
                ST_X(ST_Transform(geom, 4326)) AS lon,
                ST_Y(ST_Transform(geom, 4326)) AS lat
            FROM fnp.depots
            WHERE depot_code = :code
            """
        ),
        {"code": depot_code},
    ).mappings().first()
    depot_info = (
        {
            "depot_code": depot_row["depot_code"],
            "display_name": depot_row["display_name"],
            "reload_duration_minutes": int(depot_row["reload_duration_minutes"]),
            "longitude": float(depot_row["lon"]),
            "latitude": float(depot_row["lat"]),
        }
        if depot_row
        else None
    )

    route_rows = db.execute(
        text(
            """
            SELECT
                dr.id::text AS route_id,
                dr.vehicle_id::text AS vehicle_id,
                fv.vehicle_code,
                fv.total_capacity_l,
                fv.shift_start,
                fv.shift_end,
                dr.trip_number,
                dr.route_sequence,
                dr.total_distance_km,
                dr.total_duration_minutes
            FROM fnp.dispatch_routes dr
            JOIN fnp.fleet_vehicles fv ON fv.id = dr.vehicle_id
            WHERE dr.dispatch_run_id = CAST(:rid AS uuid)
            ORDER BY dr.route_sequence ASC
            """
        ),
        {"rid": run_id},
    ).mappings().all()

    routes: list[dict[str, Any]] = []
    for rr in route_rows:
        stops_rows = db.execute(
            text(
                """
                SELECT
                    ds.id::text AS stop_id,
                    ds.station_id::text AS station_id,
                    s.station_code,
                    s.display_name AS station_name,
                    ST_X(ST_Transform(s.geom, 4326)) AS lon,
                    ST_Y(ST_Transform(s.geom, 4326)) AS lat,
                    ds.sequence_number,
                    ds.window_start,
                    ds.window_end,
                    ds.arrival_time,
                    ds.service_start,
                    ds.departure_time,
                    ds.congestion_band,
                    ds.peak_penalty_incurred
                FROM fnp.dispatch_stops ds
                JOIN fnp.stations s ON s.id = ds.station_id
                WHERE ds.route_id = CAST(:route_id AS uuid)
                ORDER BY ds.sequence_number ASC
                """
            ),
            {"route_id": rr["route_id"]},
        ).mappings().all()

        stops_out: list[dict[str, Any]] = []
        for sr in stops_rows:
            del_rows = db.execute(
                text(
                    """
                    SELECT fg.code AS grade, dd.liters
                    FROM fnp.dispatch_deliveries dd
                    JOIN fnp.fuel_grades fg ON fg.id = dd.fuel_grade_id
                    WHERE dd.stop_id = CAST(:sid AS uuid)
                    ORDER BY fg.code
                    """
                ),
                {"sid": sr["stop_id"]},
            ).mappings().all()
            stops_out.append(
                {
                    "station_id": sr["station_id"],
                    "station_code": sr["station_code"],
                    "station_name": sr["station_name"],
                    "longitude": float(sr["lon"]),
                    "latitude": float(sr["lat"]),
                    "sequence_number": int(sr["sequence_number"]),
                    "window_start": sr["window_start"].isoformat() if sr["window_start"] else None,
                    "window_end": sr["window_end"].isoformat() if sr["window_end"] else None,
                    "arrival_time": sr["arrival_time"].isoformat() if sr["arrival_time"] else None,
                    "service_start": sr["service_start"].isoformat() if sr["service_start"] else None,
                    "departure_time": sr["departure_time"].isoformat() if sr["departure_time"] else None,
                    "congestion_band": sr["congestion_band"],
                    "peak_penalty_incurred": float(sr["peak_penalty_incurred"] or 0.0),
                    "deliveries": {d["grade"]: float(d["liters"]) for d in del_rows},
                }
            )

        comp_rows = db.execute(
            text(
                """
                SELECT
                    fc.compartment_number,
                    fc.capacity_l,
                    fg.code AS fuel_grade,
                    dcl.loaded_liters
                FROM fnp.dispatch_compartment_loads dcl
                JOIN fnp.fleet_compartments fc ON fc.id = dcl.compartment_id
                JOIN fnp.fuel_grades fg ON fg.id = dcl.fuel_grade_id
                WHERE dcl.route_id = CAST(:route_id AS uuid)
                ORDER BY fc.compartment_number ASC
                """
            ),
            {"route_id": rr["route_id"]},
        ).mappings().all()

        routes.append(
            {
                "route_id": rr["route_id"],
                "vehicle_id": rr["vehicle_id"],
                "vehicle_code": rr["vehicle_code"],
                "total_capacity_l": float(rr["total_capacity_l"]),
                "shift_start": rr["shift_start"].isoformat()[:5],
                "shift_end": rr["shift_end"].isoformat()[:5],
                "trip_number": int(rr["trip_number"]),
                "route_sequence": int(rr["route_sequence"]),
                "total_distance_km": float(rr["total_distance_km"]) if rr["total_distance_km"] is not None else 0.0,
                "total_duration_minutes": float(rr["total_duration_minutes"]) if rr["total_duration_minutes"] is not None else 0.0,
                "stops": stops_out,
                "compartment_loads": [
                    {
                        "compartment_number": int(cr["compartment_number"]),
                        "capacity_l": float(cr["capacity_l"]),
                        "fuel_grade": cr["fuel_grade"],
                        "loaded_liters": float(cr["loaded_liters"]),
                        "utilization_pct": round(
                            (float(cr["loaded_liters"]) / float(cr["capacity_l"])) * 100.0, 1
                        )
                        if float(cr["capacity_l"]) > 0
                        else 0.0,
                    }
                    for cr in comp_rows
                ],
            }
        )

    return DispatchRunDetailResponse(
        meta=build_meta(db, model_version=CVRPTW_MODEL_VERSION),
        run_id=run["id"],
        plan_date=run["plan_date"].isoformat(),
        status=run["status"],
        solver_status=run["solver_status"],
        runtime_ms=int(run["runtime_ms"]) if run["runtime_ms"] is not None else None,
        objective_value=float(run["objective_value"]) if run["objective_value"] is not None else None,
        depot=depot_info,
        summary=run["summary"],
        routes=routes,
        unserved_orders=list(run["unserved_orders"] or []),
        assumptions=dict(run["assumptions"] or {}),
        created_at=run["created_at"].isoformat() if run["created_at"] else None,
    )
