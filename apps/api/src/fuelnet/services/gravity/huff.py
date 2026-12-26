"""Huff Gravity Model with configurable synthetic outside option (Section 4.3, AD-002)."""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

MODEL_VERSION = "huff-1.0.0"
CONSERVATION_REL_TOL = 1e-6


@dataclass(frozen=True)
class HuffParams:
    alpha: float = 1.0
    travel_time_half_decay_minutes: float = 5.0
    urban_congestion_multiplier: float = 1.6
    local_access_speed_kph: float = 25.0
    outside_option_attractiveness: float = 0.65

    def validate(self) -> None:
        if self.alpha <= 0.0:
            raise ValueError("alpha must be > 0")
        if self.travel_time_half_decay_minutes <= 0.0:
            raise ValueError("travel_time_half_decay_minutes must be > 0")
        if self.urban_congestion_multiplier <= 0.0:
            raise ValueError("urban_congestion_multiplier must be > 0")
        if self.local_access_speed_kph <= 0.0:
            raise ValueError("local_access_speed_kph must be > 0")
        if self.outside_option_attractiveness < 0.0:
            raise ValueError("outside_option_attractiveness must be >= 0")

    @property
    def beta(self) -> float:
        return math.log(2.0) / self.travel_time_half_decay_minutes


@dataclass(frozen=True)
class HuffInterventionResult:
    candidate_weekly_volume_l: float
    cannibalized_weekly_volume_l: float
    net_new_weekly_volume_l: float
    baseline_network_weekly_volume_l: float
    post_network_weekly_volume_l: float
    outside_option_share_before: float
    outside_option_share_after: float
    conservation_error_l: float
    conservation_error_rel: float
    conservation_check: str  # PASS | FAIL
    incumbent_volume_deltas_l: np.ndarray  # (n_stations,) negative means cannibalized
    incumbent_volume_before_l: np.ndarray
    incumbent_volume_after_l: np.ndarray


def station_attractiveness(
    effective_servers: float,
    grade_count: int = 3,
    open_hours_per_day: float = 20.0,
) -> float:
    """Compute positive station attractiveness score from capacity, grades, and hours."""
    if effective_servers <= 0:
        return 0.01
    grade_factor = max(0.5, min(1.0, grade_count / 3.0))
    hours_factor = max(0.3, min(1.0, open_hours_per_day / 24.0))
    return float(effective_servers) * grade_factor * hours_factor


def _utilities(attractiveness: np.ndarray, t_mat: np.ndarray, params: HuffParams) -> np.ndarray:
    a = np.maximum(0.0, np.asarray(attractiveness, dtype=np.float64))[:, None]
    t = np.maximum(0.0, np.asarray(t_mat, dtype=np.float64))
    return np.power(a, params.alpha) * np.exp(-params.beta * t)


def calibrate_cell_potential_weekly_l(
    demand_indices: np.ndarray,
    baseline_t_mat: np.ndarray,
    baseline_attractiveness: np.ndarray,
    total_network_weekly_l: float,
    params: HuffParams = HuffParams(),
) -> np.ndarray:
    """Calibrate per-cell weekly market potential M_i so captured network demand matches baseline.

    Ensures sum_i M_i * (1 - P0_i0) == total_network_weekly_l (when > 0).
    """
    params.validate()
    d_idx = np.maximum(0.05, np.asarray(demand_indices, dtype=np.float64))
    w0 = _utilities(baseline_attractiveness, baseline_t_mat, params)
    denom = float(params.outside_option_attractiveness) + np.sum(w0, axis=0)
    captured_share = np.where(denom > 0.0, np.sum(w0, axis=0) / denom, 0.0)
    raw_captured = float(np.sum(d_idx * captured_share))
    if raw_captured <= 0.0:
        return np.zeros_like(d_idx)
    scale = float(total_network_weekly_l) / raw_captured
    return d_idx * scale


