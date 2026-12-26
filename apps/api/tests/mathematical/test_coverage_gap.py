"""Mathematical tests for the Coverage Gap Index service."""
from __future__ import annotations

import numpy as np
import pytest

from fuelnet.services.coverage import CoverageParams, classify_cell, compute_coverage_gap


def test_classification_distinguishes_high_vs_low_demand_uncovered():
    p = CoverageParams()
    assert classify_cell(0.90, 0.25, p) == "HIGH_DEMAND_UNDERSERVED"
    assert classify_cell(0.15, 0.20, p) == "LOW_DEMAND"
    assert classify_cell(0.85, 0.65, p) == "WELL_SERVED"
    assert classify_cell(0.50, 0.30, p) == "INVESTIGATE"


def test_coverage_bounds_and_zero_cutoff():
    pop = np.array([100.0, 500.0, 2000.0, 5000.0])
    road = np.array([0.2, 0.6, 1.4, 3.0])
    servers = np.array([8.0, 6.0])
    # Cell 0 far away (>10m cutoff), cell 3 right next to station 0
    t_mat = np.array([
        [25.0, 8.0, 4.0, 0.5],
        [30.0, 15.0, 6.0, 2.0],
    ])
    res = compute_coverage_gap(pop, road, servers, t_mat)
    assert np.all((res.demand_index >= 0.0) & (res.demand_index <= 1.0))
    assert np.all((res.coverage_index >= 0.0) & (res.coverage_index <= 1.0))
    assert np.all((res.coverage_gap_index >= 0.0) & (res.coverage_gap_index <= 100.0))
    assert res.coverage_index[0] == 0.0
    assert res.coverage_index[3] > res.coverage_index[1] > res.coverage_index[0]
    assert res.classifications[0] == "LOW_DEMAND"
    assert res.classifications[3] == "WELL_SERVED"


def test_invalid_weights_raise():
    with pytest.raises(ValueError):
        compute_coverage_gap(
            np.array([1.0, 2.0]),
            np.array([1.0, 2.0]),
            np.array([6.0]),
            np.array([[1.0, 2.0]]),
            params=CoverageParams(population_weight=0.5, road_weight=0.2),
        )


def test_sensitivity_to_congestion_decay():
    pop = np.array([100.0, 1000.0, 5000.0])
    road = np.array([0.5, 1.5, 3.0])
    servers = np.array([8.0])
    t_mat = np.array([[6.0, 6.0, 6.0]])
    fast = compute_coverage_gap(pop, road, servers, t_mat, params=CoverageParams(travel_time_half_decay_minutes=3.0))
    slow = compute_coverage_gap(pop, road, servers, t_mat, params=CoverageParams(travel_time_half_decay_minutes=9.0))
    assert np.all(slow.coverage_index > fast.coverage_index)
