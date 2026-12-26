"""Mathematical tests for inventory forecasting (Section 4.6) and economics (AD-003)."""
from __future__ import annotations

import math
from datetime import datetime
from zoneinfo import ZoneInfo

from fuelnet.services.economics import (
    DEFAULT_CONTRIBUTION_MARGIN_BHD_PER_L,
    DEFAULT_OPTION_COSTS,
    EconomicsInputs,
    compute_break_even_weekly_liters,
    evaluate_investment_economics,
)
from fuelnet.services.forecasting import classify_tts, forecast_station_grade_inventory

TZ = ZoneInfo("Asia/Bahrain")


def test_tts_boundary_classifications():
    assert classify_tts(10_000.0, 12_000.0, 200.0) == (0.0, "CRITICAL")
    assert classify_tts(14_000.0, 12_000.0, 200.0) == (10.0, "CRITICAL")
    assert classify_tts(14_400.0, 12_000.0, 200.0) == (12.0, "SCHEDULE_SOON")
    assert classify_tts(16_800.0, 12_000.0, 200.0) == (24.0, "SCHEDULE_SOON")
    assert classify_tts(17_000.0, 12_000.0, 200.0) == (25.0, "HEALTHY")
    assert classify_tts(10_000.0, 5_000.0, 0.0) == (None, "NOT_APPLICABLE")


def test_inventory_forecast_bounds_and_ullage():
    cohort = {(wk, h): 250.0 for wk in (False, True) for h in range(24)}
    res = forecast_station_grade_inventory(
        station_code="SYN-001",
        grade="91",
        current_stock_l=18_000.0,
        as_of_dt=datetime(2026, 4, 4, 23, 0, tzinfo=TZ),
        tank_capacity_l=70_000.0,
        safe_fill_ratio=0.90,
        safety_stock_ratio=0.20,
        hourly_cohort_burn=cohort,
        daily_burn_totals=[5800.0, 6100.0, 6000.0],
        horizon_hours=36,
        arrival_lead_hours=8,
    )
    assert res.safe_fill_capacity_l == 63_000.0
    assert res.alert_status == "SCHEDULE_SOON"  # (18000 - 14000) / 250 = 16h
    assert math.isclose(res.time_to_safety_stock_hours, 16.0, rel_tol=1e-6)
    for pt in res.forecast_series:
        assert 0.0 <= pt["projected_stock_l"] <= 63_000.0
    assert res.recommended_delivery_l <= res.projected_ullage_at_arrival_l


def test_economics_npv_and_payback_exact():
    # 100,000 L/wk * 52 = 5,200,000 L/yr; margin 0.025 -> gross 130,000; opex+maint = 30,000 -> NCF = 100,000/yr
    inputs = EconomicsInputs(
        capex_bhd=500_000.0,
        annual_opex_bhd=20_000.0,
        annual_maintenance_bhd=10_000.0,
        contribution_margin_bhd_per_l=0.025,
        discount_rate=0.10,
        horizon_years=10,
    )
    res = evaluate_investment_economics(100_000.0, inputs)
    expected_npv = sum(100_000.0 / (1.10 ** t) for t in range(1, 11)) - 500_000.0
    assert res.estimate is True
    assert math.isclose(res.annual_net_cash_flow_bhd, 100_000.0, rel_tol=1e-9)
    assert math.isclose(res.npv_bhd, expected_npv, rel_tol=1e-4)
    assert math.isclose(res.payback_years, 5.0, rel_tol=1e-6)
    assert math.isclose(res.roi_pct, 100.0, rel_tol=1e-6)

    # Zero volume -> negative NCF -> payback is None
    zero_res = evaluate_investment_economics(0.0, inputs)
    assert zero_res.payback_years is None
    assert zero_res.npv_bhd < 0.0

    # Break-even weekly litres yields NPV ~= 0 within rounding tolerance
    be = compute_break_even_weekly_liters(inputs)
    assert be is not None
    be_res = evaluate_investment_economics(be, inputs)
    assert abs(be_res.npv_bhd) < 25.0


def test_default_new_station_break_even_is_realistic():
    cap, opex, maint = DEFAULT_OPTION_COSTS["NEW_STATION"]
    inputs = EconomicsInputs(cap, opex, maint, DEFAULT_CONTRIBUTION_MARGIN_BHD_PER_L, 0.08, 10)
    be = compute_break_even_weekly_liters(inputs)
    assert be is not None
    # Modular leased-land Bahrain benchmark + blended forecourt margin -> ~45,150 L/wk
    assert 40_000.0 <= be <= 50_000.0
    assert math.isclose(DEFAULT_CONTRIBUTION_MARGIN_BHD_PER_L, 0.045, rel_tol=1e-9)
