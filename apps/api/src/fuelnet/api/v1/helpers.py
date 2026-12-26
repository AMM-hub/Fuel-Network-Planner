"""Shared helper functions for querying station pools and building ResponseMeta."""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from fuelnet.config.settings import get_settings
from fuelnet.schemas.common import ResponseMeta
from fuelnet.schemas.network import GradeLoadMetric, PoolLoadMetric
from fuelnet.services.queueing import MODEL_VERSION as QUEUE_MODEL_VERSION
from fuelnet.services.queueing import PoolQueueResult, PoolSpec, StationQueueSummary


def build_meta(
    session: Session,
    model_version: str = QUEUE_MODEL_VERSION,
    scenario_id: str | None = None,
    extra_assumptions: dict[str, Any] | None = None,
) -> ResponseMeta:
    settings = get_settings()
    sid = scenario_id or settings.default_scenario_id
    scen = session.execute(
        text(
            """
            SELECT id, seed, generator_version, config_hash, dataset_hash,
                   start_date, days, station_count, hourly_grade_rows, created_at
            FROM fnp.scenario_definitions
            WHERE id = :sid
            """
        ),
        {"sid": sid},
    ).mappings().first()

    sources = session.execute(
        text(
            """
            SELECT source_key, source_type, license_label, attribution_text,
                   spatial_resolution, fetched_at, content_hash
            FROM fnp.data_sources
            ORDER BY source_key
            """
        )
    ).mappings().all()

    assumptions: dict[str, Any] = {
        "queue_model": "M/M/c (Erlang-C)",
        "arrival_rate_estimation": "Piecewise hourly weekday/weekend cohort mean across 90-day synthetic history",
        "weekend_days_bahrain": ["Friday", "Saturday"],
        "shared_gasoline_pool_rule": "Grades 91 and 95 share a single physical pump-bay server pool (AD-006); counts are never duplicated.",
        "diesel_pool_rule": "Dedicated Diesel pump bays are evaluated as an independent M/M/c pool.",
        "unstable_queue_handling": "When utilization >= 1.0, queue_state='UNSTABLE' and wait_time_minutes=null (no fabricated finite wait).",
        "utilization_thresholds": {"GREEN": "< 0.70", "AMBER": "0.70 - 0.85", "RED": "> 0.85"},
        "all_operational_data_synthetic": True,
    }
    if extra_assumptions:
        assumptions.update(extra_assumptions)

    provenance: dict[str, Any] = {
        "sources": [
            {
                "source_key": r["source_key"],
                "source_type": r["source_type"],
                "license_label": r["license_label"],
                "attribution_text": r["attribution_text"],
                "spatial_resolution": r["spatial_resolution"],
                "fetched_at": r["fetched_at"].isoformat() if r["fetched_at"] else None,
                "content_hash": r["content_hash"],
            }
            for r in sources
        ],
        "fuel_station_pois_imported": False,
    }
    if scen:
        provenance["scenario"] = {
            "id": scen["id"],
            "seed": scen["seed"],
            "generator_version": scen["generator_version"],
            "config_hash": scen["config_hash"],
            "dataset_hash": scen["dataset_hash"],
            "start_date": scen["start_date"].isoformat(),
            "days": scen["days"],
            "station_count": scen["station_count"],
            "hourly_grade_rows": scen["hourly_grade_rows"],
        }
        data_gen_at = scen["created_at"].isoformat() if scen["created_at"] else None
    else:
        data_gen_at = None

    return ResponseMeta(
        estimate=True,
        estimate_label="ESTIMATE — Synthetic Baseline",
        baseline="SYNTHETIC",
        timezone=settings.timezone,
        model_version=model_version,
        scenario_id=sid if scen else scenario_id,
        data_generated_at=data_gen_at,
        assumptions_available=True,
        assumptions=assumptions,
        provenance=provenance,
    )


