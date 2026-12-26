"""M/M/c Erlang-C queueing model with AD-006 shared gasoline pool support."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Sequence

MODEL_VERSION = "queue-1.0.0"

AMBER_LOWER = 0.70
RED_LOWER = 0.85


@dataclass(frozen=True)
class QueueEstimate:
    arrival_rate_per_hour: float
    service_rate_per_server_per_hour: float
    servers: int
    utilization: float | None
    status: str
    queue_state: str
    wait_time_minutes: float | None
    system_time_minutes: float | None
    queue_length_vehicles: float | None
    probability_wait: float | None
    reason: str | None = None


@dataclass(frozen=True)
class PoolSpec:
    pool_code: str
    pool_type: str  # SHARED_MULTI_GRADE | DEDICATED_GRADE
    effective_servers: int
    mean_service_minutes: float
    fuel_grades: tuple[str, ...]
    service_discipline: str = "FCFS_SHARED"
    allocation_assumption: str = (
        "Grades in this pool share the same physical server pool under FCFS discipline; "
        "pump positions are not double-counted across grades."
    )


@dataclass(frozen=True)
class PoolQueueResult:
    pool_code: str
    pool_type: str
    fuel_grades: tuple[str, ...]
    service_discipline: str
    allocation_assumption: str
    mean_service_minutes: float
    estimate: QueueEstimate


@dataclass(frozen=True)
class GradeQueueResult:
    fuel_grade: str
    pool_code: str
    pool_type: str
    arrival_rate_vehicles_per_hour: float
    pool_arrival_rate_vehicles_per_hour: float
    pool_capacity_vehicles_per_hour: float
    effective_servers: int
    utilization: float | None
    status: str
    queue_state: str
    wait_time_minutes: float | None
    allocation_assumption: str


@dataclass(frozen=True)
class StationQueueSummary:
    limiting_pool_code: str
    utilization: float | None
    status: str
    queue_state: str
    wait_time_minutes: float | None
    total_arrival_rate_vehicles_per_hour: float
    limiting_pool_capacity_vehicles_per_hour: float
    pools: tuple[PoolQueueResult, ...]
    grades: tuple[GradeQueueResult, ...]


def utilization_band(utilization: float | None) -> str:
    """Classify utilization ratio: <0.70 GREEN, 0.70..0.85 AMBER, >0.85 RED."""
    if utilization is None or not math.isfinite(utilization):
        return "UNAVAILABLE"
    if utilization < AMBER_LOWER:
        return "GREEN"
    if utilization <= RED_LOWER:
        return "AMBER"
    return "RED"


def mmc_queue(
    arrival_rate_per_hour: float,
    service_rate_per_server_per_hour: float,
    servers: int,
) -> QueueEstimate:
    """Exact stationary M/M/c Erlang-C calculation with numerical overflow protection.

    Units:
        arrival_rate_per_hour (lambda): vehicles/hour (>= 0)
        service_rate_per_server_per_hour (mu): vehicles/hour/server (> 0)
        servers (c): integer effective parallel servers (>= 0; c=0 -> UNAVAILABLE)
        wait_time_minutes (W_q): minutes (None when UNSTABLE or UNAVAILABLE)
    """
    lam = float(arrival_rate_per_hour)
    mu = float(service_rate_per_server_per_hour)
    if not math.isfinite(lam) or lam < 0.0:
        raise ValueError("arrival_rate_per_hour must be finite and >= 0")
    if not math.isfinite(mu) or mu <= 0.0:
        raise ValueError("service_rate_per_server_per_hour must be finite and > 0")
    if isinstance(servers, bool) or not isinstance(servers, int) or servers < 0:
        raise ValueError("servers must be an integer >= 0")

    c = servers
    if c == 0:
        return QueueEstimate(
            arrival_rate_per_hour=lam,
            service_rate_per_server_per_hour=mu,
            servers=0,
            utilization=None,
            status="UNAVAILABLE",
            queue_state="UNAVAILABLE",
            wait_time_minutes=None,
            system_time_minutes=None,
            queue_length_vehicles=None,
            probability_wait=None,
            reason="Station-grade service unavailable",
        )

    if lam == 0.0:
        return QueueEstimate(
            arrival_rate_per_hour=0.0,
            service_rate_per_server_per_hour=mu,
            servers=c,
            utilization=0.0,
            status="GREEN",
            queue_state="IDLE",
            wait_time_minutes=0.0,
            system_time_minutes=60.0 / mu,
            queue_length_vehicles=0.0,
            probability_wait=0.0,
            reason=None,
        )

    rho = lam / (c * mu)
    if rho >= 1.0:
        return QueueEstimate(
            arrival_rate_per_hour=lam,
            service_rate_per_server_per_hour=mu,
            servers=c,
            utilization=rho,
            status="RED",
            queue_state="UNSTABLE",
            wait_time_minutes=None,
            system_time_minutes=None,
            queue_length_vehicles=None,
            probability_wait=None,
            reason="Arrival rate exceeds effective service capacity",
        )

    # Recurrence avoids factorial overflow for larger c.
    a = lam / mu
    term = 1.0  # n = 0 term: a^0 / 0!
    partial_sum = term
    for n in range(1, c):
        term *= a / n
        partial_sum += term
    # n = c term divided by (1 - rho)
    term_c = term * (a / c)
    tail = term_c / (1.0 - rho)
    p0 = 1.0 / (partial_sum + tail)
    p_wait = tail * p0
    wq_hours = p_wait / (c * mu - lam)
    wq_minutes = 60.0 * wq_hours
    w_minutes = wq_minutes + (60.0 / mu)
    lq = lam * wq_hours

    return QueueEstimate(
        arrival_rate_per_hour=lam,
        service_rate_per_server_per_hour=mu,
        servers=c,
        utilization=rho,
        status=utilization_band(rho),
        queue_state="FINITE",
        wait_time_minutes=wq_minutes,
        system_time_minutes=w_minutes,
        queue_length_vehicles=lq,
        probability_wait=p_wait,
        reason=None,
    )


def _severity_rank(result: PoolQueueResult) -> tuple[int, float]:
    """Rank pools from least to most constrained to identify the limiting pool."""
    est = result.estimate
    if est.queue_state == "UNSTABLE":
        return (3, est.utilization or 0.0)
    if est.queue_state == "FINITE":
        return (2, est.utilization or 0.0)
    if est.queue_state == "IDLE":
        return (1, 0.0)
    return (0, -1.0)


def evaluate_station_pools(
    pools: Sequence[PoolSpec],
    arrivals_by_grade: Mapping[str, float],
    active_grade_filter: str | None = None,
) -> StationQueueSummary:
    """Evaluate station service pools according to AD-006.

    Grades sharing a SHARED_MULTI_GRADE pool (e.g. 91 + 95) are summed into a single
    arrival stream on that pool's physical server count. Individual grade results
    report the shared pool's utilization and wait time with explicit assumptions.
    """
    if not pools:
        raise ValueError("Station must define at least one service pool")

    pool_results: list[PoolQueueResult] = []
    grade_results: list[GradeQueueResult] = []
    total_arrivals = sum(max(0.0, float(v)) for v in arrivals_by_grade.values())

    for pool in pools:
        pool_lambda = sum(max(0.0, float(arrivals_by_grade.get(g, 0.0))) for g in pool.fuel_grades)
        mu = 60.0 / float(pool.mean_service_minutes)
        est = mmc_queue(pool_lambda, mu, int(pool.effective_servers))
        pool_results.append(
            PoolQueueResult(
                pool_code=pool.pool_code,
                pool_type=pool.pool_type,
                fuel_grades=pool.fuel_grades,
                service_discipline=pool.service_discipline,
                allocation_assumption=pool.allocation_assumption,
                mean_service_minutes=float(pool.mean_service_minutes),
                estimate=est,
            )
        )
        capacity = pool.effective_servers * mu
        for g in pool.fuel_grades:
            grade_results.append(
                GradeQueueResult(
                    fuel_grade=g,
                    pool_code=pool.pool_code,
                    pool_type=pool.pool_type,
                    arrival_rate_vehicles_per_hour=float(arrivals_by_grade.get(g, 0.0)),
                    pool_arrival_rate_vehicles_per_hour=pool_lambda,
                    pool_capacity_vehicles_per_hour=capacity,
                    effective_servers=pool.effective_servers,
                    utilization=est.utilization,
                    status=est.status,
                    queue_state=est.queue_state,
                    wait_time_minutes=est.wait_time_minutes,
                    allocation_assumption=pool.allocation_assumption,
                )
            )

    candidate_pools = pool_results
    if active_grade_filter and active_grade_filter.upper() != "ALL":
        target = active_grade_filter.upper()
        matched = [p for p in pool_results if target in {g.upper() for g in p.fuel_grades}]
        if matched:
            candidate_pools = matched

    limiting = max(candidate_pools, key=_severity_rank)
    l_est = limiting.estimate
    return StationQueueSummary(
        limiting_pool_code=limiting.pool_code,
        utilization=l_est.utilization,
        status=l_est.status,
        queue_state=l_est.queue_state,
        wait_time_minutes=l_est.wait_time_minutes,
        total_arrival_rate_vehicles_per_hour=total_arrivals,
        limiting_pool_capacity_vehicles_per_hour=l_est.servers * l_est.service_rate_per_server_per_hour,
        pools=tuple(pool_results),
        grades=tuple(grade_results),
    )
