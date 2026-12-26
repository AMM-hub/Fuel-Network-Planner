"""PostgreSQL-backed background worker executing DISPATCH_OPTIMIZATION jobs (AD-004/007)."""
from __future__ import annotations

import hashlib
import json
import logging
import signal
import time
import uuid
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from fuelnet.api.v1.data_loaders import (
    build_dispatch_orders_from_forecasts,
    compute_all_inventory_forecasts,
    load_fleet_and_depot,
)
from fuelnet.config.logging import configure_logging
from fuelnet.config.settings import get_settings
from fuelnet.domain.geography.road_graph import (
    DEFAULT_LOCAL_ACCESS_SPEED_KPH,
    DEFAULT_URBAN_CONGESTION_MULTIPLIER,
    DirectedRoadGraph,
)
from fuelnet.repositories.db import get_session_factory
from fuelnet.services.land_watch.pipeline import run_land_watch_ingestion
from fuelnet.services.routing import (
    MODEL_VERSION as CVRPTW_MODEL_VERSION,
)
from fuelnet.services.routing import DeliveryOrderSpec, solve_multi_compartment_cvrptw

logger = logging.getLogger("fuelnet.worker")
_running = True
_road_graph: DirectedRoadGraph | None = None


def _handle_stop(signum: int, _frame: Any) -> None:
    global _running
    logger.info("Worker received signal %s; shutting down gracefully.", signum)
    _running = False


def get_or_load_road_graph(session: Session) -> DirectedRoadGraph:
    global _road_graph
    if _road_graph is None or not _road_graph.is_loaded:
        _road_graph = DirectedRoadGraph.from_db(session)
        meta = _road_graph.metadata()
        logger.info(
            "Worker road graph loaded: nodes=%d scc=%d edges=%d load_ms=%.1f",
            meta.node_count,
            meta.scc_node_count,
            meta.directed_edge_count,
            meta.load_time_ms,
        )
    return _road_graph


def touch_job_heartbeat(session: Session, job_id: str) -> None:
    """Refresh heartbeat_at so active long-running jobs are never falsely reclaimed."""
    session.execute(
        text(
            """
            UPDATE fnp.jobs
            SET heartbeat_at = NOW()
            WHERE id = CAST(:id AS uuid)
              AND status = 'RUNNING'
            """
        ),
        {"id": job_id},
    )
    session.commit()


def _sync_failed_linked_records(
    session: Session,
    job_type: str,
    payload: dict[str, Any],
    error_detail: dict[str, Any],
) -> None:
    if job_type == "DISPATCH_OPTIMIZATION" and payload.get("dispatch_run_id"):
        session.execute(
            text(
                """
                UPDATE fnp.dispatch_runs
                SET status = 'FAILED', solver_status = 'ERROR',
                    summary = CAST(:summary AS jsonb)
                WHERE id = CAST(:id AS uuid)
                """
            ),
            {
                "id": payload["dispatch_run_id"],
                "summary": json.dumps({"error": error_detail.get("message", "Job failed"), "error_detail": error_detail}),
            },
        )
    if job_type == "SCENARIO_EXACT_DISPATCH" and payload.get("comparison_id"):
        session.execute(
            text(
                """
                UPDATE fnp.simulation_dispatch_comparisons
                SET status = 'FAILED', solver_status = 'ERROR',
                    assumptions = COALESCE(assumptions, CAST('{}' AS jsonb)) || CAST(:err AS jsonb)
                WHERE id = CAST(:id AS uuid)
                """
            ),
            {
                "id": payload["comparison_id"],
                "err": json.dumps({"error_detail": error_detail}),
            },
        )