def evaluate_huff_intervention(
    cell_potential_weekly_l: np.ndarray,
    baseline_t_mat: np.ndarray,
    baseline_attractiveness: np.ndarray,
    candidate_t_vec: np.ndarray | None = None,
    candidate_attractiveness: float | None = None,
    modified_incumbent_attractiveness: np.ndarray | None = None,
    params: HuffParams = HuffParams(),
) -> HuffInterventionResult:
    """Evaluate baseline vs post-intervention demand split with outside option (AD-002).

    Supports:
      - Adding a new station (`candidate_t_vec` + `candidate_attractiveness`)
      - Modifying incumbent attractiveness (e.g. Option B site expansion)

    Mandatory conservation invariant for new-station addition:
      V_new == V_cannibalized + V_net_new  (relative error <= 1e-6)
    """
    params.validate()
    m_i = np.maximum(0.0, np.asarray(cell_potential_weekly_l, dtype=np.float64))
    w0 = _utilities(baseline_attractiveness, baseline_t_mat, params)
    w_out = float(params.outside_option_attractiveness)

    denom0 = w_out + np.sum(w0, axis=0)
    p0_stations = np.where(denom0 > 0.0, w0 / denom0, 0.0)
    p0_out = np.where(denom0 > 0.0, w_out / denom0, 1.0)

    a1 = (
        np.asarray(baseline_attractiveness, dtype=np.float64)
        if modified_incumbent_attractiveness is None
        else np.asarray(modified_incumbent_attractiveness, dtype=np.float64)
    )
    w1_inc = _utilities(a1, baseline_t_mat, params)

    has_candidate = candidate_t_vec is not None and candidate_attractiveness is not None
    if has_candidate:
        w1_cand = (max(0.0, float(candidate_attractiveness)) ** params.alpha) * np.exp(
            -params.beta * np.maximum(0.0, np.asarray(candidate_t_vec, dtype=np.float64))
        )
        denom1 = w_out + np.sum(w1_inc, axis=0) + w1_cand
        p1_inc = np.where(denom1 > 0.0, w1_inc / denom1, 0.0)
        p1_cand = np.where(denom1 > 0.0, w1_cand / denom1, 0.0)
        p1_out = np.where(denom1 > 0.0, w_out / denom1, 1.0)
        v_cand = float(np.sum(m_i * p1_cand))
        v_cannib = float(np.sum(m_i * np.sum(p0_stations - p1_inc, axis=0)))
        v_net_new = float(np.sum(m_i * (p0_out - p1_out)))
        target_vol = v_cand
    else:
        denom1 = w_out + np.sum(w1_inc, axis=0)
        p1_inc = np.where(denom1 > 0.0, w1_inc / denom1, 0.0)
        p1_out = np.where(denom1 > 0.0, w_out / denom1, 1.0)
        v_cand = 0.0
        v_net_new = float(np.sum(m_i * (p0_out - p1_out)))
        # For incumbent expansion, track volume diverted away from other incumbents as negative deltas.
        inc_deltas_tmp = np.sum((p1_inc - p0_stations) * m_i[None, :], axis=1)
        v_cannib = float(-np.sum(inc_deltas_tmp[inc_deltas_tmp < 0.0]))
        target_vol = v_net_new + v_cannib if modified_incumbent_attractiveness is not None else 0.0

    inc_before = np.sum(p0_stations * m_i[None, :], axis=1)
    inc_after = np.sum(p1_inc * m_i[None, :], axis=1)
    inc_deltas = inc_after - inc_before

    total_market = float(np.sum(m_i))
    out_before_share = float(np.sum(m_i * p0_out) / total_market) if total_market > 0 else 0.0
    out_after_share = float(np.sum(m_i * p1_out) / total_market) if total_market > 0 else 0.0

    if has_candidate:
        err_l = abs(v_cand - (v_cannib + v_net_new))
        err_rel = err_l / max(1.0, abs(v_cand))
        check = "PASS" if err_rel <= CONSERVATION_REL_TOL else "FAIL"
    else:
        err_l = abs(float(np.sum(inc_deltas)) - v_net_new)
        err_rel = err_l / max(1.0, abs(v_net_new), abs(float(np.sum(inc_before))))
        check = "PASS" if err_rel <= CONSERVATION_REL_TOL else "FAIL"

    return HuffInterventionResult(
        candidate_weekly_volume_l=v_cand,
        cannibalized_weekly_volume_l=v_cannib,
        net_new_weekly_volume_l=v_net_new,
        baseline_network_weekly_volume_l=float(np.sum(inc_before)),
        post_network_weekly_volume_l=float(np.sum(inc_after)) + v_cand,
        outside_option_share_before=out_before_share,
        outside_option_share_after=out_after_share,
        conservation_error_l=err_l,
        conservation_error_rel=err_rel,
        conservation_check=check,
        incumbent_volume_deltas_l=inc_deltas,
        incumbent_volume_before_l=inc_before,
        incumbent_volume_after_l=inc_after,
    )


