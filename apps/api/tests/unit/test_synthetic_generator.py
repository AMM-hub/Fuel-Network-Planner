"""Unit tests for deterministic synthetic demo generation."""
from __future__ import annotations

import math
from collections import defaultdict

from fuelnet.domain.synthetic import FLEET_SPECS, GENERATOR_VERSION, build_synthetic_dataset


def test_seed_reproducibility_matches_hashes_and_rows():
    s1, h1, m1 = build_synthetic_dataset(seed=42017, start="2026-01-05", days=3, stations_count=24)
    s2, h2, m2 = build_synthetic_dataset(seed=42017, start="2026-01-05", days=3, stations_count=24)
    assert m1["generator_version"] == GENERATOR_VERSION
    assert m1["config_hash"] == m2["config_hash"]
    assert m1["dataset_hash"] == m2["dataset_hash"]
    assert [x.id for x in s1] == [x.id for x in s2]
    assert h1 == h2


def test_different_seed_changes_dataset_hash():
    _, _, m1 = build_synthetic_dataset(seed=42017, days=2)
    _, _, m2 = build_synthetic_dataset(seed=99999, days=2)
    assert m1["dataset_hash"] != m2["dataset_hash"]


def test_full_90_day_completeness_and_mass_balance():
    stations, hourly, manifest = build_synthetic_dataset(seed=42017, start="2026-01-05", days=90, stations_count=24)
    assert len(stations) == 24
    assert len(hourly) == 24 * 90 * 24 * 3 == 155_520
    assert manifest["hourly_grade_rows"] == 155_520
    assert {s.cluster_code for s in stations} == {
        "OVERLOADED_HIGHWAY_HUB",
        "UNDERSERVED_NEW_GROWTH_ZONE",
        "LOW_DEMAND_QUIET_AREA",
    }
    assert all(row["synthetic"] is True for row in hourly)

    caps = {s.station_code: s.tank_capacities_l for s in stations}
    for row in hourly:
        assert row["arrivals_vehicles"] >= 0
        assert row["served_vehicles"] >= 0
        assert row["liters_sold"] >= 0
        assert row["stock_open_l"] >= 0
        assert row["delivery_liters"] >= 0
        assert row["stock_close_l"] >= 0
        expected_close = row["stock_open_l"] + row["delivery_liters"] - row["liters_sold"]
        assert math.isclose(row["stock_close_l"], expected_close, abs_tol=0.05)
        assert row["stock_close_l"] <= caps[row["station_code"]][row["fuel_grade"]] * 0.90 + 0.05


def test_overloaded_hub_peaks_higher_than_quiet_area():
    stations, hourly, _ = build_synthetic_dataset(seed=42017, start="2026-01-05", days=14, stations_count=24)
    cluster_by_code = {s.station_code: s.cluster_code for s in stations}
    sums: dict[str, float] = defaultdict(float)
    for row in hourly:
        sums[cluster_by_code[row["station_code"]]] += row["arrivals_vehicles"]
    assert sums["OVERLOADED_HIGHWAY_HUB"] > sums["UNDERSERVED_NEW_GROWTH_ZONE"] > sums["LOW_DEMAND_QUIET_AREA"]


def test_fleet_specs_match_ad004():
    assert 4 <= len(FLEET_SPECS) <= 5
    for v in FLEET_SPECS:
        total_cap = sum(cap for _, cap, _ in v["compartments"])
        assert 20_000 <= total_cap <= 36_000
        assert 3 <= len(v["compartments"]) <= 4
        assert 2 <= v["max_trips_per_shift"] <= 3
        assert v["shift_end"] > v["shift_start"]
