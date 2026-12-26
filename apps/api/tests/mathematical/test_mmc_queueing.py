"""Mathematical verification tests for the M/M/c Erlang-C queueing model (AD-006)."""
from __future__ import annotations

import math

import pytest

from fuelnet.services.queueing import (
    PoolSpec,
    evaluate_station_pools,
    mmc_queue,
    utilization_band,
)


def test_mm1_analytical_exact_identity():
    # For c=1: rho=lam/mu, P_wait=rho, Wq = (rho / (mu - lam)) * 60 min, Lq = rho^2 / (1-rho).
    q = mmc_queue(arrival_rate_per_hour=6.0, service_rate_per_server_per_hour=10.0, servers=1)
    assert q.queue_state == "FINITE"
    assert math.isclose(q.utilization, 0.6, rel_tol=1e-9)
    assert math.isclose(q.probability_wait, 0.6, rel_tol=1e-9)
    assert math.isclose(q.wait_time_minutes, 9.0, rel_tol=1e-9)
    assert math.isclose(q.system_time_minutes, 15.0, rel_tol=1e-9)
    assert math.isclose(q.queue_length_vehicles, 0.9, rel_tol=1e-9)
    assert q.status == "GREEN"


def test_mmc_spec_example_38_6_7_5():
    # Review spec example: lambda=38, c=6, s=8 min -> mu=7.5 -> rho=0.844444...
    q = mmc_queue(38.0, 7.5, 6)
    assert q.queue_state == "FINITE"
    assert math.isclose(q.utilization, 38.0 / 45.0, rel_tol=1e-9)
    assert q.status == "AMBER"
    assert q.wait_time_minutes is not None and q.wait_time_minutes > 0.0
    # Little's law: Lq = lambda * Wq_hours
    assert math.isclose(q.queue_length_vehicles, 38.0 * (q.wait_time_minutes / 60.0), rel_tol=1e-9)
    # Independent brute-force check
    a = 38.0 / 7.5
    p0 = 1.0 / (sum(a**n / math.factorial(n) for n in range(6)) + (a**6 / math.factorial(6)) / (1.0 - 38.0 / 45.0))
    p_wait = (a**6 / math.factorial(6)) / (1.0 - 38.0 / 45.0) * p0
    wq_min = 60.0 * p_wait / (45.0 - 38.0)
    assert math.isclose(q.probability_wait, p_wait, rel_tol=1e-9)
    assert math.isclose(q.wait_time_minutes, wq_min, rel_tol=1e-9)


def test_zero_arrivals_returns_idle_zero_wait():
    q = mmc_queue(0.0, 7.5, 6)
    assert q.queue_state == "IDLE"
    assert q.status == "GREEN"
    assert q.utilization == 0.0
    assert q.wait_time_minutes == 0.0
    assert q.probability_wait == 0.0
    assert q.queue_length_vehicles == 0.0
    assert math.isclose(q.system_time_minutes, 8.0, rel_tol=1e-9)


def test_zero_servers_returns_unavailable():
    q = mmc_queue(10.0, 7.5, 0)
    assert q.queue_state == "UNAVAILABLE"
    assert q.status == "UNAVAILABLE"
    assert q.utilization is None
    assert q.wait_time_minutes is None
    assert q.reason is not None


@pytest.mark.parametrize("lam", [30.0, 31.0, 50.0])
def test_unstable_queue_never_returns_finite_wait(lam: float):
    q = mmc_queue(lam, 7.5, 4)
    assert q.queue_state == "UNSTABLE"
    assert q.status == "RED"
    assert q.utilization is not None and q.utilization >= 1.0
    assert q.wait_time_minutes is None
    assert q.system_time_minutes is None
    assert q.queue_length_vehicles is None
    assert q.probability_wait is None
    assert q.reason == "Arrival rate exceeds effective service capacity"


def test_high_server_count_numerical_stability():
    # Recurrence avoids factorial overflow even at c=200.
    q = mmc_queue(1400.0, 8.0, 200)
    assert q.queue_state == "FINITE"
    assert math.isclose(q.utilization, 1400.0 / 1600.0, rel_tol=1e-9)
    assert q.wait_time_minutes is not None and math.isfinite(q.wait_time_minutes)


def test_invalid_inputs_raise():
    with pytest.raises(ValueError):
        mmc_queue(-1.0, 7.5, 4)
    with pytest.raises(ValueError):
        mmc_queue(math.nan, 7.5, 4)
    with pytest.raises(ValueError):
        mmc_queue(10.0, 0.0, 4)
    with pytest.raises(ValueError):
        mmc_queue(10.0, -5.0, 4)
    with pytest.raises(ValueError):
        mmc_queue(10.0, 7.5, -1)


def test_utilization_band_boundaries():
    assert utilization_band(None) == "UNAVAILABLE"
    assert utilization_band(0.0) == "GREEN"
    assert utilization_band(0.6999) == "GREEN"
    assert utilization_band(0.70) == "AMBER"
    assert utilization_band(0.85) == "AMBER"
    assert utilization_band(0.8501) == "RED"
    assert utilization_band(1.05) == "RED"


def test_shared_gasoline_pool_combines_91_and_95_ad006():
    pools = [
        PoolSpec(
            pool_code="GASOLINE_SHARED",
            pool_type="SHARED_MULTI_GRADE",
            effective_servers=4,
            mean_service_minutes=8.0,  # mu=7.5 -> cap=30 veh/hr
            fuel_grades=("91", "95"),
        ),
        PoolSpec(
            pool_code="DIESEL_DEDICATED",
            pool_type="DEDICATED_GRADE",
            effective_servers=2,
            mean_service_minutes=10.0,  # mu=6.0 -> cap=12 veh/hr
            fuel_grades=("DIESEL",),
        ),
    ]
    # 91=16, 95=12 -> shared lambda = 28 (NOT duplicated or split into 4+4)
    summary = evaluate_station_pools(pools, {"91": 16.0, "95": 12.0, "DIESEL": 4.0})
    assert summary.limiting_pool_code == "GASOLINE_SHARED"
    assert math.isclose(summary.utilization, 28.0 / 30.0, rel_tol=1e-9)
    assert summary.status == "RED"

    gas_pool = next(p for p in summary.pools if p.pool_code == "GASOLINE_SHARED")
    diesel_pool = next(p for p in summary.pools if p.pool_code == "DIESEL_DEDICATED")
    assert math.isclose(gas_pool.estimate.arrival_rate_per_hour, 28.0, rel_tol=1e-9)
    assert math.isclose(diesel_pool.estimate.arrival_rate_per_hour, 4.0, rel_tol=1e-9)
    assert diesel_pool.estimate.status == "GREEN"

    g91 = next(g for g in summary.grades if g.fuel_grade == "91")
    g95 = next(g for g in summary.grades if g.fuel_grade == "95")
    assert g91.wait_time_minutes == g95.wait_time_minutes == gas_pool.estimate.wait_time_minutes
    assert g91.effective_servers == 4 and g95.effective_servers == 4