def reclaim_stale_running_jobs(
    session: Session,
    lock_timeout_seconds: int | None = None,
    backoff_base_seconds: float | None = None,
) -> dict[str, int]:
    """Reclaim jobs stranded in RUNNING past lock timeout (Guard #1 dead-letter check)."""
    settings = get_settings()
    timeout_s = int(lock_timeout_seconds if lock_timeout_seconds is not None else settings.worker_lock_timeout_seconds)
    base_s = float(backoff_base_seconds if backoff_base_seconds is not None else settings.worker_backoff_base_seconds)

    stale_rows = session.execute(
        text(
            """
            SELECT id::text AS id, job_type, payload, attempts, max_attempts
            FROM fnp.jobs
            WHERE status = 'RUNNING'
              AND COALESCE(heartbeat_at, locked_at) < NOW() - make_interval(secs => :timeout_s)
            FOR UPDATE SKIP LOCKED
            """
        ),
        {"timeout_s": timeout_s},
    ).mappings().all()

    requeued = 0
    dead_lettered = 0
    now_iso = datetime.now(timezone.utc).isoformat()

    for row in stale_rows:
        attempts = int(row["attempts"])
        max_attempts = int(row["max_attempts"])
        jid = row["id"]
        jtype = row["job_type"]
        payload = row["payload"] or {}
        if attempts >= max_attempts:
            msg = f"Job exceeded lock timeout ({timeout_s}s) at max attempts ({attempts}/{max_attempts})."
            err_detail = {
                "error_type": "StaleLockTimeout",
                "message": msg,
                "attempt": attempts,
                "max_attempts": max_attempts,
                "dead_letter": True,
                "failed_at": now_iso,
            }
            session.execute(
                text(
                    """
                    UPDATE fnp.jobs
                    SET status = 'FAILED',
                        error_message = :msg,
                        error_detail = CAST(:detail AS jsonb),
                        locked_at = NULL,
                        heartbeat_at = NULL
                    WHERE id = CAST(:id AS uuid)
                    """
                ),
                {"id": jid, "msg": msg, "detail": json.dumps(err_detail)},
            )
            _sync_failed_linked_records(session, jtype, payload, err_detail)
            dead_lettered += 1
            logger.error(
                "Dead-lettered stale RUNNING job",
                extra={
                    "job_id": jid,
                    "job_type": jtype,
                    "attempt": attempts,
                    "max_attempts": max_attempts,
                    "dead_letter": True,
                    "error_type": "StaleLockTimeout",
                },
            )
        else:
            delay_s = base_s * (2 ** max(0, attempts - 1))
            msg = f"Reclaimed stale RUNNING job after {timeout_s}s lock timeout; retry in {delay_s:.1f}s."
            err_detail = {
                "error_type": "StaleLockReclaimed",
                "message": msg,
                "attempt": attempts,
                "max_attempts": max_attempts,
                "dead_letter": False,
                "retry_in_seconds": delay_s,
                "reclaimed_at": now_iso,
            }
            session.execute(
                text(
                    """
                    UPDATE fnp.jobs
                    SET status = 'QUEUED',
                        available_at = NOW() + make_interval(secs => :delay_s),
                        error_message = :msg,
                        error_detail = CAST(:detail AS jsonb),
                        locked_at = NULL,
                        heartbeat_at = NULL
                    WHERE id = CAST(:id AS uuid)
                    """
                ),
                {"id": jid, "delay_s": delay_s, "msg": msg, "detail": json.dumps(err_detail)},
            )
            requeued += 1
            logger.warning(
                "Requeued stale RUNNING job",
                extra={
                    "job_id": jid,
                    "job_type": jtype,
                    "attempt": attempts,
                    "max_attempts": max_attempts,
                    "dead_letter": False,
                    "error_type": "StaleLockReclaimed",
                },
            )

    session.commit()
    return {"requeued": requeued, "dead_lettered": dead_lettered}


