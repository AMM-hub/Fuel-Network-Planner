"""Low-Sales Reality Check & 3-Option Expand-vs-Build Advisor (Sections 4.4–4.5, Adjustment #4)."""
from __future__ import annotations

from dataclasses import asdict
from typing import Any

import numpy as np

from fuelnet.services.coverage.coverage import CoverageParams, percentile_ranks
from fuelnet.services.economics.economics import (
    COST_ASSUMPTION_NOTES,
    DEFAULT_CONTRIBUTION_MARGIN_BHD_PER_L,
    DEFAULT_MARGIN_BREAKDOWN_BHD_PER_L,
    DEFAULT_OPTION_COSTS,
    EconomicsInputs,
    evaluate_investment_economics,
)
from fuelnet.services.gravity.huff import (
    HuffParams,
    calibrate_cell_potential_weekly_l,
    evaluate_huff_intervention,
    run_huff_sensitivity,
    station_attractiveness,
)
from fuelnet.services.queueing import PoolSpec, evaluate_station_pools

MODEL_VERSION = "advisor-1.0.0"


def evaluate_reality_check(
    stations: list[dict[str, Any]],
    params: CoverageParams = CoverageParams(),
    station_low_demand_threshold: float = 0.40,
) -> list[dict[str, Any]]:
    """Run deterministic Low-Sales Reality Check across all stations.

    Each input dict provides: station_code, name, cluster, weekly_liters_sold,
    demand_index, coverage_index, peak_utilization, peak_queue_state, peak_wait_min.
    """
    if not stations:
        return []
    sales_ranks = percentile_ranks(np.array([float(s["weekly_liters_sold"]) for s in stations], dtype=np.float64))
    out: list[dict[str, Any]] = []
    for st, s_rank in zip(stations, sales_ranks):
        d = float(st["demand_index"])
        c = float(st["coverage_index"])
        rho = float(st["peak_utilization"]) if st["peak_utilization"] is not None else 0.0
        is_low_sales = float(s_rank) <= 0.35

        if rho > 0.85 or st.get("peak_queue_state") == "UNSTABLE":
            diagnosis = "CAPACITY_PRESSURE"
            action = "Compare Operational Fix and Expansion"
            rationale = f"Peak utilization reaches {rho*100:.1f}% ({st.get('peak_queue_state')})."
        elif is_low_sales and d < station_low_demand_threshold:
            diagnosis = "LOW_DEMAND"
            action = "Do Not Invest"
            rationale = f"Low sales align with low demand potential (D={d:.2f} < {station_low_demand_threshold:.2f})."
        elif is_low_sales and d >= params.high_demand_threshold and c <= params.low_coverage_threshold:
            diagnosis = "UNDER_CAPTURED"
            action = "Investigate Access"
            rationale = f"Low sales despite high demand (D={d:.2f}) and weak accessibility (C={c:.2f})."
        elif is_low_sales and d >= params.high_demand_threshold and c > params.low_coverage_threshold:
            diagnosis = "INCONCLUSIVE"
            action = "Investigate Competition/Data"
            rationale = f"Low sales despite high demand (D={d:.2f}) and strong access (C={c:.2f})."
        else:
            diagnosis = "BALANCED"
            action = "Monitor"
            rationale = "Sales and queue pressure sit within normal operating bands."

        out.append(
            {
                **st,
                "sales_percentile": round(float(s_rank), 3),
                "diagnosis": diagnosis,
                "recommended_action": action,
                "rationale": rationale,
            }
        )
    return out


