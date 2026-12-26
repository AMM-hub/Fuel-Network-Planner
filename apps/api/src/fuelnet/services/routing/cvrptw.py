"""OR-Tools Multi-Compartment, Multi-Trip CVRPTW Optimizer (AD-004, AD-007).

Key architectural guarantees:
  1. Multi-trip non-overlap: consecutive virtual trip-legs of the same physical `vehicle_id`
     are explicitly linked on the Time dimension (`Start(trip_next) >= End(trip_prev) + reload_min`).
  2. Exact discrete compartment-to-grade binding: every trip-leg is bound to a valid discrete
     compartment assignment derived from `fleet_compartments` + `compartment_grade_compatibility`,
     so OR-Tools' 3 independent grade dimensions (`91`, `95`, `DIESEL`) match exact physical
     compartment sums with zero mixing gap.
  3. Two-peak congestion penalty via 3 coarse time-of-day band alternatives per delivery order
     (`EARLY_OFF_PEAK` 05:00-07:00, `MIDDAY_OFF_PEAK` 09:30-15:30, `PEAK_OR_ANYTIME` fallback with
     explicit peak penalty) — zero 30-min node duplication, keeping solves within the 3-second budget.
  4. Honest solver status reporting (`FEASIBLE` vs `OPTIMAL` vs `INFEASIBLE` / `NO_SOLUTION`)
     and explicit reporting of all unserved/dropped orders.
"""
from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
from ortools.constraint_solver import pywrapcp, routing_enums_pb2

MODEL_VERSION = "cvrptw-1.0.0"
LOCAL_TZ = ZoneInfo("Asia/Bahrain")
GRADES: tuple[str, ...] = ("91", "95", "DIESEL")

# Coarse time-of-day congestion bands (minutes from midnight Asia/Bahrain) — AD-007.
EARLY_OFF_PEAK = ("EARLY_OFF_PEAK", 5 * 60, 7 * 60)          # 05:00–07:00
MIDDAY_OFF_PEAK = ("MIDDAY_OFF_PEAK", 9 * 60 + 30, 15 * 60 + 30)  # 09:30–15:30
PEAK_OR_ANYTIME = ("PEAK_OR_ANYTIME", 5 * 60, 22 * 60)       # covers AM (07:00-09:30) & PM (15:30-19:00)

DROP_PENALTY_CRITICAL = 250_000
DROP_PENALTY_SCHEDULE_SOON = 35_000
DROP_PENALTY_HEALTHY = 5_000
PEAK_BAND_PENALTY_COST = 600


@dataclass(frozen=True)
class CompartmentSpec:
    compartment_id: str
    compartment_number: int
    capacity_l: int
    compatible_grades: tuple[str, ...]


@dataclass(frozen=True)
class VehicleSpec:
    vehicle_id: str
    vehicle_code: str
    max_stops: int
    max_trips_per_shift: int
    shift_start_min: int  # minutes from midnight Asia/Bahrain
    shift_end_min: int
    compartments: tuple[CompartmentSpec, ...]


@dataclass(frozen=True)
class DeliveryOrderSpec:
    station_id: str
    station_code: str
    station_name: str
    point_index: int  # index into time/distance matrix (0 = depot)
    demands_l: dict[str, int]  # grade -> integer litres (> 0 for active grades)
    urgency: str  # CRITICAL | SCHEDULE_SOON | HEALTHY
    window_start_min: int = 5 * 60
    window_end_min: int = 22 * 60
    service_duration_min: int = 25


@dataclass(frozen=True)
class TripLegConfig:
    leg_index: int
    vehicle: VehicleSpec
    trip_number: int
    compartment_grades: dict[int, str]  # compartment_number -> assigned grade
    grade_capacities_l: dict[str, int]


@dataclass
class DispatchSolveResult:
    status: str  # COMPLETED | FAILED
    solver_status: str  # OPTIMAL | FEASIBLE | INFEASIBLE | NO_SOLUTION
    runtime_ms: int
    objective_value: float | None
    routes: list[dict[str, Any]] = field(default_factory=list)
    unserved_orders: list[dict[str, Any]] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)
    assumptions: dict[str, Any] = field(default_factory=dict)
    validation: dict[str, Any] = field(default_factory=dict)


