"""Phase 3 Interactive What-If Simulator, Immutable Scenarios & Zoning Gate endpoints."""
from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from fuelnet.api.v1.helpers import build_meta
from fuelnet.config.settings import get_settings
from fuelnet.domain.geography.road_graph import DirectedRoadGraph
from fuelnet.repositories.db import get_db
from fuelnet.security.auth import AuthenticatedUser, get_optional_user, require_roles
from fuelnet.schemas.phase3 import (
    ExactDispatchDetailResponse,
    ExactDispatchQueuedResponse,
    SaveScenarioRequest,
    ScenarioCompareResponse,
    ScenarioDetailResponse,
    ScenarioListResponse,
    ScenarioSavedResponse,
    WhatIfRequest,
    WhatIfResponse,
    ZoningReviewRequest,
    ZoningReviewResponse,
)
from fuelnet.services.simulation import (
    MODEL_VERSION as SIM_MODEL_VERSION,
)
from fuelnet.services.simulation import (
    SimulationBaselineCache,
    build_simulation_baseline_cache,
    run_what_if_simulation,
)

router = APIRouter(prefix="/simulations", tags=["simulations"])


def _get_graph_and_cache(request: Request, db: Session, scenario_id: str) -> tuple[DirectedRoadGraph, SimulationBaselineCache]:
    graph: DirectedRoadGraph | None = getattr(request.app.state, "road_graph", None)
    if graph is None or not graph.is_loaded:
        raise HTTPException(status_code=503, detail="In-memory directed road graph is not loaded")
    cache: SimulationBaselineCache | None = getattr(request.app.state, "sim_cache", None)
    if cache is None or cache.scenario_id != scenario_id:
        cache = build_simulation_baseline_cache(db, graph, scenario_id=scenario_id)
        if cache is None:
            raise HTTPException(status_code=404, detail=f"Scenario '{scenario_id}' not found; run seed-demo.")
        request.app.state.sim_cache = cache
    return graph, cache