def _evaluate_profile_queues(
    pools: list[PoolSpec],
    hourly_arrivals_by_grade: list[dict[str, float]],
) -> dict[str, Any]:
    """Evaluate 24-hour weekday arrivals through Phase 1 M/M/c shared-pool evaluator."""
    unstable_hours = 0
    red_hours = 0
    worst_util = -1.0
    worst_hour = 0
    worst_wait: float | None = None
    worst_state = "IDLE"
    finite_peak_waits: list[float] = []

    for h, arr in enumerate(hourly_arrivals_by_grade):
        summ = evaluate_station_pools(pools, arr, active_grade_filter="ALL")
        if summ.queue_state == "UNSTABLE":
            unstable_hours += 1
        if summ.status == "RED":
            red_hours += 1
        u = summ.utilization if summ.utilization is not None else -1.0
        if u > worst_util:
            worst_util = u
            worst_hour = h
            worst_wait = summ.wait_time_minutes
            worst_state = summ.queue_state
        if h in (7, 8, 16, 17, 18) and summ.wait_time_minutes is not None:
            finite_peak_waits.append(summ.wait_time_minutes)

    return {
        "peak_hour_local": worst_hour,
        "peak_utilization": round(max(0.0, worst_util), 5),
        "peak_utilization_pct": round(max(0.0, worst_util) * 100.0, 2),
        "peak_queue_state": worst_state,
        "peak_wait_min": round(worst_wait, 3) if worst_wait is not None else None,
        "avg_commuter_finite_wait_min": round(float(np.mean(finite_peak_waits)), 3) if finite_peak_waits else None,
        "unstable_hours_per_day": unstable_hours,
        "red_hours_per_day": red_hours,
    }


def _queue_relief_efficiency(before: dict[str, Any], after: dict[str, Any], capex_bhd: float) -> dict[str, Any]:
    util_drop_pct = round(before["peak_utilization_pct"] - after["peak_utilization_pct"], 2)
    unstable_eliminated = int(before["unstable_hours_per_day"] - after["unstable_hours_per_day"])
    red_eliminated = int(before["red_hours_per_day"] - after["red_hours_per_day"])
    wait_reduced: float | None = None
    if before["peak_wait_min"] is not None and after["peak_wait_min"] is not None:
        wait_reduced = round(before["peak_wait_min"] - after["peak_wait_min"], 3)
    elif before["avg_commuter_finite_wait_min"] is not None and after["avg_commuter_finite_wait_min"] is not None:
        wait_reduced = round(before["avg_commuter_finite_wait_min"] - after["avg_commuter_finite_wait_min"], 3)

    per_100k = (capex_bhd / 100_000.0) if capex_bhd > 0 else 0.0
    return {
        "peak_util_drop_pct": util_drop_pct,
        "peak_wait_min_reduced": wait_reduced,
        "unstable_hours_eliminated": unstable_eliminated,
        "red_hours_eliminated": red_eliminated,
        "util_drop_pct_per_100k_bhd": round(util_drop_pct / per_100k, 2) if per_100k > 0 else None,
        "wait_min_reduced_per_100k_bhd": round(wait_reduced / per_100k, 2) if (per_100k > 0 and wait_reduced is not None) else None,
    }


def _meets_service_target(q: dict[str, Any], max_util: float, max_wait_min: float) -> bool:
    return (
        q["peak_queue_state"] != "UNSTABLE"
        and q["unstable_hours_per_day"] == 0
        and q["peak_utilization"] <= max_util
        and q["peak_wait_min"] is not None
        and q["peak_wait_min"] <= max_wait_min
    )


def _format_wait_label(q: dict[str, Any]) -> str:
    if q["peak_queue_state"] == "UNSTABLE" or q["peak_wait_min"] is None:
        return "unstable"
    return f"{q['peak_wait_min']:.1f} min"