def _minute_to_iso(plan_date: date, minute_of_day: int) -> str:
    base = datetime(plan_date.year, plan_date.month, plan_date.day, 0, 0, tzinfo=LOCAL_TZ)
    return (base + timedelta(minutes=int(minute_of_day))).isoformat()


def _classify_arrival_band(arrival_min: int) -> str:
    if EARLY_OFF_PEAK[1] <= arrival_min < EARLY_OFF_PEAK[2]:
        return "EARLY_OFF_PEAK"
    if 7 * 60 <= arrival_min < 9 * 60 + 30:
        return "AM_PEAK"
    if MIDDAY_OFF_PEAK[1] <= arrival_min < MIDDAY_OFF_PEAK[2]:
        return "MIDDAY_OFF_PEAK"
    if 15 * 60 + 30 <= arrival_min < 19 * 60:
        return "PM_PEAK"
    return "EVENING_OFF_PEAK"


def enumerate_valid_compartment_configs(vehicle: VehicleSpec) -> list[dict[int, str]]:
    """Enumerate all discrete compartment-to-grade assignments allowed by compatibility."""
    comp_choices = [c.compatible_grades for c in vehicle.compartments]
    configs: list[dict[int, str]] = []
    for combo in itertools.product(*comp_choices):
        cfg = {c.compartment_number: g for c, g in zip(vehicle.compartments, combo)}
        configs.append(cfg)
    return configs


def _score_config_for_demand_mix(
    vehicle: VehicleSpec,
    cfg: dict[int, str],
    demand_shares: dict[str, float],
    prefer_all_grades: bool = True,
) -> tuple[int, float]:
    caps = {g: 0 for g in GRADES}
    for c in vehicle.compartments:
        caps[cfg[c.compartment_number]] += c.capacity_l
    total = max(1, sum(caps.values()))
    l1_err = sum(abs((caps[g] / total) - demand_shares.get(g, 0.0)) for g in GRADES)
    grades_covered = sum(1 for g in GRADES if caps[g] > 0)
    cover_bonus = grades_covered if prefer_all_grades else 0
    return (cover_bonus, -l1_err)


def build_trip_leg_configs(
    vehicles: list[VehicleSpec],
    demand_totals_by_grade: dict[str, int],
) -> list[TripLegConfig]:
    """Bind every physical tanker trip-leg to an exact compatible compartment-to-grade config."""
    grand = max(1, sum(demand_totals_by_grade.values()))
    shares = {g: demand_totals_by_grade.get(g, 0) / grand for g in GRADES}
    legs: list[TripLegConfig] = []
    leg_idx = 0

    for v in vehicles:
        valid_cfgs = enumerate_valid_compartment_configs(v)
        if not valid_cfgs:
            continue
        # Rank valid configs closest to demand mix, prioritizing full 3-grade coverage first.
        ranked = sorted(
            valid_cfgs,
            key=lambda c: _score_config_for_demand_mix(v, c, shares, prefer_all_grades=True),
            reverse=True,
        )
        # Also pick specialized 91-heavy and 95-heavy 3-grade configs so large orders
        # across BOTH gasoline grades have compatible discrete trip-leg bindings.
        gas_91_shares = {"91": 0.65, "95": 0.35, "DIESEL": 0.0}
        gas_91_heavy = max(
            valid_cfgs,
            key=lambda c: _score_config_for_demand_mix(v, c, gas_91_shares, prefer_all_grades=False),
        )
        gas_95_shares = {"91": 0.30, "95": 0.50, "DIESEL": 0.20}
        gas_95_heavy = max(
            valid_cfgs,
            key=lambda c: _score_config_for_demand_mix(v, c, gas_95_shares, prefer_all_grades=True),
        )
        best_balanced = ranked[0]
        has_95_demand = demand_totals_by_grade.get("95", 0) > 0
        # Alternate balanced, 95-heavy (on 4-compartment or alternate multi-trip tankers), and 91-heavy configs.
        for trip_num in range(1, v.max_trips_per_shift + 1):
            if trip_num == 1:
                chosen = best_balanced
            elif trip_num == 2 and has_95_demand and len(v.compartments) >= 4:
                chosen = gas_95_heavy
            elif trip_num == 2 and len(ranked) > 1 and demand_totals_by_grade.get("91", 0) > demand_totals_by_grade.get("DIESEL", 0):
                chosen = gas_91_heavy
            else:
                chosen = ranked[(trip_num - 1) % len(ranked)]
            caps = {g: 0 for g in GRADES}
            for c in v.compartments:
                caps[chosen[c.compartment_number]] += int(c.capacity_l)
            legs.append(
                TripLegConfig(
                    leg_index=leg_idx,
                    vehicle=v,
                    trip_number=trip_num,
                    compartment_grades=dict(chosen),
                    grade_capacities_l=caps,
                )
            )
            leg_idx += 1
    return legs


