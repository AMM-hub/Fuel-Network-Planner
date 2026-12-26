"""Spatial Coverage Gap Index (CGI) service — Section 4.2."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

MODEL_VERSION = "coverage-1.0.0"


@dataclass(frozen=True)
class CoverageParams:
    population_weight: float = 0.65
    road_weight: float = 0.35
    urban_congestion_multiplier: float = 1.6
    local_access_speed_kph: float = 25.0
    travel_time_half_decay_minutes: float = 5.0
    catchment_cutoff_minutes: float = 10.0
    reference_capacity_servers: float = 10.0
    single_station_cap: float = 0.75
    high_demand_threshold: float = 0.70
    low_demand_threshold: float = 0.30
    low_coverage_threshold: float = 0.40

    def validate(self) -> None:
        if self.population_weight < 0.0 or self.road_weight < 0.0:
            raise ValueError("population_weight and road_weight must be >= 0")
        if abs((self.population_weight + self.road_weight) - 1.0) > 1e-6:
            raise ValueError("population_weight + road_weight must equal 1.0")
        if self.travel_time_half_decay_minutes <= 0.0:
            raise ValueError("travel_time_half_decay_minutes must be > 0")
        if self.catchment_cutoff_minutes <= 0.0:
            raise ValueError("catchment_cutoff_minutes must be > 0")
        if self.urban_congestion_multiplier <= 0.0:
            raise ValueError("urban_congestion_multiplier must be > 0")
        if self.local_access_speed_kph <= 0.0:
            raise ValueError("local_access_speed_kph must be > 0")
        if self.reference_capacity_servers <= 0.0:
            raise ValueError("reference_capacity_servers must be > 0")
        if not (0.0 < self.single_station_cap <= 1.0):
            raise ValueError("single_station_cap must be in (0, 1]")

    @property
    def beta(self) -> float:
        return math.log(2.0) / self.travel_time_half_decay_minutes


@dataclass(frozen=True)
class CoverageResult:
    population_rank: np.ndarray
    road_rank: np.ndarray
    demand_index: np.ndarray
    coverage_index: np.ndarray
    coverage_gap_index: np.ndarray
    nearest_station_minutes: np.ndarray
    classifications: list[str]
    counts: dict[str, int]


def percentile_ranks(values: np.ndarray) -> np.ndarray:
    """Average-tie percentile ranks mapped cleanly onto [0, 1]."""
    arr = np.asarray(values, dtype=np.float64)
    n = arr.size
    if n == 0:
        return np.empty(0, dtype=np.float64)
    if n == 1:
        return np.array([0.5], dtype=np.float64)
    order = np.argsort(arr, kind="mergesort")
    sorted_vals = arr[order]
    ranks = np.empty(n, dtype=np.float64)
    i = 0
    while i < n:
        j = i
        while j + 1 < n and sorted_vals[j + 1] == sorted_vals[i]:
            j += 1
        avg_rank = ((i + j) / 2.0) / (n - 1)
        ranks[order[i : j + 1]] = avg_rank
        i = j + 1
    return np.clip(ranks, 0.0, 1.0)


def classify_cell(
    demand_index: float,
    coverage_index: float,
    params: CoverageParams = CoverageParams(),
) -> str:
    """Classify a single spatial cell from its demand and coverage indices."""
    if demand_index < params.low_demand_threshold:
        return "LOW_DEMAND"
    if demand_index >= params.high_demand_threshold and coverage_index <= params.low_coverage_threshold:
        return "HIGH_DEMAND_UNDERSERVED"
    if demand_index >= params.high_demand_threshold and coverage_index > params.low_coverage_threshold:
        return "WELL_SERVED"
    return "INVESTIGATE"


def compute_coverage_gap(
    population_density: np.ndarray,
    road_exposure_index: np.ndarray,
    station_effective_servers: np.ndarray,
    travel_time_station_to_cell_min: np.ndarray,
    grade_hours_factor: np.ndarray | None = None,
    params: CoverageParams = CoverageParams(),
) -> CoverageResult:
    """Compute vectorized Coverage Gap Index for all spatial demand cells.

    Args:
        population_density: (n_cells,) population density (people/km^2).
        road_exposure_index: (n_cells,) weighted road length per km^2.
        station_effective_servers: (n_stations,) effective pump bays K_j.
        travel_time_station_to_cell_min: (n_stations, n_cells) network travel times t_gj (minutes).
        grade_hours_factor: optional (n_stations, n_cells) factor G_jg in [0, 1].
        params: CoverageParams configuration.
    """
    params.validate()
    pop = np.asarray(population_density, dtype=np.float64)
    road = np.asarray(road_exposure_index, dtype=np.float64)
    servers = np.asarray(station_effective_servers, dtype=np.float64)
    t_mat = np.asarray(travel_time_station_to_cell_min, dtype=np.float64)

    n_cells = pop.size
    p_rank = percentile_ranks(pop)
    r_rank = percentile_ranks(road)
    d_g = np.clip(params.population_weight * p_rank + params.road_weight * r_rank, 0.0, 1.0)

    if servers.size == 0 or n_cells == 0:
        c_g = np.zeros(n_cells, dtype=np.float64)
        nearest = np.full(n_cells, np.inf, dtype=np.float64)
    else:
        g_factor = (
            np.ones_like(t_mat, dtype=np.float64)
            if grade_hours_factor is None
            else np.clip(np.asarray(grade_hours_factor, dtype=np.float64), 0.0, 1.0)
        )
        cap_factor = np.minimum(1.0, np.maximum(0.0, servers) / params.reference_capacity_servers)[:, None]
        raw_a = cap_factor * np.exp(-params.beta * np.maximum(0.0, t_mat)) * g_factor
        a_jg = np.where(t_mat <= params.catchment_cutoff_minutes, np.minimum(params.single_station_cap, raw_a), 0.0)
        a_jg = np.clip(a_jg, 0.0, 1.0)
        c_g = np.clip(1.0 - np.prod(1.0 - a_jg, axis=0), 0.0, 1.0)
        nearest = np.min(t_mat, axis=0)

    cgi = np.clip(100.0 * d_g * (1.0 - c_g), 0.0, 100.0)
    classes = [classify_cell(float(d), float(c), params) for d, c in zip(d_g, c_g)]
    counts = {
        "HIGH_DEMAND_UNDERSERVED": 0,
        "WELL_SERVED": 0,
        "INVESTIGATE": 0,
        "LOW_DEMAND": 0,
    }
    for cls in classes:
        counts[cls] = counts.get(cls, 0) + 1

    return CoverageResult(
        population_rank=p_rank,
        road_rank=r_rank,
        demand_index=d_g,
        coverage_index=c_g,
        coverage_gap_index=cgi,
        nearest_station_minutes=nearest,
        classifications=classes,
        counts=counts,
    )