def compare_three_options(
    target_idx: int,
    station_records: list[dict[str, Any]],
    demand_indices: np.ndarray,
    baseline_t_mat: np.ndarray,
    candidate_t_vec: np.ndarray,
    candidate_site_meta: dict[str, Any],
    huff_params: HuffParams,
    service_time_reduction_pct: float = 15.0,
    extra_gasoline_servers: int = 2,
    extra_diesel_servers: int = 0,
    extra_tank_capacity_l_by_grade: dict[str, float] | None = None,
    candidate_gasoline_servers: int = 6,
    candidate_diesel_servers: int = 2,
    margin_bhd_per_l: float = DEFAULT_CONTRIBUTION_MARGIN_BHD_PER_L,
    discount_rate: float = 0.08,
    horizon_years: int = 10,
    option_costs_override: dict[str, tuple[float, float, float]] | None = None,
    target_max_utilization: float = 0.85,
    target_max_wait_minutes: float = 10.0,
) -> dict[str, Any]:
    """Compare Operational Fix (A), Site Expansion (B), and New Station (C) using shared services."""
    costs = {**DEFAULT_OPTION_COSTS, **(option_costs_override or {})}
    target = station_records[target_idx]
    target_pools: list[PoolSpec] = target["pools"]
    target_hourly: list[dict[str, float]] = target["weekday_hourly_arrivals"]
    baseline_q = _evaluate_profile_queues(target_pools, target_hourly)

    # Shared Huff calibration
    base_attr = np.array(
        [station_attractiveness(float(st["gasoline_servers"]) + float(st["diesel_servers"]), 3, 20.0) for st in station_records],
        dtype=np.float64,
    )
    total_weekly_l = sum(float(st["weekly_liters_sold"]) for st in station_records)
    m_i = calibrate_cell_potential_weekly_l(demand_indices, baseline_t_mat, base_attr, total_weekly_l, huff_params)

    # --- Option A: Operational Fix (service-time reduction; NO extra physical pumps) ---
    reduction_factor = max(0.5, 1.0 - max(0.0, min(40.0, service_time_reduction_pct)) / 100.0)
    opt_a_pools = [
        PoolSpec(
            pool_code=p.pool_code,
            pool_type=p.pool_type,
            effective_servers=p.effective_servers,
            mean_service_minutes=round(p.mean_service_minutes * reduction_factor, 3),
            fuel_grades=p.fuel_grades,
            service_discipline=p.service_discipline,
            allocation_assumption=f"Operational fix reduces mean service time by {service_time_reduction_pct:.1f}% without adding bays.",
        )
        for p in target_pools
    ]
    opt_a_q = _evaluate_profile_queues(opt_a_pools, target_hourly)
    cap_a, opex_a, maint_a = costs["OPERATIONAL_FIX"]
    opt_a_econ = evaluate_investment_economics(
        incremental_weekly_liters=0.0,
        inputs=EconomicsInputs(cap_a, opex_a, maint_a, margin_bhd_per_l, discount_rate, horizon_years),
        volume_basis_note="Operational relief intervention assumes 0 net-new market litres; evaluate via queue-relief efficiency.",
        cost_basis_note=COST_ASSUMPTION_NOTES["OPERATIONAL_FIX"],
    )
    opt_a_eff = _queue_relief_efficiency(baseline_q, opt_a_q, cap_a)

    # --- Option B: Site Expansion (pumps and tanks decoupled) ---
    extra_tanks = extra_tank_capacity_l_by_grade or {"91": 20_000.0, "95": 15_000.0, "DIESEL": 10_000.0}
    opt_b_pools: list[PoolSpec] = []
    for p in target_pools:
        if p.pool_code == "GASOLINE_SHARED":
            new_servers = p.effective_servers + max(0, int(extra_gasoline_servers))
        else:
            new_servers = p.effective_servers + max(0, int(extra_diesel_servers))
        opt_b_pools.append(
            PoolSpec(
                pool_code=p.pool_code,
                pool_type=p.pool_type,
                effective_servers=new_servers,
                mean_service_minutes=p.mean_service_minutes,
                fuel_grades=p.fuel_grades,
                service_discipline=p.service_discipline,
                allocation_assumption=p.allocation_assumption,
            )
        )
    opt_b_q = _evaluate_profile_queues(opt_b_pools, target_hourly)
    mod_attr = base_attr.copy()
    mod_attr[target_idx] = station_attractiveness(
        float(target["gasoline_servers"] + max(0, extra_gasoline_servers) + target["diesel_servers"] + max(0, extra_diesel_servers)),
        3,
        20.0,
    )
    opt_b_huff = evaluate_huff_intervention(
        m_i, baseline_t_mat, base_attr, modified_incumbent_attractiveness=mod_attr, params=huff_params
    )
    cap_b, opex_b, maint_b = costs["SITE_EXPANSION"]
    opt_b_econ = evaluate_investment_economics(
        incremental_weekly_liters=max(0.0, opt_b_huff.net_new_weekly_volume_l),
        inputs=EconomicsInputs(cap_b, opex_b, maint_b, margin_bhd_per_l, discount_rate, horizon_years),
        volume_basis_note="Modest Huff attractiveness lift from added pump bays only; tank additions increase autonomy hours, not μ.",
        cost_basis_note=COST_ASSUMPTION_NOTES["SITE_EXPANSION"],
    )
    opt_b_eff = _queue_relief_efficiency(baseline_q, opt_b_q, cap_b)
    avg_daily_burn = max(1.0, float(target["weekly_liters_sold"]) / 7.0)
    extra_tank_total = sum(max(0.0, float(v)) for v in extra_tanks.values())
    autonomy_gain_hours = round(extra_tank_total / (avg_daily_burn / 24.0), 1)

    # --- Option C: New Station (Huff redistribution + conservation + NPV on NET-NEW only) ---
    cand_attr = station_attractiveness(float(candidate_gasoline_servers + candidate_diesel_servers), 3, 20.0)
    opt_c_huff = evaluate_huff_intervention(
        m_i,
        baseline_t_mat,
        base_attr,
        candidate_t_vec=candidate_t_vec,
        candidate_attractiveness=cand_attr,
        params=huff_params,
    )
    # Scale target station arrival stream by its post-Huff volume share ratio
    t_before = float(opt_c_huff.incumbent_volume_before_l[target_idx])
    t_after = float(opt_c_huff.incumbent_volume_after_l[target_idx])
    ratio_target = (t_after / t_before) if t_before > 0 else 1.0
    target_hourly_post = [
        {g: v * ratio_target for g, v in hr.items()} for hr in target_hourly
    ]
    opt_c_target_q = _evaluate_profile_queues(target_pools, target_hourly_post)

    # Estimate new station hourly arrivals proportionally from candidate weekly volume vs network average
    avg_station_weekly = total_weekly_l / max(1, len(station_records))
    cand_scale = (opt_c_huff.candidate_weekly_volume_l / avg_station_weekly) if avg_station_weekly > 0 else 0.0
    mean_hourly_shape = [
        {
            g: float(np.mean([st["weekday_hourly_arrivals"][h].get(g, 0.0) for st in station_records])) * cand_scale
            for g in ("91", "95", "DIESEL")
        }
        for h in range(24)
    ]
    new_pools = [
        PoolSpec(
            pool_code="GASOLINE_SHARED",
            pool_type="SHARED_MULTI_GRADE",
            effective_servers=candidate_gasoline_servers,
            mean_service_minutes=7.5,
            fuel_grades=("91", "95"),
        ),
        PoolSpec(
            pool_code="DIESEL_DEDICATED",
            pool_type="DEDICATED_GRADE",
            effective_servers=candidate_diesel_servers,
            mean_service_minutes=9.0,
            fuel_grades=("DIESEL",),
        ),
    ]
    opt_c_new_q = _evaluate_profile_queues(new_pools, mean_hourly_shape)

    sensitivity = run_huff_sensitivity(
        demand_indices=demand_indices,
        baseline_t_mat=baseline_t_mat,
        baseline_attractiveness=base_attr,
        total_network_weekly_l=total_weekly_l,
        candidate_t_vec=candidate_t_vec,
        candidate_attractiveness=cand_attr,
        base_params=huff_params,
    )

    cap_c, opex_c, maint_c = costs["NEW_STATION"]
    opt_c_econ = evaluate_investment_economics(
        incremental_weekly_liters=max(0.0, opt_c_huff.net_new_weekly_volume_l),
        inputs=EconomicsInputs(cap_c, opex_c, maint_c, margin_bhd_per_l, discount_rate, horizon_years),
        volume_basis_note="STRICTLY net-new captured litres (V_net_new); cannibalized incumbent volume is excluded from NPV.",
        cost_basis_note=COST_ASSUMPTION_NOTES["NEW_STATION"],
    )
    opt_c_eff = _queue_relief_efficiency(baseline_q, opt_c_target_q, cap_c)

    # Top affected incumbent stations by volume drop
    station_impacts = sorted(
        [
            {
                "station_code": st["station_code"],
                "name": st["name"],
                "volume_change_weekly_l": round(float(delta), 1),
                "volume_change_pct": round(
                    (float(delta) / float(bef) * 100.0) if bef > 0 else 0.0, 2
                ),
            }
            for st, bef, delta in zip(station_records, opt_c_huff.incumbent_volume_before_l, opt_c_huff.incumbent_volume_deltas_l)
        ],
        key=lambda r: r["volume_change_weekly_l"],
    )[:6]

    # Service-level target enforcement: only recommend an option if it meets <=85% util and <=10 min wait.
    opt_a_meets = _meets_service_target(opt_a_q, target_max_utilization, target_max_wait_minutes)
    opt_b_meets = _meets_service_target(opt_b_q, target_max_utilization, target_max_wait_minutes)
    opt_c_target_meets = _meets_service_target(opt_c_target_q, target_max_utilization, target_max_wait_minutes)
    opt_c_new_meets = _meets_service_target(opt_c_new_q, target_max_utilization, target_max_wait_minutes)

    max_u_pct = round(target_max_utilization * 100.0, 1)
    baseline_overloaded = (
        baseline_q["peak_queue_state"] == "UNSTABLE"
        or baseline_q["peak_utilization"] > target_max_utilization
        or (baseline_q["peak_wait_min"] is not None and baseline_q["peak_wait_min"] > target_max_wait_minutes)
    )
    opt_c_viable = (
        opt_c_econ.npv_bhd > max(0.0, opt_b_econ.npv_bhd)
        and sensitivity["decision_confidence"] in ("HIGH", "MEDIUM")
        and opt_c_new_meets
    )

    if baseline_overloaded:
        if opt_a_meets:
            recommended = "OPERATIONAL_FIX"
            rec_reason = (
                f"Operational Fix meets the <={max_u_pct}% / <={target_max_wait_minutes:g} min service target "
                f"({opt_a_q['peak_utilization_pct']}% peak, {_format_wait_label(opt_a_q)} wait) at the lowest CAPEX "
                f"({opt_a_eff['util_drop_pct_per_100k_bhd']}% util drop / 100k BHD)."
            )
        elif opt_c_viable and opt_c_target_meets:
            recommended = "NEW_STATION"
            rec_reason = (
                f"New station captures {opt_c_huff.net_new_weekly_volume_l:,.0f} net-new L/wk with positive NPV "
                f"({opt_c_econ.npv_bhd:,.0f} BHD) and brings both target and new stations within the "
                f"<={max_u_pct}% / <={target_max_wait_minutes:g} min target."
            )
        elif opt_b_meets:
            recommended = "SITE_EXPANSION"
            rec_reason = (
                f"Operational Fix leaves peak utilization at {opt_a_q['peak_utilization_pct']}% "
                f"({_format_wait_label(opt_a_q)} wait), missing the <={max_u_pct}% / <={target_max_wait_minutes:g} min service target. "
                f"Site Expansion achieves {opt_b_q['peak_utilization_pct']}% ({_format_wait_label(opt_b_q)} wait) "
                f"and adds {autonomy_gain_hours}h tank autonomy."
            )
        elif opt_c_viable:
            recommended = "NEW_STATION"
            rec_reason = (
                f"New station is economically viable ({opt_c_econ.npv_bhd:,.0f} BHD NPV, "
                f"{sensitivity['decision_confidence']} confidence), though target station still needs local bay relief "
                f"({opt_c_target_q['peak_utilization_pct']}% / {_format_wait_label(opt_c_target_q)})."
            )
        else:
            recommended = "SITE_EXPANSION"
            rec_reason = (
                f"Warning: Operational Fix misses the <={max_u_pct}% / <={target_max_wait_minutes:g} min target "
                f"({opt_a_q['peak_utilization_pct']}% / {_format_wait_label(opt_a_q)}), and even Site Expansion leaves "
                f"{opt_b_q['peak_utilization_pct']}% ({_format_wait_label(opt_b_q)}). Additional bays or corridor relief are required."
            )
    elif opt_c_viable:
        recommended = "NEW_STATION"
        rec_reason = (
            f"New station captures {opt_c_huff.net_new_weekly_volume_l:,.0f} net-new L/wk "
            f"with positive estimated NPV ({opt_c_econ.npv_bhd:,.0f} BHD) and {sensitivity['decision_confidence']} sensitivity confidence."
        )
    else:
        recommended = "MONITOR"
        rec_reason = "Target station meets service targets and new-station net-new NPV is not compelling under current assumptions."

    return {
        "target_station": {
            "station_code": target["station_code"],
            "name": target["name"],
            "cluster": target["cluster"],
            "baseline_queue": baseline_q,
            "weekly_liters_sold": round(float(target["weekly_liters_sold"]), 1),
        },
        "recommended_option": recommended,
        "recommendation_reason": rec_reason,
        "options": {
            "operational_fix": {
                "label": "Option A — Operational Fix",
                "service_time_reduction_pct": service_time_reduction_pct,
                "post_queue": opt_a_q,
                "meets_service_target": opt_a_meets,
                "queue_relief_efficiency": opt_a_eff,
                "incremental_weekly_volume_l": 0.0,
                "cannibalized_weekly_volume_l": 0.0,
                "economics": asdict(opt_a_econ),
            },
            "site_expansion": {
                "label": "Option B — Site Expansion",
                "extra_gasoline_servers": extra_gasoline_servers,
                "extra_diesel_servers": extra_diesel_servers,
                "extra_tank_capacity_l_by_grade": extra_tanks,
                "autonomy_gain_hours": autonomy_gain_hours,
                "post_queue": opt_b_q,
                "meets_service_target": opt_b_meets,
                "queue_relief_efficiency": opt_b_eff,
                "net_new_weekly_volume_l": round(opt_b_huff.net_new_weekly_volume_l, 1),
                "cannibalized_weekly_volume_l": round(opt_b_huff.cannibalized_weekly_volume_l, 1),
                "economics": asdict(opt_b_econ),
            },
            "new_station": {
                "label": "Option C — New Station",
                "candidate_site": candidate_site_meta,
                "candidate_gasoline_servers": candidate_gasoline_servers,
                "candidate_diesel_servers": candidate_diesel_servers,
                "meets_service_target": opt_c_new_meets,
                "target_meets_service_target": opt_c_target_meets,
                "demand_shift": {
                    "weekly_candidate_volume_l": round(opt_c_huff.candidate_weekly_volume_l, 1),
                    "cannibalized_weekly_volume_l": round(opt_c_huff.cannibalized_weekly_volume_l, 1),
                    "net_new_weekly_volume_l": round(opt_c_huff.net_new_weekly_volume_l, 1),
                    "outside_option_share_before": round(opt_c_huff.outside_option_share_before, 4),
                    "outside_option_share_after": round(opt_c_huff.outside_option_share_after, 4),
                    "conservation_error_l": round(opt_c_huff.conservation_error_l, 6),
                    "conservation_error_rel": opt_c_huff.conservation_error_rel,
                    "conservation_check": opt_c_huff.conservation_check,
                    "station_impacts": station_impacts,
                },
                "tanker_impact_estimate": {
                    "new_station_gross_weekly_delivery_l": round(opt_c_huff.candidate_weekly_volume_l, 1),
                    "incumbent_delivery_reduction_l": round(opt_c_huff.cannibalized_weekly_volume_l, 1),
                    "net_depot_throughput_delta_l": round(opt_c_huff.net_new_weekly_volume_l, 1),
                    "method": "FAST_MARGINAL_DEPOT_DELTA_ESTIMATE",
                },
                "target_post_queue": opt_c_target_q,
                "new_station_queue": opt_c_new_q,
                "queue_relief_efficiency": opt_c_eff,
                "sensitivity": sensitivity,
                "economics": asdict(opt_c_econ),
            },
        },
        "shared_assumptions": {
            "urban_congestion_multiplier": huff_params.urban_congestion_multiplier,
            "local_access_speed_kph": huff_params.local_access_speed_kph,
            "huff_alpha": huff_params.alpha,
            "travel_time_half_decay_minutes": huff_params.travel_time_half_decay_minutes,
            "outside_option_attractiveness": huff_params.outside_option_attractiveness,
            "margin_bhd_per_l": margin_bhd_per_l,
            "discount_rate": discount_rate,
            "horizon_years": horizon_years,
            "economics_basis": {
                "margin_breakdown_bhd_per_l": DEFAULT_MARGIN_BREAKDOWN_BHD_PER_L,
                "new_station_break_even_weekly_l": opt_c_econ.break_even_weekly_liters,
                "cost_benchmarks_bhd": {k: {"capex": v[0], "opex": v[1], "maintenance": v[2]} for k, v in costs.items()},
                "cost_notes": COST_ASSUMPTION_NOTES,
            },
            "service_level_targets": {
                "max_utilization": target_max_utilization,
                "max_utilization_pct": max_u_pct,
                "max_wait_minutes": target_max_wait_minutes,
            },
            "all_values_are_estimates": True,
        },
    }