def claim_next_job(session: Session) -> dict[str, Any] | None:
    row = session.execute(
        text(
            """
            WITH candidate AS (
                SELECT id
                FROM fnp.jobs
                WHERE status = 'QUEUED'
                  AND available_at <= NOW()
                  AND attempts < max_attempts
                ORDER BY available_at ASC, created_at ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE fnp.jobs j
            SET status = 'RUNNING',
                attempts = j.attempts + 1,
                locked_at = NOW(),
                heartbeat_at = NOW()
            FROM candidate
            WHERE j.id = candidate.id
            RETURNING j.id::text AS id, j.job_type, j.payload, j.attempts, j.max_attempts
            """
        )
    ).mappings().first()
    session.commit()
    return dict(row) if row else None


def execute_dispatch_job(
    session: Session,
    payload: dict[str, Any],
    graph: DirectedRoadGraph | None = None,
) -> dict[str, Any]:
    """Run OR-Tools CVRPTW and persist routes, stops, deliveries, and compartment loads."""
    dispatch_run_id = payload["dispatch_run_id"]
    plan_date = date.fromisoformat(payload.get("plan_date", "2026-04-05"))
    depot_code = payload.get("depot_code", "DEPOT-01")
    horizon_h = int(payload.get("planning_horizon_hours", 36))
    max_runtime_s = int(payload.get("maximum_runtime_seconds", 3))
    peak_penalty = bool(payload.get("peak_penalty_enabled", True))
    cong_mult = float(payload.get("urban_congestion_multiplier", DEFAULT_URBAN_CONGESTION_MULTIPLIER))
    allow_drop = bool(payload.get("allow_dropped_deliveries", True))

    session.execute(
        text("UPDATE fnp.dispatch_runs SET status = 'RUNNING' WHERE id = CAST(:id AS uuid)"),
        {"id": dispatch_run_id},
    )
    session.commit()

    rg = graph if (graph is not None and graph.is_loaded) else get_or_load_road_graph(session)
    if not rg.is_loaded:
        raise RuntimeError("Road graph is empty; run seed-demo before dispatching.")

    depot, vehicles = load_fleet_and_depot(session, depot_code=depot_code)
    _, forecasts = compute_all_inventory_forecasts(session, horizon_hours=horizon_h)
    points_xy, orders = build_dispatch_orders_from_forecasts(session, depot, forecasts, vehicles)

    t_mat, d_mat = rg.pair_time_and_distance_matrices_xy(
        points_xy,
        congestion_multiplier=cong_mult,
        local_access_speed_kph=DEFAULT_LOCAL_ACCESS_SPEED_KPH,
    )

    result = solve_multi_compartment_cvrptw(
        plan_date=plan_date,
        vehicles=vehicles,
        orders=orders,
        time_matrix_min=t_mat,
        distance_matrix_km=d_mat,
        reload_duration_minutes=int(depot["reload_duration_minutes"]),
        maximum_runtime_seconds=max_runtime_s,
        peak_penalty_enabled=peak_penalty,
        allow_dropped_deliveries=allow_drop,
    )

    # Record model provenance row
    model_run_id = uuid.uuid4()
    input_hash = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    result.assumptions["depot_code"] = depot_code
    result.assumptions["urban_congestion_multiplier"] = cong_mult
    result.assumptions["validation"] = result.validation

    session.execute(
        text(
            """
            INSERT INTO fnp.model_runs (
                id, model_type, model_version, input_hash,
                assumptions, provenance, synthetic_baseline, is_estimate
            )
            VALUES (
                :id, 'CVRPTW_DISPATCH', :ver, :ihash,
                CAST(:assumptions AS jsonb), CAST(:prov AS jsonb), TRUE, TRUE
            )
            """
        ),
        {
            "id": model_run_id,
            "ver": CVRPTW_MODEL_VERSION,
            "ihash": input_hash,
            "assumptions": json.dumps(result.assumptions),
            "prov": json.dumps(
                {
                    "engine": "OR-Tools RoutingModel + GLS",
                    "routing_scc_nodes": rg.metadata().scc_node_count,
                    "orders_considered": len(orders),
                }
            ),
        },
    )

    grade_id_map = {
        r.code: r.id
        for r in session.execute(text("SELECT code, id FROM fnp.fuel_grades")).all()
    }

    # Clear any partial rows if this job is retried.
    session.execute(
        text("DELETE FROM fnp.dispatch_routes WHERE dispatch_run_id = CAST(:rid AS uuid)"),
        {"rid": dispatch_run_id},
    )

    for route in result.routes:
        route_id = uuid.uuid4()
        session.execute(
            text(
                """
                INSERT INTO fnp.dispatch_routes (
                    id, dispatch_run_id, vehicle_id, trip_number, route_sequence,
                    total_distance_km, total_duration_minutes
                )
                VALUES (
                    :id, CAST(:run_id AS uuid), CAST(:vid AS uuid), :trip, :seq, :dist, :dur
                )
                """
            ),
            {
                "id": route_id,
                "run_id": dispatch_run_id,
                "vid": route["vehicle_id"],
                "trip": route["trip_number"],
                "seq": route["route_sequence"],
                "dist": route["total_distance_km"],
                "dur": route["total_duration_minutes"],
            },
        )
        for stop in route["stops"]:
            stop_id = uuid.uuid4()
            session.execute(
                text(
                    """
                    INSERT INTO fnp.dispatch_stops (
                        id, route_id, station_id, sequence_number,
                        window_start, window_end, arrival_time, service_start, departure_time,
                        congestion_band, peak_penalty_incurred
                    )
                    VALUES (
                        :id, :route_id, CAST(:sid AS uuid), :seq,
                        :ws, :we, :arr, :ss, :dep, :band, :pen
                    )
                    """
                ),
                {
                    "id": stop_id,
                    "route_id": route_id,
                    "sid": stop["station_id"],
                    "seq": stop["sequence_number"],
                    "ws": stop["window_start"],
                    "we": stop["window_end"],
                    "arr": stop["arrival_time"],
                    "ss": stop["service_start"],
                    "dep": stop["departure_time"],
                    "band": stop["congestion_band"],
                    "pen": stop["peak_penalty_incurred"],
                },
            )
            for g_code, liters in stop["deliveries"].items():
                if liters > 0:
                    session.execute(
                        text(
                            """
                            INSERT INTO fnp.dispatch_deliveries (id, stop_id, fuel_grade_id, liters)
                            VALUES (:id, :stop_id, :gid, :liters)
                            """
                        ),
                        {
                            "id": uuid.uuid4(),
                            "stop_id": stop_id,
                            "gid": grade_id_map[g_code],
                            "liters": liters,
                        },
                    )
        for cl in route["compartment_loads"]:
            session.execute(
                text(
                    """
                    INSERT INTO fnp.dispatch_compartment_loads (
                        id, route_id, compartment_id, fuel_grade_id, loaded_liters
                    )
                    VALUES (:id, :route_id, CAST(:cid AS uuid), :gid, :loaded)
                    """
                ),
                {
                    "id": uuid.uuid4(),
                    "route_id": route_id,
                    "cid": cl["compartment_id"],
                    "gid": grade_id_map[cl["fuel_grade"]],
                    "loaded": cl["loaded_liters"],
                },
            )

    session.execute(
        text(
            """
            UPDATE fnp.dispatch_runs
            SET model_run_id = :mrid,
                status = :status,
                solver_status = :sstatus,
                objective_value = :obj,
                runtime_ms = :rt,
                summary = CAST(:summary AS jsonb),
                unserved_orders = CAST(:unserved AS jsonb),
                assumptions = CAST(:assumptions AS jsonb)
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {
            "id": dispatch_run_id,
            "mrid": model_run_id,
            "status": result.status,
            "sstatus": result.solver_status,
            "obj": result.objective_value,
            "rt": result.runtime_ms,
            "summary": json.dumps(result.summary),
            "unserved": json.dumps(result.unserved_orders),
            "assumptions": json.dumps(result.assumptions),
        },
    )
    session.commit()
    return {
        "dispatch_run_id": dispatch_run_id,
        "solver_status": result.solver_status,
        "runtime_ms": result.runtime_ms,
        "summary": result.summary,
    }


def execute_scenario_exact_dispatch(
    session: Session,
    payload: dict[str, Any],
    graph: DirectedRoadGraph | None = None,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Run baseline vs post-intervention OR-Tools CVRPTW without writing to fnp.stations (Adjustment #1)."""
    comparison_id = payload["comparison_id"]
    scenario_id = payload["scenario_id"]

    session.execute(
        text("UPDATE fnp.simulation_dispatch_comparisons SET status = 'RUNNING' WHERE id = CAST(:id AS uuid)"),
        {"id": comparison_id},
    )
    session.commit()

    scen = session.execute(
        text(
            """
            SELECT request_payload, result_payload
            FROM fnp.simulation_scenarios
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": scenario_id},
    ).mappings().first()
    if scen is None:
        raise ValueError(f"Saved scenario '{scenario_id}' not found")

    rg = graph if (graph is not None and graph.is_loaded) else get_or_load_road_graph(session)
    depot, vehicles = load_fleet_and_depot(session, "DEPOT-01")
    _, forecasts = compute_all_inventory_forecasts(session, horizon_hours=36)
    base_points, base_orders = build_dispatch_orders_from_forecasts(session, depot, forecasts, vehicles)

    bt, bd = rg.pair_time_and_distance_matrices_xy(
        base_points,
        congestion_multiplier=DEFAULT_URBAN_CONGESTION_MULTIPLIER,
        local_access_speed_kph=DEFAULT_LOCAL_ACCESS_SPEED_KPH,
    )
    plan_dt = date(2026, 4, 5)
    base_res = solve_multi_compartment_cvrptw(
        plan_date=plan_dt,
        vehicles=vehicles,
        orders=base_orders,
        time_matrix_min=bt,
        distance_matrix_km=bd,
        reload_duration_minutes=int(depot["reload_duration_minutes"]),
        maximum_runtime_seconds=3,
        peak_penalty_enabled=True,
    )
    if job_id:
        touch_job_heartbeat(session, job_id)

    # Post-intervention: scale incumbent demands by Huff ratio + add virtual candidate order (NEVER touches fnp.stations).
    rp = scen["result_payload"] or {}
    ds = rp.get("demand_shift") or {}
    ti = rp.get("tanker_impact") or {}
    cs = rp.get("candidate_site") or {}
    ratios = ds.get("all_station_ratios") or {}
    snapped_loc = cs.get("snapped_location") or {}
    from pyproj import Transformer
    tx = Transformer.from_crs("EPSG:4326", "EPSG:32639", always_xy=True).transform
    cx, cy = tx(float(snapped_loc["longitude"]), float(snapped_loc["latitude"]))

    post_points = list(base_points) + [(float(cx), float(cy))]
    cand_point_idx = len(post_points) - 1
    post_orders: list[DeliveryOrderSpec] = []
    for o in base_orders:
        r = float(ratios.get(o.station_code, 1.0))
        scaled_demands = {
            g: max(500, int(round((amt * r) / 500.0) * 500))
            for g, amt in o.demands_l.items()
            if amt * r >= 500.0
        }
        if scaled_demands:
            post_orders.append(
                DeliveryOrderSpec(
                    station_id=o.station_id,
                    station_code=o.station_code,
                    station_name=o.station_name,
                    point_index=o.point_index,
                    demands_l=scaled_demands,
                    urgency=o.urgency,
                    window_start_min=o.window_start_min,
                    window_end_min=o.window_end_min,
                    service_duration_min=o.service_duration_min,
                )
            )

    grade_gross = ti.get("grade_gross_weekly_delivery_l") or {}
    # Daily replenishment equivalent (~weekly / 7), rounded to 500 L, min 2,000 L if grade active
    cand_demands = {
        g: min(8000, max(2000, int(round((float(vol) / 7.0) / 500.0) * 500)))
        for g, vol in grade_gross.items()
        if float(vol) > 0
    }
    if cand_demands:
        post_orders.append(
            DeliveryOrderSpec(
                station_id=scenario_id,
                station_code="SIM-CANDIDATE",
                station_name="Simulated Candidate Station",
                point_index=cand_point_idx,
                demands_l=cand_demands,
                urgency="CRITICAL",
                window_start_min=5 * 60,
                window_end_min=19 * 60,
                service_duration_min=25,
            )
        )

    pt, pd = rg.pair_time_and_distance_matrices_xy(
        post_points,
        congestion_multiplier=DEFAULT_URBAN_CONGESTION_MULTIPLIER,
        local_access_speed_kph=DEFAULT_LOCAL_ACCESS_SPEED_KPH,
    )
    post_res = solve_multi_compartment_cvrptw(
        plan_date=plan_dt,
        vehicles=vehicles,
        orders=post_orders,
        time_matrix_min=pt,
        distance_matrix_km=pd,
        reload_duration_minutes=int(depot["reload_duration_minutes"]),
        maximum_runtime_seconds=3,
        peak_penalty_enabled=True,
    )

    delta_summary = {
        "trips_delta": int(post_res.summary.get("total_trips_used", 0)) - int(base_res.summary.get("total_trips_used", 0)),
        "distance_km_delta": round(float(post_res.summary.get("total_distance_km", 0.0)) - float(base_res.summary.get("total_distance_km", 0.0)), 3),
        "fuel_delivered_l_delta": int(post_res.summary.get("total_fuel_delivered_l", 0)) - int(base_res.summary.get("total_fuel_delivered_l", 0)),
        "candidate_station_inserted_into_fnp_stations": False,
    }
    assumptions = {
        **post_res.assumptions,
        "comparison_mode": "SCENARIO_SCOPED_VIRTUAL_CANDIDATE",
        "fnp_stations_untouched": True,
    }

    session.execute(
        text(
            """
            UPDATE fnp.simulation_dispatch_comparisons
            SET status = 'COMPLETED',
                solver_status = :sstatus,
                runtime_ms = :rt,
                baseline_summary = CAST(:bsum AS jsonb),
                post_intervention_summary = CAST(:psum AS jsonb),
                delta_summary = CAST(:dsum AS jsonb),
                post_intervention_routes = CAST(:routes AS jsonb),
                unserved_orders = CAST(:unserved AS jsonb),
                assumptions = CAST(:assumptions AS jsonb)
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {
            "id": comparison_id,
            "sstatus": post_res.solver_status,
            "rt": int(base_res.runtime_ms + post_res.runtime_ms),
            "bsum": json.dumps(base_res.summary),
            "psum": json.dumps(post_res.summary),
            "dsum": json.dumps(delta_summary),
            "routes": json.dumps(post_res.routes),
            "unserved": json.dumps(post_res.unserved_orders),
            "assumptions": json.dumps(assumptions),
        },
    )
    session.commit()
    return {"comparison_id": comparison_id, "solver_status": post_res.solver_status, "delta_summary": delta_summary}


def process_job(session: Session, job: dict[str, Any], graph: DirectedRoadGraph | None = None) -> None:
    settings = get_settings()
    job_id = job["id"]
    job_type = job["job_type"]
    payload = job["payload"] or {}
    attempts = int(job["attempts"])
    max_attempts = int(job["max_attempts"])
    t0 = time.perf_counter()
    try:
        if job_type == "NOOP_HEALTH":
            result = {"ok": True, "message": "Worker heartbeat processed"}
        elif job_type == "DISPATCH_OPTIMIZATION":
            result = execute_dispatch_job(session, payload, graph=graph)
        elif job_type == "SCENARIO_EXACT_DISPATCH":
            result = execute_scenario_exact_dispatch(session, payload, graph=graph, job_id=job_id)
        elif job_type == "LAND_WATCH_INGEST":
            result = run_land_watch_ingestion(
                session=session,
                settings=settings,
                graph=graph,
                feed_url_override=payload.get("feed_url"),
            )
        else:
            raise NotImplementedError(f"Unsupported job type '{job_type}'.")

        session.execute(
            text(
                """
                UPDATE fnp.jobs
                SET status = 'COMPLETED',
                    result = CAST(:res AS jsonb),
                    completed_at = NOW(),
                    error_message = NULL,
                    error_detail = NULL,
                    heartbeat_at = NULL
                WHERE id = CAST(:id AS uuid)
                """
            ),
            {"id": job_id, "res": json.dumps(result)},
        )
        session.commit()
        dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        logger.info(
            "Worker job completed",
            extra={
                "job_id": job_id,
                "job_type": job_type,
                "attempt": attempts,
                "max_attempts": max_attempts,
                "solver_status": result.get("solver_status") if isinstance(result, dict) else None,
                "duration_ms": dur_ms,
            },
        )
    except Exception as exc:
        session.rollback()
        dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        is_dead = attempts >= max_attempts
        new_status = "FAILED" if is_dead else "QUEUED"
        delay_s = 0.0 if is_dead else float(settings.worker_backoff_base_seconds) * (2 ** max(0, attempts - 1))
        err_detail = {
            "error_type": type(exc).__name__,
            "message": str(exc),
            "attempt": attempts,
            "max_attempts": max_attempts,
            "dead_letter": is_dead,
            "retry_in_seconds": None if is_dead else delay_s,
            "failed_at": datetime.now(timezone.utc).isoformat(),
        }
        if is_dead:
            _sync_failed_linked_records(session, job_type, payload, err_detail)
            session.execute(
                text(
                    """
                    UPDATE fnp.jobs
                    SET status = 'FAILED',
                        error_message = :err,
                        error_detail = CAST(:detail AS jsonb),
                        locked_at = NULL,
                        heartbeat_at = NULL
                    WHERE id = CAST(:id AS uuid)
                    """
                ),
                {"id": job_id, "err": str(exc), "detail": json.dumps(err_detail)},
            )
        else:
            session.execute(
                text(
                    """
                    UPDATE fnp.jobs
                    SET status = 'QUEUED',
                        available_at = NOW() + make_interval(secs => :delay_s),
                        error_message = :err,
                        error_detail = CAST(:detail AS jsonb),
                        locked_at = NULL,
                        heartbeat_at = NULL
                    WHERE id = CAST(:id AS uuid)
                    """
                ),
                {"id": job_id, "delay_s": delay_s, "err": str(exc), "detail": json.dumps(err_detail)},
            )
        session.commit()
        log_fn = logger.exception if is_dead else logger.warning
        log_fn(
            f"Worker job error -> {new_status}",
            extra={
                "job_id": job_id,
                "job_type": job_type,
                "attempt": attempts,
                "max_attempts": max_attempts,
                "dead_letter": is_dead,
                "error_type": type(exc).__name__,
                "duration_ms": dur_ms,
            },
        )


def run_worker_loop() -> None:
    settings = get_settings()
    configure_logging(level=settings.log_level, json_logs=settings.log_json)
    signal.signal(signal.SIGINT, _handle_stop)
    signal.signal(signal.SIGTERM, _handle_stop)

    logger.info("Fuel Network Planner worker started (poll=%.1fs)", settings.worker_poll_seconds)
    factory = get_session_factory()
    try:
        with factory() as init_session:
            get_or_load_road_graph(init_session)
    except Exception:
        logger.warning("Initial road graph preload deferred until first dispatch job.")

    while _running:
        try:
            with factory() as session:
                reclaim_stale_running_jobs(session)
                job = claim_next_job(session)
                if job is not None:
                    process_job(session, job)
                    continue
        except Exception:
            logger.exception("Worker poll iteration failed; retrying after sleep")
        time.sleep(settings.worker_poll_seconds)
    logger.info("Worker stopped.")


if __name__ == "__main__":
    run_worker_loop()