def _load_zoning_history(db: Session, *, scenario_id: str | None = None, signal_id: str | None = None) -> list[dict[str, Any]]:
    col = "scenario_id" if scenario_id else "signal_id"
    val = scenario_id or signal_id
    rows = db.execute(
        text(
            f"""
            SELECT
                id::text AS id,
                status,
                parcel_reference,
                reviewer_reference,
                reviewed_by_user_id::text AS reviewed_by_user_id,
                official_reference_url,
                reviewed_at,
                notes,
                created_at
            FROM fnp.zoning_reviews
            WHERE {col} = CAST(:val AS uuid)
            ORDER BY created_at DESC, id DESC
            """
        ),
        {"val": val},
    ).mappings().all()
    return [
        {
            "id": r["id"],
            "status": r["status"],
            "parcel_reference": r["parcel_reference"],
            "reviewer_reference": r["reviewer_reference"],
            "reviewed_by_user_id": r["reviewed_by_user_id"],
            "official_reference_url": r["official_reference_url"],
            "reviewed_at": r["reviewed_at"].isoformat() if r["reviewed_at"] else None,
            "notes": r["notes"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        }
        for r in rows
    ]


def _persist_scenario(
    db: Session,
    scenario_name: str,
    req_dict: dict[str, Any],
    sim_result: dict[str, Any],
) -> str:
    model_run_id = uuid.uuid4()
    scen_uuid = uuid.uuid4()
    db.execute(
        text(
            """
            INSERT INTO fnp.model_runs (
                id, model_type, model_version, input_hash,
                assumptions, provenance, synthetic_baseline, is_estimate
            )
            VALUES (
                :id, 'WHAT_IF_SIMULATION', :ver, :ihash,
                CAST(:assumptions AS jsonb), CAST(:prov AS jsonb), TRUE, TRUE
            )
            """
        ),
        {
            "id": model_run_id,
            "ver": SIM_MODEL_VERSION,
            "ihash": sim_result["input_hash"],
            "assumptions": json.dumps(sim_result["assumptions"]),
            "prov": json.dumps({"baseline_scenario": req_dict["scenario_id"], "immutable_snapshot": True}),
        },
    )
    db.execute(
        text(
            """
            INSERT INTO fnp.simulation_scenarios (
                id, model_run_id, scenario_name, baseline_scenario_key,
                model_version, input_hash, assumptions, request_payload, result_payload
            )
            VALUES (
                :id, :mrid, :name, :bkey, :ver, :ihash,
                CAST(:assumptions AS jsonb), CAST(:req AS jsonb), CAST(:res AS jsonb)
            )
            """
        ),
        {
            "id": scen_uuid,
            "mrid": model_run_id,
            "name": scenario_name,
            "bkey": req_dict["scenario_id"],
            "ver": SIM_MODEL_VERSION,
            "ihash": sim_result["input_hash"],
            "assumptions": json.dumps(sim_result["assumptions"]),
            "req": json.dumps(req_dict),
            "res": json.dumps(sim_result),
        },
    )
    # Append initial Unverified zoning audit entry (Adjustment #4).
    db.execute(
        text(
            """
            INSERT INTO fnp.zoning_reviews (id, scenario_id, status, reviewer_reference, notes)
            VALUES (:id, :sid, 'Unverified', 'System Initial State', 'New saved scenario defaults to Unverified pending human UPDA check.')
            """
        ),
        {"id": uuid.uuid4(), "sid": scen_uuid},
    )
    db.commit()
    return str(scen_uuid)


@router.post("/what-if", response_model=WhatIfResponse)
def simulate_what_if(
    payload: WhatIfRequest,
    request: Request,
    current_user: AuthenticatedUser | None = Depends(get_optional_user),
    db: Session = Depends(get_db),
) -> WhatIfResponse:
    settings = get_settings()
    if payload.model_options.save_scenario:
        if current_user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required to save a scenario.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if current_user.role not in ("planner", "admin"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{current_user.role}' cannot save scenarios; requires 'planner' or 'admin'.",
            )
    graph, cache = _get_graph_and_cache(request, db, payload.scenario_id)
    req_dict = payload.model_dump()
    sim = run_what_if_simulation(db, graph, cache, req_dict, upda_portal_url=settings.upda_portal_url)

    saved_id: str | None = None
    if payload.model_options.save_scenario and sim["status"] == "COMPLETED":
        name = payload.model_options.scenario_name or f"Candidate @ {sim['candidate_site']['road_class']}"
        saved_id = _persist_scenario(db, name, req_dict, sim)

    return WhatIfResponse(
        meta=build_meta(
            db,
            model_version=SIM_MODEL_VERSION,
            scenario_id=payload.scenario_id,
            extra_assumptions=sim["assumptions"],
        ),
        status=sim["status"],
        input_hash=sim["input_hash"],
        saved_scenario_id=saved_id,
        candidate_site=sim["candidate_site"],
        demand_shift=sim["demand_shift"],
        queue_relief=sim["queue_relief"],
        tanker_impact=sim["tanker_impact"],
        economics=sim["economics"],
        zoning=sim["zoning"],
    )


@router.post("/scenarios", status_code=status.HTTP_201_CREATED, response_model=ScenarioSavedResponse)
def save_scenario(
    payload: SaveScenarioRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(require_roles("planner", "admin")),
    db: Session = Depends(get_db),
) -> ScenarioSavedResponse:
    settings = get_settings()
    graph, cache = _get_graph_and_cache(request, db, payload.request.scenario_id)
    req_dict = payload.request.model_dump()
    sim = run_what_if_simulation(db, graph, cache, req_dict, upda_portal_url=settings.upda_portal_url)
    if sim["status"] != "COMPLETED":
        raise HTTPException(
            status_code=422,
            detail=f"Cannot save rejected candidate site: {sim['candidate_site'].get('rejection_reason')}",
        )
    scen_id = _persist_scenario(db, payload.scenario_name, req_dict, sim)
    return ScenarioSavedResponse(
        meta=build_meta(db, model_version=SIM_MODEL_VERSION, scenario_id=payload.request.scenario_id),
        id=scen_id,
        scenario_name=payload.scenario_name,
        current_zoning_status="Unverified",
        result_payload=sim,
    )


@router.get("/scenarios", response_model=ScenarioListResponse)
def list_scenarios(db: Session = Depends(get_db)) -> ScenarioListResponse:
    rows = db.execute(
        text(
            """
            SELECT
                ss.id::text AS id,
                ss.scenario_name,
                ss.baseline_scenario_key,
                ss.model_version,
                ss.input_hash,
                ss.result_payload,
                ss.created_at,
                COALESCE(
                    (SELECT zr.status FROM fnp.zoning_reviews zr
                     WHERE zr.scenario_id = ss.id
                     ORDER BY zr.created_at DESC, zr.id DESC LIMIT 1),
                    'Unverified'
                ) AS current_zoning_status
            FROM fnp.simulation_scenarios ss
            ORDER BY ss.created_at DESC
            LIMIT 50
            """
        )
    ).mappings().all()

    items = []
    for r in rows:
        rp = r["result_payload"] or {}
        ds = rp.get("demand_shift") or {}
        econ = rp.get("economics") or {}
        ti = rp.get("tanker_impact") or {}
        cs = rp.get("candidate_site") or {}
        items.append(
            {
                "id": r["id"],
                "scenario_name": r["scenario_name"],
                "baseline_scenario_key": r["baseline_scenario_key"],
                "model_version": r["model_version"],
                "input_hash": r["input_hash"],
                "current_zoning_status": r["current_zoning_status"],
                "road_class": cs.get("road_class"),
                "weekly_candidate_volume_l": ds.get("weekly_candidate_volume_l"),
                "cannibalized_weekly_volume_l": ds.get("cannibalized_weekly_volume_l"),
                "net_new_weekly_volume_l": ds.get("net_new_weekly_volume_l"),
                "extra_weekly_trips_estimate": ti.get("extra_weekly_trips_estimate"),
                "npv_bhd": econ.get("npv_bhd"),
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
        )
    return ScenarioListResponse(
        meta=build_meta(db, model_version=SIM_MODEL_VERSION),
        items=items,
    )


@router.get("/compare", response_model=ScenarioCompareResponse)
def compare_scenarios(
    ids: str = Query(..., description="Comma-separated scenario UUIDs (2 to 4)"),
    db: Session = Depends(get_db),
) -> ScenarioCompareResponse:
    id_list = [x.strip() for x in ids.split(",") if x.strip()]
    if len(id_list) < 2 or len(id_list) > 4:
        raise HTTPException(status_code=400, detail="Provide between 2 and 4 scenario UUIDs")
    for s_id in id_list:
        try:
            uuid.UUID(s_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid UUID '{s_id}'") from exc

    rows = db.execute(
        text(
            """
            SELECT
                ss.id::text AS id, ss.scenario_name, ss.model_version, ss.input_hash,
                ss.request_payload, ss.result_payload, ss.created_at,
                COALESCE(
                    (SELECT zr.status FROM fnp.zoning_reviews zr
                     WHERE zr.scenario_id = ss.id
                     ORDER BY zr.created_at DESC, zr.id DESC LIMIT 1),
                    'Unverified'
                ) AS current_zoning_status
            FROM fnp.simulation_scenarios ss
            WHERE ss.id = ANY(CAST(:ids AS uuid[]))
            """
        ),
        {"ids": id_list},
    ).mappings().all()
    if len(rows) < 2:
        raise HTTPException(status_code=404, detail="Could not find at least 2 matching saved scenarios")

    by_id = {r["id"]: r for r in rows}
    ordered = [by_id[i] for i in id_list if i in by_id]
    comparison = []
    for r in ordered:
        rp = r["result_payload"] or {}
        ds = rp.get("demand_shift") or {}
        qr = rp.get("queue_relief") or {}
        ti = rp.get("tanker_impact") or {}
        econ = rp.get("economics") or {}
        design = (r["request_payload"] or {}).get("design") or {}
        comparison.append(
            {
                "id": r["id"],
                "scenario_name": r["scenario_name"],
                "model_version": r["model_version"],
                "input_hash": r["input_hash"],
                "current_zoning_status": r["current_zoning_status"],
                "gasoline_servers": design.get("gasoline_servers"),
                "diesel_servers": design.get("diesel_servers"),
                "open_hours_per_day": ds.get("open_hours_per_day"),
                "weekly_candidate_volume_l": ds.get("weekly_candidate_volume_l"),
                "cannibalized_weekly_volume_l": ds.get("cannibalized_weekly_volume_l"),
                "net_new_weekly_volume_l": ds.get("net_new_weekly_volume_l"),
                "conservation_check": ds.get("conservation_check"),
                "new_station_peak_util_pct": (qr.get("new_station") or {}).get("peak_utilization_pct"),
                "extra_weekly_trips_estimate": ti.get("extra_weekly_trips_estimate"),
                "net_depot_throughput_delta_l": ti.get("net_depot_throughput_delta_l"),
                "npv_bhd": econ.get("npv_bhd"),
                "payback_years": econ.get("payback_years"),
            }
        )
    return ScenarioCompareResponse(
        meta=build_meta(db, model_version=SIM_MODEL_VERSION),
        scenarios=comparison,
    )


@router.get("/scenarios/{scenario_id}", response_model=ScenarioDetailResponse)
def get_scenario_detail(scenario_id: str, db: Session = Depends(get_db)) -> ScenarioDetailResponse:
    try:
        uuid.UUID(scenario_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid scenario UUID") from exc

    row = db.execute(
        text(
            """
            SELECT id::text AS id, scenario_name, baseline_scenario_key, model_version,
                   input_hash, assumptions, request_payload, result_payload, created_at
            FROM fnp.simulation_scenarios
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": scenario_id},
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Scenario '{scenario_id}' not found")

    history = _load_zoning_history(db, scenario_id=scenario_id)
    comp = db.execute(
        text(
            """
            SELECT id::text AS id, status, solver_status, runtime_ms,
                   baseline_summary, post_intervention_summary, delta_summary,
                   post_intervention_routes, unserved_orders, assumptions, created_at
            FROM fnp.simulation_dispatch_comparisons
            WHERE scenario_id = CAST(:sid AS uuid)
            ORDER BY created_at DESC LIMIT 1
            """
        ),
        {"sid": scenario_id},
    ).mappings().first()

    return ScenarioDetailResponse(
        meta=build_meta(db, model_version=row["model_version"], scenario_id=row["baseline_scenario_key"]),
        id=row["id"],
        scenario_name=row["scenario_name"],
        baseline_scenario_key=row["baseline_scenario_key"],
        model_version=row["model_version"],
        input_hash=row["input_hash"],
        assumptions=row["assumptions"],
        request_payload=row["request_payload"],
        result_payload=row["result_payload"],
        current_zoning_status=history[0]["status"] if history else "Unverified",
        zoning_review_history=history,
        exact_dispatch_comparison=(
            {
                **dict(comp),
                "created_at": comp["created_at"].isoformat() if comp["created_at"] else None,
            }
            if comp
            else None
        ),
        created_at=row["created_at"].isoformat() if row["created_at"] else None,
    )


@router.patch("/scenarios/{scenario_id}/zoning", response_model=ZoningReviewResponse)
def review_scenario_zoning(
    scenario_id: str,
    payload: ZoningReviewRequest,
    current_user: AuthenticatedUser = Depends(require_roles("zoning_reviewer", "admin")),
    db: Session = Depends(get_db),
) -> ZoningReviewResponse:
    """Append-only human zoning review entry for a saved scenario (identity strictly server-derived)."""
    try:
        uuid.UUID(scenario_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid scenario UUID") from exc

    exists = db.execute(
        text("SELECT 1 FROM fnp.simulation_scenarios WHERE id = CAST(:id AS uuid)"),
        {"id": scenario_id},
    ).scalar()
    if not exists:
        raise HTTPException(status_code=404, detail=f"Scenario '{scenario_id}' not found")

    # Anti-spoofing: ignore client-supplied reviewer_reference; bind verified user identity.
    review_id = uuid.uuid4()
    db.execute(
        text(
            """
            INSERT INTO fnp.zoning_reviews (
                id, scenario_id, parcel_reference, status,
                reviewer_reference, reviewed_by_user_id, official_reference_url, reviewed_at, notes
            )
            VALUES (
                :id, CAST(:sid AS uuid), :parcel, :status,
                :reviewer, CAST(:uid AS uuid), :url, NOW(), :notes
            )
            """
        ),
        {
            "id": review_id,
            "sid": scenario_id,
            "parcel": payload.parcel_reference,
            "status": payload.status,
            "reviewer": current_user.audit_label,
            "uid": current_user.id,
            "url": payload.official_reference_url,
            "notes": payload.notes,
        },
    )
    db.commit()
    history = _load_zoning_history(db, scenario_id=scenario_id)
    return ZoningReviewResponse(
        meta=build_meta(db, model_version=SIM_MODEL_VERSION),
        scenario_id=scenario_id,
        current_zoning_status=history[0]["status"],
        zoning_review_history=history,
    )


@router.post("/scenarios/{scenario_id}/exact-dispatch", status_code=status.HTTP_202_ACCEPTED, response_model=ExactDispatchQueuedResponse)
def queue_scenario_exact_dispatch(
    scenario_id: str,
    current_user: AuthenticatedUser = Depends(require_roles("planner", "admin")),
    db: Session = Depends(get_db),
) -> ExactDispatchQueuedResponse:
    """Enqueue scenario-scoped OR-Tools comparison (ZERO writes to fnp.stations per Adjustment #1)."""
    settings = get_settings()
    try:
        uuid.UUID(scenario_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid scenario UUID") from exc

    exists = db.execute(
        text("SELECT 1 FROM fnp.simulation_scenarios WHERE id = CAST(:id AS uuid)"),
        {"id": scenario_id},
    ).scalar()
    if not exists:
        raise HTTPException(status_code=404, detail=f"Scenario '{scenario_id}' not found")

    comp_id = uuid.uuid4()
    job_id = uuid.uuid4()
    db.execute(
        text(
            """
            INSERT INTO fnp.simulation_dispatch_comparisons (id, scenario_id, status)
            VALUES (:id, CAST(:sid AS uuid), 'QUEUED')
            """
        ),
        {"id": comp_id, "sid": scenario_id},
    )
    db.execute(
        text(
            """
            INSERT INTO fnp.jobs (id, job_type, status, payload, max_attempts)
            VALUES (:id, 'SCENARIO_EXACT_DISPATCH', 'QUEUED', CAST(:payload AS jsonb), :max_attempts)
            """
        ),
        {
            "id": job_id,
            "payload": json.dumps({"comparison_id": str(comp_id), "scenario_id": scenario_id}),
            "max_attempts": settings.worker_max_attempts,
        },
    )
    db.commit()
    return ExactDispatchQueuedResponse(
        comparison_id=str(comp_id),
        scenario_id=scenario_id,
        job_id=str(job_id),
    )


@router.get("/scenarios/{scenario_id}/exact-dispatch", response_model=ExactDispatchDetailResponse)
def get_scenario_exact_dispatch(scenario_id: str, db: Session = Depends(get_db)) -> ExactDispatchDetailResponse:
    try:
        uuid.UUID(scenario_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid scenario UUID") from exc

    comp = db.execute(
        text(
            """
            SELECT id::text AS id, scenario_id::text AS scenario_id, status, solver_status,
                   runtime_ms, baseline_summary, post_intervention_summary, delta_summary,
                   post_intervention_routes, unserved_orders, assumptions, created_at
            FROM fnp.simulation_dispatch_comparisons
            WHERE scenario_id = CAST(:sid AS uuid)
            ORDER BY created_at DESC LIMIT 1
            """
        ),
        {"sid": scenario_id},
    ).mappings().first()
    if comp is None:
        raise HTTPException(status_code=404, detail="No exact dispatch comparison run for this scenario yet")
    return ExactDispatchDetailResponse(
        meta=build_meta(db, model_version=SIM_MODEL_VERSION),
        id=comp["id"],
        scenario_id=comp["scenario_id"],
        status=comp["status"],
        solver_status=comp["solver_status"],
        runtime_ms=comp["runtime_ms"],
        baseline_summary=comp["baseline_summary"],
        post_intervention_summary=comp["post_intervention_summary"],
        delta_summary=comp["delta_summary"],
        post_intervention_routes=comp["post_intervention_routes"],
        unserved_orders=comp["unserved_orders"],
        assumptions=comp["assumptions"],
        created_at=comp["created_at"].isoformat() if comp["created_at"] else None,
    )