def pack_deliveries_into_compartments(
    leg: TripLegConfig,
    delivered_by_grade: dict[str, int],
) -> list[dict[str, Any]]:
    """Deterministically allocate each delivered grade into its pre-bound physical compartments."""
    remaining = {g: max(0, int(delivered_by_grade.get(g, 0))) for g in GRADES}
    loads: list[dict[str, Any]] = []
    # Fill largest compatible compartments first for each grade.
    for c in sorted(leg.vehicle.compartments, key=lambda x: -x.capacity_l):
        assigned_grade = leg.compartment_grades[c.compartment_number]
        if assigned_grade not in c.compatible_grades:
            raise ValueError(
                f"Compartment C{c.compartment_number} on {leg.vehicle.vehicle_code} "
                f"cannot carry {assigned_grade} (allowed={c.compatible_grades})"
            )
        load_l = min(c.capacity_l, remaining[assigned_grade])
        remaining[assigned_grade] -= load_l
        loads.append(
            {
                "compartment_id": c.compartment_id,
                "compartment_number": c.compartment_number,
                "fuel_grade": assigned_grade,
                "capacity_l": int(c.capacity_l),
                "loaded_liters": int(load_l),
                "utilization_pct": round((load_l / c.capacity_l) * 100.0, 1) if c.capacity_l > 0 else 0.0,
            }
        )
    leftover = {g: amt for g, amt in remaining.items() if amt > 0}
    if leftover:
        raise ValueError(
            f"Exact compartment packing failed on {leg.vehicle.vehicle_code} trip {leg.trip_number}: leftover={leftover}"
        )
    loads.sort(key=lambda r: r["compartment_number"])
    return loads


