"""Mathematical tests for the Huff Gravity Model with outside option (AD-002)."""
from __future__ import annotations

import math

import numpy as np

from fuelnet.services.gravity import (
    HuffParams,
    calibrate_cell_potential_weekly_l,
    evaluate_huff_intervention,
    run_huff_sensitivity,
)


def test_huff_volume_conservation_exact():
    m_i = np.array([100_000.0, 80_000.0, 50_000.0, 30_000.0])
    base_t = np.array([
        [2.0, 6.0, 10.0, 14.0],
        [8.0, 3.0, 7.0, 12.0],
    ])
    base_attr = np.array([8.0, 6.0])
    cand_t = np.array([4.0, 4.0, 2.0, 3.0])
    res = evaluate_huff_intervention(
        m_i, base_t, base_attr, candidate_t_vec=cand_t, candidate_attractiveness=7.0,
        params=HuffParams(outside_option_attractiveness=0.8),
    )
    assert res.conservation_check == "PASS"
    assert res.conservation_error_rel < 1e-9
    assert math.isclose(
        res.candidate_weekly_volume_l,
        res.cannibalized_weekly_volume_l + res.net_new_weekly_volume_l,
        rel_tol=1e-9,
    )
    assert res.net_new_weekly_volume_l > 0.0
    assert res.cannibalized_weekly_volume_l > 0.0


def test_removing_outside_option_eliminates_net_new_demand():
    m_i = np.array([100_000.0, 60_000.0, 40_000.0])
    base_t = np.array([[2.0, 5.0, 9.0], [7.0, 3.0, 6.0]])
    base_attr = np.array([6.0, 6.0])
    cand_t = np.array([3.0, 2.0, 1.5])
    res = evaluate_huff_intervention(
        m_i, base_t, base_attr, candidate_t_vec=cand_t, candidate_attractiveness=8.0,
        params=HuffParams(outside_option_attractiveness=0.0),
    )
    assert res.conservation_check == "PASS"
    assert math.isclose(res.net_new_weekly_volume_l, 0.0, abs_tol=1e-9)
    assert math.isclose(res.cannibalized_weekly_volume_l, res.candidate_weekly_volume_l, rel_tol=1e-9)


def test_calibration_and_sensitivity_reproducibility():
    d_idx = np.array([0.9, 0.6, 0.3])
    base_t = np.array([[3.0, 5.0, 8.0], [9.0, 4.0, 2.0]])
    base_attr = np.array([6.0, 5.0])
    total_w = 500_000.0
    params = HuffParams(outside_option_attractiveness=0.65)
    m_i = calibrate_cell_potential_weekly_l(d_idx, base_t, base_attr, total_w, params)
    res = evaluate_huff_intervention(m_i, base_t, base_attr, params=params)
    assert math.isclose(res.baseline_network_weekly_volume_l, total_w, rel_tol=1e-9)

    sens1 = run_huff_sensitivity(d_idx, base_t, base_attr, total_w, np.array([2.0, 3.0, 4.0]), 7.0, params)
    sens2 = run_huff_sensitivity(d_idx, base_t, base_attr, total_w, np.array([2.0, 3.0, 4.0]), 7.0, params)
    assert sens1 == sens2
    assert sens1["net_new_weekly_min_l"] <= sens1["net_new_weekly_base_l"] <= sens1["net_new_weekly_max_l"]
    assert sens1["decision_confidence"] in ("HIGH", "MEDIUM", "LOW")
