"""Unit tests for SLA-gated advisor recommendations."""
from __future__ import annotations

import numpy as np

from fuelnet.services.advisor import compare_three_options
from fuelnet.services.gravity import HuffParams
from fuelnet.services.queueing import PoolSpec


def _make_station(
    code: str,
    gas_servers: int,
    diesel_servers: int,
    gas_svc_min: float,
    peak_91: float,
    peak_95: float,
    weekly_l: float,
) -> dict:
    pools = [
        PoolSpec(
            pool_code="GASOLINE_SHARED",
            pool_type="SHARED_MULTI_GRADE",
            effective_servers=gas_servers,
            mean_service_minutes=gas_svc_min,
            fuel_grades=("91", "95"),
        ),
        PoolSpec(
            pool_code="DIESEL_DEDICATED",
            pool_type="DEDICATED_GRADE",
            effective_servers=diesel_servers,
            mean_service_minutes=8.8,
            fuel_grades=("DIESEL",),
        ),
    ]
    hourly = [
        {"91": peak_91 * 0.35, "95": peak_95 * 0.35, "DIESEL": 2.0} if h not in (7, 8, 17, 18)
        else {"91": peak_91, "95": peak_95, "DIESEL": 3.3}
        for h in range(24)
    ]
    return {
        "station_code": code,
        "name": f"Test {code}",
        "cluster": "OVERLOADED_HIGHWAY_HUB",
        "gasoline_servers": gas_servers,
        "diesel_servers": diesel_servers,
        "pools": pools,
        "weekday_hourly_arrivals": hourly,
        "weekly_liters_sold": weekly_l,
    }


def test_operational_fix_disqualified_when_missing_sla_recommends_site_expansion():
    # Like SYN-001: c=4, s=7.8 -> c*mu = 30.77 veh/h; lambda = 35.55 -> rho = 115.5%
    # 15% service-time cut: s=6.63 -> rho = 98.2%, wait ~90 min -> FAILS SLA (<=85%, <=10 min)
    # +2 bays (c=6): rho = 77.0%, wait ~2.9 min -> PASSES SLA
    stations = [
        _make_station("SYN-001", gas_servers=4, diesel_servers=2, gas_svc_min=7.8, peak_91=21.5, peak_95=14.05, weekly_l=112_000.0),
        _make_station("SYN-002", gas_servers=6, diesel_servers=2, gas_svc_min=7.5, peak_91=15.0, peak_95=10.0, weekly_l=85_000.0),
    ]
    res = compare_three_options(
        target_idx=0,
        station_records=stations,
        demand_indices=np.array([0.8, 0.7, 0.6]),
        baseline_t_mat=np.array([[2.0, 6.0, 10.0], [8.0, 2.0, 6.0]]),
        candidate_t_vec=np.array([10.0, 6.0, 2.0]),
        candidate_site_meta={"source_cell_code": "HEX-TEST", "road_class": "secondary"},
        huff_params=HuffParams(outside_option_attractiveness=0.65),
        service_time_reduction_pct=15.0,
        extra_gasoline_servers=2,
        target_max_utilization=0.85,
        target_max_wait_minutes=10.0,
    )
    opt_a = res["options"]["operational_fix"]
    opt_b = res["options"]["site_expansion"]
    assert opt_a["post_queue"]["peak_utilization_pct"] > 95.0
    assert opt_a["post_queue"]["peak_wait_min"] > 50.0
    assert opt_a["meets_service_target"] is False
    assert opt_b["post_queue"]["peak_utilization_pct"] <= 85.0
    assert opt_b["post_queue"]["peak_wait_min"] <= 10.0
    assert opt_b["meets_service_target"] is True
    assert res["recommended_option"] == "SITE_EXPANSION"
    assert "service target" in res["recommendation_reason"].lower()


def test_operational_fix_recommended_when_meeting_sla():
    # Lightly overloaded: c=5, s=7.5 -> c*mu = 40.0; lambda = 35.6 -> rho = 89.0%
    # 15% cut: s=6.375 -> c*mu = 47.06 -> rho = 75.6%, wait < 3 min -> PASSES SLA
    stations = [
        _make_station("SYN-002", gas_servers=5, diesel_servers=2, gas_svc_min=7.5, peak_91=21.6, peak_95=14.0, weekly_l=100_000.0),
        _make_station("SYN-003", gas_servers=6, diesel_servers=2, gas_svc_min=7.5, peak_91=14.0, peak_95=9.0, weekly_l=80_000.0),
    ]
    res = compare_three_options(
        target_idx=0,
        station_records=stations,
        demand_indices=np.array([0.8, 0.7]),
        baseline_t_mat=np.array([[2.0, 9.0], [9.0, 2.0]]),
        candidate_t_vec=np.array([12.0, 12.0]),
        candidate_site_meta={"source_cell_code": "HEX-TEST", "road_class": "secondary"},
        huff_params=HuffParams(outside_option_attractiveness=0.65),
        service_time_reduction_pct=15.0,
        extra_gasoline_servers=2,
        target_max_utilization=0.85,
        target_max_wait_minutes=10.0,
    )
    assert res["options"]["operational_fix"]["meets_service_target"] is True
    assert res["recommended_option"] == "OPERATIONAL_FIX"


def test_new_station_wins_in_underserved_greenfield_corridor():
    # Remote high-demand corridor (far from incumbents -> minimal cannibalization, >55k net-new L/wk).
    # Two healthy incumbents serve cell 0 & 1; cell 2 is a dense greenfield district 35 min away.
    stations = [
        _make_station("SYN-001", gas_servers=6, diesel_servers=2, gas_svc_min=7.5, peak_91=14.0, peak_95=9.0, weekly_l=70_000.0),
        _make_station("SYN-002", gas_servers=6, diesel_servers=2, gas_svc_min=7.5, peak_91=14.0, peak_95=9.0, weekly_l=70_000.0),
    ]
    res = compare_three_options(
        target_idx=0,
        station_records=stations,
        demand_indices=np.array([0.8, 0.8, 1.0]),
        baseline_t_mat=np.array([[2.0, 8.0, 35.0], [8.0, 2.0, 35.0]]),
        candidate_t_vec=np.array([35.0, 35.0, 1.0]),
        candidate_site_meta={"source_cell_code": "GREENFIELD-01", "road_class": "primary"},
        huff_params=HuffParams(outside_option_attractiveness=0.80, travel_time_half_decay_minutes=5.0),
        candidate_gasoline_servers=8,
        candidate_diesel_servers=2,
    )
    opt_c = res["options"]["new_station"]
    econ = opt_c["economics"]
    assert opt_c["demand_shift"]["conservation_check"] == "PASS"
    assert opt_c["demand_shift"]["net_new_weekly_volume_l"] > 55_000.0
    assert econ["break_even_weekly_liters"] < 50_000.0
    assert econ["npv_bhd"] > 0.0
    assert econ["payback_years"] is not None and econ["payback_years"] < 6.0
    assert opt_c["sensitivity"]["decision_confidence"] in ("HIGH", "MEDIUM")
    assert res["recommended_option"] == "NEW_STATION"