def validate_dispatch_solution(
    orders: list[DeliveryOrderSpec],
    legs: list[TripLegConfig],
    routes: list[dict[str, Any]],
    unserved_orders: list[dict[str, Any]],
    reload_duration_minutes: int,
) -> dict[str, Any]:
    """Post-solve verification audit asserting zero constraint violations."""
    comp_violations = 0
    cap_violations = 0
    window_violations = 0
    overlap_violations = 0

    leg_by_key = {(l.vehicle.vehicle_id, l.trip_number): l for l in legs}
    trips_by_vehicle: dict[str, list[tuple[int, int, int]]] = {}
    served_codes: set[str] = set()

    for route in routes:
        vid = route["vehicle_id"]
        trip_num = route["trip_number"]
        leg = leg_by_key[(vid, trip_num)]
        comp_map = {c.compartment_number: c for c in leg.vehicle.compartments}

        grade_totals = {g: 0 for g in GRADES}
        for stop in route["stops"]:
            served_codes.add(stop["station_code"])
            arr = stop["arrival_minute"]
            if arr < stop["window_start_minute"] or arr > stop["window_end_minute"]:
                window_violations += 1
            for g, amt in stop["deliveries"].items():
                grade_totals[g] = grade_totals.get(g, 0) + int(amt)

        for g in GRADES:
            if grade_totals[g] > leg.grade_capacities_l[g]:
                cap_violations += 1

        loaded_by_grade = {g: 0 for g in GRADES}
        for cl in route["compartment_loads"]:
            c_spec = comp_map[cl["compartment_number"]]
            if cl["fuel_grade"] not in c_spec.compatible_grades:
                comp_violations += 1
            if cl["loaded_liters"] > c_spec.capacity_l or cl["loaded_liters"] < 0:
                cap_violations += 1
            loaded_by_grade[cl["fuel_grade"]] += int(cl["loaded_liters"])
        for g in GRADES:
            if loaded_by_grade[g] != grade_totals[g]:
                cap_violations += 1

        trips_by_vehicle.setdefault(vid, []).append(
            (trip_num, int(route["trip_start_minute"]), int(route["trip_end_minute"]))
        )

    for _vid, intervals in trips_by_vehicle.items():
        intervals.sort(key=lambda item: item[0])
        for prev_t, next_t in zip(intervals, intervals[1:]):
            if next_t[1] < prev_t[2] + reload_duration_minutes:
                overlap_violations += 1

    unserved_codes = {u["station_code"] for u in unserved_orders}
    expected_codes = {o.station_code for o in orders}
    missing_accounting = len(expected_codes - (served_codes | unserved_codes))

    passed = (
        comp_violations == 0
        and cap_violations == 0
        and window_violations == 0
        and overlap_violations == 0
        and missing_accounting == 0
    )
    return {
        "status": "PASS" if passed else "FAIL",
        "compartment_compatibility_violations": comp_violations,
        "capacity_violations": cap_violations,
        "time_window_violations": window_violations,
        "multi_trip_overlap_violations": overlap_violations,
        "unaccounted_orders": missing_accounting,
    }


def _drop_penalty_for_urgency(urgency: str) -> int:
    if urgency == "CRITICAL":
        return DROP_PENALTY_CRITICAL
    if urgency == "SCHEDULE_SOON":
        return DROP_PENALTY_SCHEDULE_SOON
    return DROP_PENALTY_HEALTHY


def _build_band_alternatives(
    order: DeliveryOrderSpec,
    peak_penalty_enabled: bool,
) -> list[tuple[str, int, int, int]]:
    """Return coarse time-band alternatives: (band_name, win_start, win_end, peak_penalty)."""
    if not peak_penalty_enabled:
        return [("ANYTIME", order.window_start_min, order.window_end_min, 0)]

    alts: list[tuple[str, int, int, int]] = []
    for name, b_start, b_end in (EARLY_OFF_PEAK, MIDDAY_OFF_PEAK):
        ws = max(order.window_start_min, b_start)
        we = min(order.window_end_min, b_end)
        if we >= ws:
            alts.append((name, ws, we, 0))
    alts.append((PEAK_OR_ANYTIME[0], order.window_start_min, order.window_end_min, PEAK_BAND_PENALTY_COST))
    return alts