def load_station_pools(session: Session, station_ids: list[str] | None = None) -> dict[str, list[PoolSpec]]:
    """Fetch PoolSpec objects grouped by station UUID string from PostGIS."""
    params: dict[str, Any] = {}
    where_clause = ""
    if station_ids is not None:
        where_clause = "WHERE sp.station_id = ANY(CAST(:sids AS uuid[]))"
        params["sids"] = station_ids

    rows = session.execute(
        text(
            f"""
            SELECT
                sp.station_id::text AS station_id,
                sp.pool_code,
                sp.pool_type,
                sp.effective_servers,
                sp.mean_service_minutes,
                sp.service_discipline,
                sp.allocation_assumption,
                ARRAY_AGG(fg.code ORDER BY fg.code) AS fuel_grades
            FROM fnp.station_service_pools sp
            JOIN fnp.station_grade_assets ga ON ga.service_pool_id = sp.id
            JOIN fnp.fuel_grades fg ON fg.id = ga.fuel_grade_id
            {where_clause}
            GROUP BY sp.id
            ORDER BY sp.station_id, sp.pool_code
            """
        ),
        params,
    ).mappings().all()

    by_station: dict[str, list[PoolSpec]] = {}
    for r in rows:
        by_station.setdefault(r["station_id"], []).append(
            PoolSpec(
                pool_code=r["pool_code"],
                pool_type=r["pool_type"],
                effective_servers=int(r["effective_servers"]),
                mean_service_minutes=float(r["mean_service_minutes"]),
                fuel_grades=tuple(str(g) for g in r["fuel_grades"]),
                service_discipline=r["service_discipline"],
                allocation_assumption=r["allocation_assumption"],
            )
        )
    return by_station


def pool_result_to_schema(pr: PoolQueueResult) -> PoolLoadMetric:
    est = pr.estimate
    cap = est.servers * est.service_rate_per_server_per_hour
    return PoolLoadMetric(
        pool_code=pr.pool_code,
        pool_type=pr.pool_type,
        fuel_grades=list(pr.fuel_grades),
        service_discipline=pr.service_discipline,
        allocation_assumption=pr.allocation_assumption,
        effective_servers=est.servers,
        mean_service_minutes=round(pr.mean_service_minutes, 3),
        service_rate_per_server_per_hour=round(est.service_rate_per_server_per_hour, 4),
        service_capacity_vehicles_per_hour=round(cap, 4),
        arrival_rate_vehicles_per_hour=round(est.arrival_rate_per_hour, 3),
        utilization=round(est.utilization, 5) if est.utilization is not None else None,
        utilization_pct=round(est.utilization * 100.0, 2) if est.utilization is not None else None,
        status=est.status,
        queue_state=est.queue_state,
        wait_time_minutes=round(est.wait_time_minutes, 3) if est.wait_time_minutes is not None else None,
        system_time_minutes=round(est.system_time_minutes, 3) if est.system_time_minutes is not None else None,
        queue_length_vehicles=round(est.queue_length_vehicles, 4) if est.queue_length_vehicles is not None else None,
        probability_wait=round(est.probability_wait, 5) if est.probability_wait is not None else None,
        reason=est.reason,
    )


def summary_grades_to_schema(summary: StationQueueSummary) -> list[GradeLoadMetric]:
    return [
        GradeLoadMetric(
            grade=g.fuel_grade,
            pool_code=g.pool_code,
            pool_type=g.pool_type,
            arrival_rate_vehicles_per_hour=round(g.arrival_rate_vehicles_per_hour, 3),
            pool_arrival_rate_vehicles_per_hour=round(g.pool_arrival_rate_vehicles_per_hour, 3),
            pool_capacity_vehicles_per_hour=round(g.pool_capacity_vehicles_per_hour, 4),
            effective_servers=g.effective_servers,
            utilization=round(g.utilization, 5) if g.utilization is not None else None,
            utilization_pct=round(g.utilization * 100.0, 2) if g.utilization is not None else None,
            status=g.status,
            queue_state=g.queue_state,
            wait_time_minutes=round(g.wait_time_minutes, 3) if g.wait_time_minutes is not None else None,
            allocation_assumption=g.allocation_assumption,
        )
        for g in summary.grades
    ]