def run_huff_sensitivity(
    demand_indices: np.ndarray,
    baseline_t_mat: np.ndarray,
    baseline_attractiveness: np.ndarray,
    total_network_weekly_l: float,
    candidate_t_vec: np.ndarray,
    candidate_attractiveness: float,
    base_params: HuffParams = HuffParams(),
) -> dict[str, Any]:
    """Sweep outside option, travel-time half-decay, and alpha for confidence assessment."""
    scenarios: list[tuple[str, HuffParams]] = [
        ("base", base_params),
        ("outside_low", replace(base_params, outside_option_attractiveness=max(0.05, base_params.outside_option_attractiveness * 0.6))),
        ("outside_high", replace(base_params, outside_option_attractiveness=max(0.10, base_params.outside_option_attractiveness * 1.4))),
        ("decay_fast", replace(base_params, travel_time_half_decay_minutes=max(2.0, base_params.travel_time_half_decay_minutes * 0.7))),
        ("decay_slow", replace(base_params, travel_time_half_decay_minutes=base_params.travel_time_half_decay_minutes * 1.3)),
        ("alpha_low", replace(base_params, alpha=max(0.5, base_params.alpha * 0.7))),
        ("alpha_high", replace(base_params, alpha=base_params.alpha * 1.3)),
    ]
    rows: list[dict[str, Any]] = []
    net_new_vals: list[float] = []
    for name, p in scenarios:
        m_i = calibrate_cell_potential_weekly_l(demand_indices, baseline_t_mat, baseline_attractiveness, total_network_weekly_l, p)
        res = evaluate_huff_intervention(
            m_i,
            baseline_t_mat,
            baseline_attractiveness,
            candidate_t_vec=candidate_t_vec,
            candidate_attractiveness=candidate_attractiveness,
            params=p,
        )
        net_new_vals.append(res.net_new_weekly_volume_l)
        rows.append(
            {
                "case": name,
                "alpha": round(p.alpha, 3),
                "half_decay_min": round(p.travel_time_half_decay_minutes, 2),
                "outside_option_attractiveness": round(p.outside_option_attractiveness, 3),
                "candidate_weekly_volume_l": round(res.candidate_weekly_volume_l, 1),
                "cannibalized_weekly_volume_l": round(res.cannibalized_weekly_volume_l, 1),
                "net_new_weekly_volume_l": round(res.net_new_weekly_volume_l, 1),
                "net_new_share_pct": round(
                    (res.net_new_weekly_volume_l / res.candidate_weekly_volume_l * 100.0)
                    if res.candidate_weekly_volume_l > 0
                    else 0.0,
                    1,
                ),
            }
        )

    base_val = net_new_vals[0]
    lo, hi = min(net_new_vals), max(net_new_vals)
    spread = (hi - lo) / max(1.0, abs(base_val))
    if spread <= 0.45:
        confidence = "HIGH"
    elif spread <= 0.85:
        confidence = "MEDIUM"
    else:
        confidence = "LOW"

    return {
        "decision_confidence": confidence,
        "net_new_weekly_min_l": round(lo, 1),
        "net_new_weekly_base_l": round(base_val, 1),
        "net_new_weekly_max_l": round(hi, 1),
        "relative_spread": round(spread, 3),
        "cases": rows,
    }