def solve_multi_compartment_cvrptw(
    plan_date: date,
    vehicles: list[VehicleSpec],
    orders: list[DeliveryOrderSpec],
    time_matrix_min: np.ndarray,
    distance_matrix_km: np.ndarray,
    reload_duration_minutes: int = 35,
    maximum_runtime_seconds: int = 3,
    peak_penalty_enabled: bool = True,
    allow_dropped_deliveries: bool = True,
) -> DispatchSolveResult:
    """Solve multi-compartment, multi-trip CVRPTW with coarse 2-peak congestion bands."""
    t0 = time.perf_counter()
    assumptions = {
        "model_version": MODEL_VERSION,
        "reload_duration_minutes": reload_duration_minutes,
        "maximum_runtime_seconds": maximum_runtime_seconds,
        "peak_penalty_enabled": peak_penalty_enabled,
        "peak_band_penalty_cost": PEAK_BAND_PENALTY_COST if peak_penalty_enabled else 0,
        "time_bands": [
            {"name": EARLY_OFF_PEAK[0], "window": "05:00-07:00", "penalty": 0},
            {"name": MIDDAY_OFF_PEAK[0], "window": "09:30-15:30", "penalty": 0},
            {"name": PEAK_OR_ANYTIME[0], "window": "05:00-22:00 (covers AM 07:00-09:30 & PM 15:30-19:00)", "penalty": PEAK_BAND_PENALTY_COST if peak_penalty_enabled else 0},
        ],
        "discrete_compartment_binding": True,
        "multi_trip_non_overlap_enforced": True,
        "drop_penalties": {
            "CRITICAL": DROP_PENALTY_CRITICAL,
            "SCHEDULE_SOON": DROP_PENALTY_SCHEDULE_SOON,
            "HEALTHY": DROP_PENALTY_HEALTHY,
        },
        "estimate": True,
        "baseline": "SYNTHETIC",
    }

    active_orders = [o for o in orders if sum(max(0, int(v)) for v in o.demands_l.values()) > 0]
    if not active_orders:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return DispatchSolveResult(
            status="COMPLETED",
            solver_status="OPTIMAL",
            runtime_ms=elapsed_ms,
            objective_value=0.0,
            routes=[],
            unserved_orders=[],
            summary={
                "total_vehicles_used": 0,
                "total_trips_used": 0,
                "total_stations_served": 0,
                "total_distance_km": 0.0,
                "total_fuel_delivered_l": 0,
                "unserved_orders_count": 0,
                "peak_stops_count": 0,
            },
            assumptions=assumptions,
            validation=validate_dispatch_solution([], [], [], [], reload_duration_minutes),
        )

    demand_totals = {g: sum(max(0, int(o.demands_l.get(g, 0))) for o in active_orders) for g in GRADES}
    legs = build_trip_leg_configs(vehicles, demand_totals)
    if not legs:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        unserved = [
            {
                "station_id": o.station_id,
                "station_code": o.station_code,
                "station_name": o.station_name,
                "demands_l": dict(o.demands_l),
                "urgency": o.urgency,
                "reason": "No fleet vehicles with valid compatible compartments available",
            }
            for o in active_orders
        ]
        return DispatchSolveResult(
            status="COMPLETED",
            solver_status="INFEASIBLE",
            runtime_ms=elapsed_ms,
            objective_value=None,
            routes=[],
            unserved_orders=unserved,
            summary={
                "total_vehicles_used": 0,
                "total_trips_used": 0,
                "total_stations_served": 0,
                "total_distance_km": 0.0,
                "total_fuel_delivered_l": 0,
                "unserved_orders_count": len(unserved),
                "peak_stops_count": 0,
            },
            assumptions=assumptions,
            validation=validate_dispatch_solution(active_orders, [], [], unserved, reload_duration_minutes),
        )

    # Node 0 = central depot; nodes 1..M = coarse band alternatives grouped by order.
    node_point_idx: list[int] = [0]
    node_demands: dict[str, list[int]] = {g: [0] for g in GRADES}
    node_service_min: list[int] = [0]
    node_win_start: list[int] = [0]
    node_win_end: list[int] = [24 * 60]
    node_peak_penalty: list[int] = [0]
    node_band_name: list[str] = ["DEPOT"]
    node_order_idx: list[int] = [-1]
    order_alt_nodes: list[list[int]] = []

    for o_idx, order in enumerate(active_orders):
        alts = _build_band_alternatives(order, peak_penalty_enabled)
        alt_nodes: list[int] = []
        for band_name, ws, we, peak_pen in alts:
            n_idx = len(node_point_idx)
            node_point_idx.append(order.point_index)
            for g in GRADES:
                node_demands[g].append(max(0, int(order.demands_l.get(g, 0))))
            node_service_min.append(int(order.service_duration_min))
            node_win_start.append(int(ws))
            node_win_end.append(int(we))
            node_peak_penalty.append(int(peak_pen))
            node_band_name.append(band_name)
            node_order_idx.append(o_idx)
            alt_nodes.append(n_idx)
        order_alt_nodes.append(alt_nodes)

    num_nodes = len(node_point_idx)
    num_legs = len(legs)

    manager = pywrapcp.RoutingIndexManager(num_nodes, num_legs, 0)
    routing = pywrapcp.RoutingModel(manager)

    t_int = np.rint(np.asarray(time_matrix_min, dtype=np.float64)).astype(np.int64)
    d_m = np.rint(np.asarray(distance_matrix_km, dtype=np.float64) * 1000.0).astype(np.int64)

    # Objective arc cost: scaled distance + travel time + target node peak congestion penalty.
    def arc_cost_cb(from_index: int, to_index: int) -> int:
        f_node = manager.IndexToNode(from_index)
        t_node = manager.IndexToNode(to_index)
        fp = node_point_idx[f_node]
        tp = node_point_idx[t_node]
        dist_cost = int(d_m[fp, tp]) // 100  # 1 unit per 100m
        time_cost = int(t_int[fp, tp]) * 2
        return dist_cost + time_cost + int(node_peak_penalty[t_node])

    cost_cb_idx = routing.RegisterTransitCallback(arc_cost_cb)
    routing.SetArcCostEvaluatorOfAllVehicles(cost_cb_idx)

    # Time dimension: travel time + service time at origin stop.
    def time_cb(from_index: int, to_index: int) -> int:
        f_node = manager.IndexToNode(from_index)
        t_node = manager.IndexToNode(to_index)
        fp = node_point_idx[f_node]
        tp = node_point_idx[t_node]
        return int(node_service_min[f_node]) + int(t_int[fp, tp])

    time_cb_idx = routing.RegisterTransitCallback(time_cb)
    routing.AddDimension(time_cb_idx, 960, 24 * 60, False, "Time")
    time_dim = routing.GetDimensionOrDie("Time")

    for node in range(1, num_nodes):
        idx = manager.NodeToIndex(node)
        time_dim.CumulVar(idx).SetRange(node_win_start[node], node_win_end[node])

    for leg in legs:
        s_idx = routing.Start(leg.leg_index)
        e_idx = routing.End(leg.leg_index)
        time_dim.CumulVar(s_idx).SetRange(leg.vehicle.shift_start_min, leg.vehicle.shift_end_min)
        time_dim.CumulVar(e_idx).SetRange(leg.vehicle.shift_start_min, leg.vehicle.shift_end_min)
        routing.AddVariableMinimizedByFinalizer(time_dim.CumulVar(s_idx))
        routing.AddVariableMinimizedByFinalizer(time_dim.CumulVar(e_idx))

    # ADJUSTMENT #1: Link consecutive virtual trip-legs of the same physical vehicle_id
    # so Start(trip_next) >= End(trip_prev) + reload_duration_minutes (zero temporal overlap).
    solver = routing.solver()
    legs_by_vehicle: dict[str, list[TripLegConfig]] = {}
    for leg in legs:
        legs_by_vehicle.setdefault(leg.vehicle.vehicle_id, []).append(leg)
    for _vid, v_legs in legs_by_vehicle.items():
        v_legs.sort(key=lambda l: l.trip_number)
        for prev_leg, next_leg in zip(v_legs, v_legs[1:]):
            solver.Add(
                time_dim.CumulVar(routing.Start(next_leg.leg_index))
                >= time_dim.CumulVar(routing.End(prev_leg.leg_index)) + int(reload_duration_minutes)
            )

    # Stop count limit per trip leg.
    def stop_count_cb(from_index: int) -> int:
        node = manager.IndexToNode(from_index)
        return 0 if node == 0 else 1

    stop_cb_idx = routing.RegisterUnaryTransitCallback(stop_count_cb)
    routing.AddDimensionWithVehicleCapacity(
        stop_cb_idx,
        0,
        [int(leg.vehicle.max_stops) for leg in legs],
        True,
        "Stops",
    )

    # ADJUSTMENT #2: 3 independent grade-specific capacity dimensions bound to exact
    # discrete compartment assignments on each trip-leg (zero mixing gap).
    for g in GRADES:
        demands = node_demands[g]

        def _make_grade_cb(d_arr: list[int]):
            def _cb(from_index: int) -> int:
                return int(d_arr[manager.IndexToNode(from_index)])
            return _cb

        cb_idx = routing.RegisterUnaryTransitCallback(_make_grade_cb(demands))
        routing.AddDimensionWithVehicleCapacity(
            cb_idx,
            0,
            [int(leg.grade_capacities_l[g]) for leg in legs],
            True,
            f"Cap_{g}",
        )

    # ADJUSTMENT #3: Disjunction selects at most ONE coarse time-band alternative per order.
    for o_idx, alt_nodes in enumerate(order_alt_nodes):
        order = active_orders[o_idx]
        penalty = _drop_penalty_for_urgency(order.urgency) if allow_dropped_deliveries else 10_000_000
        routing.AddDisjunction([manager.NodeToIndex(n) for n in alt_nodes], penalty)

    # Search parameters honoring the 3-second budget (AD-007).
    search_params = pywrapcp.DefaultRoutingSearchParameters()
    search_params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PARALLEL_CHEAPEST_INSERTION
    search_params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    search_params.time_limit.seconds = max(1, min(10, int(maximum_runtime_seconds)))

    solution = routing.SolveWithParameters(search_params)
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    if solution is None:
        raw_status = routing.status()
        status_label = "INFEASIBLE" if raw_status in (3, 6) else "NO_SOLUTION"
        unserved = [
            {
                "station_id": o.station_id,
                "station_code": o.station_code,
                "station_name": o.station_name,
                "demands_l": dict(o.demands_l),
                "urgency": o.urgency,
                "reason": f"Solver returned {status_label} within {maximum_runtime_seconds}s budget",
            }
            for o in active_orders
        ]
        return DispatchSolveResult(
            status="COMPLETED",
            solver_status=status_label,
            runtime_ms=elapsed_ms,
            objective_value=None,
            routes=[],
            unserved_orders=unserved,
            summary={
                "total_vehicles_used": 0,
                "total_trips_used": 0,
                "total_stations_served": 0,
                "total_distance_km": 0.0,
                "total_fuel_delivered_l": 0,
                "unserved_orders_count": len(unserved),
                "peak_stops_count": 0,
            },
            assumptions=assumptions,
            validation=validate_dispatch_solution(active_orders, legs, [], unserved, reload_duration_minutes),
        )

    # Honest solver status: GLS metaheuristic with time limit returns FEASIBLE (never falsely OPTIMAL).
    solver_status = "FEASIBLE"

    routes: list[dict[str, Any]] = []
    served_order_indices: set[int] = set()
    used_vehicle_ids: set[str] = set()
    total_distance_km = 0.0
    total_fuel_l = 0
    peak_stops_count = 0
    route_seq = 1

    for leg in legs:
        idx = routing.Start(leg.leg_index)
        stops: list[dict[str, Any]] = []
        trip_dist_km = 0.0
        trip_grade_totals = {g: 0 for g in GRADES}
        trip_start_min = int(solution.Value(time_dim.CumulVar(idx)))
        prev_point = 0
        seq_num = 1

        while not routing.IsEnd(idx):
            node = manager.IndexToNode(idx)
            if node != 0:
                o_idx = node_order_idx[node]
                order = active_orders[o_idx]
                served_order_indices.add(o_idx)
                cur_point = order.point_index
                trip_dist_km += float(distance_matrix_km[prev_point, cur_point])
                prev_point = cur_point

                arr_min = int(solution.Value(time_dim.CumulVar(idx)))
                dep_min = arr_min + order.service_duration_min
                deliveries = {g: int(order.demands_l.get(g, 0)) for g in GRADES if int(order.demands_l.get(g, 0)) > 0}
                for g, amt in deliveries.items():
                    trip_grade_totals[g] += amt
                    total_fuel_l += amt

                actual_band = _classify_arrival_band(arr_min)
                chosen_band = node_band_name[node]
                peak_pen = float(node_peak_penalty[node]) if actual_band in ("AM_PEAK", "PM_PEAK") or peak_penalty_enabled and chosen_band == "PEAK_OR_ANYTIME" and actual_band in ("AM_PEAK", "PM_PEAK") else 0.0
                if actual_band in ("AM_PEAK", "PM_PEAK"):
                    peak_stops_count += 1

                stops.append(
                    {
                        "station_id": order.station_id,
                        "station_code": order.station_code,
                        "station_name": order.station_name,
                        "point_index": order.point_index,
                        "sequence_number": seq_num,
                        "urgency": order.urgency,
                        "window_start_minute": int(node_win_start[node]),
                        "window_end_minute": int(node_win_end[node]),
                        "window_start": _minute_to_iso(plan_date, node_win_start[node]),
                        "window_end": _minute_to_iso(plan_date, node_win_end[node]),
                        "arrival_minute": arr_min,
                        "arrival_time": _minute_to_iso(plan_date, arr_min),
                        "service_start": _minute_to_iso(plan_date, arr_min),
                        "departure_time": _minute_to_iso(plan_date, dep_min),
                        "congestion_band": actual_band,
                        "selected_band_node": chosen_band,
                        "peak_penalty_incurred": peak_pen,
                        "deliveries": deliveries,
                    }
                )
                seq_num += 1
            idx = solution.Value(routing.NextVar(idx))

        if not stops:
            continue

        trip_dist_km += float(distance_matrix_km[prev_point, 0])
        trip_end_min = int(solution.Value(time_dim.CumulVar(idx)))
        used_vehicle_ids.add(leg.vehicle.vehicle_id)
        total_distance_km += trip_dist_km

        comp_loads = pack_deliveries_into_compartments(leg, trip_grade_totals)
        routes.append(
            {
                "vehicle_id": leg.vehicle.vehicle_id,
                "vehicle_code": leg.vehicle.vehicle_code,
                "trip_number": leg.trip_number,
                "route_sequence": route_seq,
                "trip_start_minute": trip_start_min,
                "trip_end_minute": trip_end_min,
                "trip_start_time": _minute_to_iso(plan_date, trip_start_min),
                "trip_end_time": _minute_to_iso(plan_date, trip_end_min),
                "total_distance_km": round(trip_dist_km, 3),
                "total_duration_minutes": round(float(max(0, trip_end_min - trip_start_min)), 2),
                "grade_capacities_l": dict(leg.grade_capacities_l),
                "grade_delivered_l": dict(trip_grade_totals),
                "stops": stops,
                "compartment_loads": comp_loads,
            }
        )
        route_seq += 1

    unserved_orders = [
        {
            "station_id": o.station_id,
            "station_code": o.station_code,
            "station_name": o.station_name,
            "demands_l": dict(o.demands_l),
            "urgency": o.urgency,
            "reason": "Dropped by solver due to shift, discrete compartment capacity, or time-window constraints",
        }
        for o_idx, o in enumerate(active_orders)
        if o_idx not in served_order_indices
    ]

    validation = validate_dispatch_solution(active_orders, legs, routes, unserved_orders, reload_duration_minutes)

    summary = {
        "total_vehicles_used": len(used_vehicle_ids),
        "total_trips_used": len(routes),
        "total_stations_served": len(served_order_indices),
        "total_distance_km": round(total_distance_km, 3),
        "total_fuel_delivered_l": int(total_fuel_l),
        "unserved_orders_count": len(unserved_orders),
        "peak_stops_count": peak_stops_count,
        "validation_status": validation["status"],
    }

    return DispatchSolveResult(
        status="COMPLETED",
        solver_status=solver_status,
        runtime_ms=elapsed_ms,
        objective_value=round(float(solution.ObjectiveValue()), 2),
        routes=routes,
        unserved_orders=unserved_orders,
        summary=summary,
        assumptions=assumptions,
        validation=validation,
    )
