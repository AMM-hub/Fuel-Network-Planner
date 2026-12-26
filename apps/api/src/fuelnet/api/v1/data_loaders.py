"""Shared PostGIS data loaders for Phase 2 analytical services (no duplicate SQL)."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from typing import Any

import numpy as np
from sqlalchemy import text
from sqlalchemy.orm import Session

from fuelnet.api.v1.helpers import load_station_pools
from fuelnet.domain.geography.road_graph import DirectedRoadGraph
from fuelnet.services.forecasting import (
    InventoryForecastResult,
    forecast_station_grade_inventory,
)
from fuelnet.services.routing import (
    CompartmentSpec,
    DeliveryOrderSpec,
    VehicleSpec,
    build_trip_leg_configs,
)


def load_demand_cells(session: Session) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            """
            SELECT
                id::text AS id,
                cell_code,
                governorate_code,
                area_km2,
                population_estimate,
                population_density,
                road_exposure_index,
                demand_index,
                confidence,
                ST_X(ST_Centroid(geom)) AS cx,
                ST_Y(ST_Centroid(geom)) AS cy,
                ST_AsGeoJSON(ST_Transform(geom, 4326))::jsonb AS geometry,
                ST_X(ST_Transform(ST_Centroid(geom), 4326)) AS lon,
                ST_Y(ST_Transform(ST_Centroid(geom), 4326)) AS lat
            FROM fnp.demand_cells
            ORDER BY cell_code
            """
        )
    ).mappings().all()
    return [dict(r) for r in rows]


def load_stations_for_analytics(session: Session, scenario_id: str | None = None) -> list[dict[str, Any]]:
    where = "WHERE s.scenario_id = :sid" if scenario_id else ""
    params = {"sid": scenario_id} if scenario_id else {}
    station_rows = session.execute(
        text(
            f"""
            SELECT
                s.id::text AS id,
                s.station_code,
                s.display_name AS name,
                s.cluster_code AS cluster,
                s.governorate_code,
                s.snap_offset_m,
                ST_X(s.geom) AS x,
                ST_Y(s.geom) AS y,
                ST_X(ST_Transform(s.geom, 4326)) AS lon,
                ST_Y(ST_Transform(s.geom, 4326)) AS lat
            FROM fnp.stations s
            {where}
            ORDER BY s.station_code
            """
        ),
        params,
    ).mappings().all()

    if not station_rows:
        return []
    sids = [r["id"] for r in station_rows]
    pools_by_sid = load_station_pools(session, sids)

    # Weekly average litres sold across 90-day synthetic history
    weekly_rows = session.execute(
        text(
            """
            SELECT
                sh.station_id::text AS sid,
                SUM(sh.liters_sold) / NULLIF(COUNT(DISTINCT DATE(sh.hour_start AT TIME ZONE 'Asia/Bahrain')), 0) * 7.0 AS weekly_l
            FROM fnp.station_hourly_grade sh
            WHERE sh.station_id = ANY(CAST(:sids AS uuid[]))
            GROUP BY sh.station_id
            """
        ),
        {"sids": sids},
    ).mappings().all()
    weekly_map = {r["sid"]: float(r["weekly_l"] or 0.0) for r in weekly_rows}

    # Weekday 24h mean arrival rate by grade
    arr_rows = session.execute(
        text(
            """
            SELECT
                sh.station_id::text AS sid,
                EXTRACT(HOUR FROM (sh.hour_start AT TIME ZONE 'Asia/Bahrain'))::int AS hr,
                fg.code AS grade,
                AVG(sh.arrivals_vehicles) AS mean_arr
            FROM fnp.station_hourly_grade sh
            JOIN fnp.fuel_grades fg ON fg.id = sh.fuel_grade_id
            WHERE sh.station_id = ANY(CAST(:sids AS uuid[]))
              AND EXTRACT(DOW FROM (sh.hour_start AT TIME ZONE 'Asia/Bahrain')) NOT IN (5, 6)
            GROUP BY 1, 2, 3
            """
        ),
        {"sids": sids},
    ).mappings().all()
    arr_map: dict[str, list[dict[str, float]]] = {sid: [{} for _ in range(24)] for sid in sids}
    for r in arr_rows:
        arr_map[r["sid"]][int(r["hr"])][r["grade"]] = float(r["mean_arr"])

    result: list[dict[str, Any]] = []
    for st in station_rows:
        pools = pools_by_sid.get(st["id"], [])
        gas_servers = sum(p.effective_servers for p in pools if p.pool_code == "GASOLINE_SHARED")
        diesel_servers = sum(p.effective_servers for p in pools if p.pool_code == "DIESEL_DEDICATED")
        result.append(
            {
                **dict(st),
                "pools": pools,
                "gasoline_servers": gas_servers,
                "diesel_servers": diesel_servers,
                "total_servers": gas_servers + diesel_servers,
                "weekly_liters_sold": weekly_map.get(st["id"], 0.0),
                "weekday_hourly_arrivals": arr_map[st["id"]],
            }
        )
    return result


def compute_all_inventory_forecasts(
    session: Session,
    station_code: str | None = None,
    horizon_hours: int = 36,
    arrival_lead_hours: int = 8,
) -> tuple[str | None, list[InventoryForecastResult]]:
    """Compute deterministic burn-down forecasts and P90 safety stock for all (or one) stations."""
    where = "WHERE UPPER(s.station_code) = UPPER(:code)" if station_code else ""
    params = {"code": station_code} if station_code else {}

    asset_rows = session.execute(
        text(
            f"""
            SELECT
                s.id::text AS sid,
                s.station_code,
                fg.id::text AS gid,
                fg.code AS grade,
                ga.tank_capacity_l,
                ga.safe_fill_ratio,
                ga.safety_stock_ratio
            FROM fnp.stations s
            JOIN fnp.station_grade_assets ga ON ga.station_id = s.id
            JOIN fnp.fuel_grades fg ON fg.id = ga.fuel_grade_id
            {where}
            ORDER BY s.station_code, fg.code
            """
        ),
        params,
    ).mappings().all()

    if not asset_rows:
        return None, []

    sids = sorted({r["sid"] for r in asset_rows})
    latest_rows = session.execute(
        text(
            """
            SELECT DISTINCT ON (station_id, fuel_grade_id)
                station_id::text AS sid,
                fuel_grade_id::text AS gid,
                hour_start,
                stock_close_l
            FROM fnp.station_hourly_grade
            WHERE station_id = ANY(CAST(:sids AS uuid[]))
            ORDER BY station_id, fuel_grade_id, hour_start DESC
            """
        ),
        {"sids": sids},
    ).mappings().all()
    latest_map = {(r["sid"], r["gid"]): (r["hour_start"], float(r["stock_close_l"])) for r in latest_rows}

    cohort_rows = session.execute(
        text(
            """
            SELECT
                station_id::text AS sid,
                fuel_grade_id::text AS gid,
                (EXTRACT(DOW FROM (hour_start AT TIME ZONE 'Asia/Bahrain')) IN (5, 6)) AS is_weekend,
                EXTRACT(HOUR FROM (hour_start AT TIME ZONE 'Asia/Bahrain'))::int AS hr,
                AVG(liters_sold) AS mean_burn
            FROM fnp.station_hourly_grade
            WHERE station_id = ANY(CAST(:sids AS uuid[]))
            GROUP BY 1, 2, 3, 4
            """
        ),
        {"sids": sids},
    ).mappings().all()
    cohort_map: dict[tuple[str, str], dict[tuple[bool, int], float]] = defaultdict(dict)
    for r in cohort_rows:
        cohort_map[(r["sid"], r["gid"])][(bool(r["is_weekend"]), int(r["hr"]))] = float(r["mean_burn"] or 0.0)

    daily_rows = session.execute(
        text(
            """
            SELECT
                station_id::text AS sid,
                fuel_grade_id::text AS gid,
                DATE(hour_start AT TIME ZONE 'Asia/Bahrain') AS d,
                SUM(liters_sold) AS dl
            FROM fnp.station_hourly_grade
            WHERE station_id = ANY(CAST(:sids AS uuid[]))
            GROUP BY 1, 2, 3
            """
        ),
        {"sids": sids},
    ).mappings().all()
    daily_map: dict[tuple[str, str], list[float]] = defaultdict(list)
    for r in daily_rows:
        daily_map[(r["sid"], r["gid"])].append(float(r["dl"] or 0.0))

    forecasts: list[InventoryForecastResult] = []
    as_of_iso: str | None = None
    for a in asset_rows:
        key = (a["sid"], a["gid"])
        if key not in latest_map:
            continue
        as_of_dt, cur_stock = latest_map[key]
        as_of_iso = as_of_dt.isoformat()
        forecasts.append(
            forecast_station_grade_inventory(
                station_code=a["station_code"],
                grade=a["grade"],
                current_stock_l=cur_stock,
                as_of_dt=as_of_dt,
                tank_capacity_l=float(a["tank_capacity_l"]),
                safe_fill_ratio=float(a["safe_fill_ratio"]),
                safety_stock_ratio=float(a["safety_stock_ratio"]),
                hourly_cohort_burn=cohort_map[key],
                daily_burn_totals=daily_map[key],
                horizon_hours=horizon_hours,
                arrival_lead_hours=arrival_lead_hours,
            )
        )
    return as_of_iso, forecasts


def load_fleet_and_depot(session: Session, depot_code: str = "DEPOT-01") -> tuple[dict[str, Any], list[VehicleSpec]]:
    depot = session.execute(
        text(
            """
            SELECT
                id::text AS id,
                depot_code,
                display_name,
                loading_bays,
                reload_duration_minutes,
                ST_X(geom) AS x,
                ST_Y(geom) AS y,
                ST_X(ST_Transform(geom, 4326)) AS lon,
                ST_Y(ST_Transform(geom, 4326)) AS lat
            FROM fnp.depots
            WHERE depot_code = :code
            """
        ),
        {"code": depot_code},
    ).mappings().first()
    if depot is None:
        raise ValueError(f"Depot '{depot_code}' not found")

    v_rows = session.execute(
        text(
            """
            SELECT
                id::text AS id,
                vehicle_code,
                max_stops,
                max_trips_per_shift,
                shift_start,
                shift_end
            FROM fnp.fleet_vehicles
            WHERE depot_id = CAST(:did AS uuid)
            ORDER BY vehicle_code
            """
        ),
        {"did": depot["id"]},
    ).mappings().all()

    c_rows = session.execute(
        text(
            """
            SELECT
                fc.id::text AS cid,
                fc.vehicle_id::text AS vid,
                fc.compartment_number,
                fc.capacity_l,
                ARRAY_AGG(fg.code ORDER BY fg.code) AS allowed_grades
            FROM fnp.fleet_compartments fc
            JOIN fnp.compartment_grade_compatibility cgc ON cgc.compartment_id = fc.id
            JOIN fnp.fuel_grades fg ON fg.id = cgc.fuel_grade_id
            GROUP BY fc.id
            ORDER BY fc.vehicle_id, fc.compartment_number
            """
        )
    ).mappings().all()
    comps_by_vid: dict[str, list[CompartmentSpec]] = defaultdict(list)
    for c in c_rows:
        comps_by_vid[c["vid"]].append(
            CompartmentSpec(
                compartment_id=c["cid"],
                compartment_number=int(c["compartment_number"]),
                capacity_l=int(round(float(c["capacity_l"]))),
                compatible_grades=tuple(str(g) for g in c["allowed_grades"]),
            )
        )

    vehicles: list[VehicleSpec] = []
    for v in v_rows:
        ss = v["shift_start"]
        se = v["shift_end"]
        vehicles.append(
            VehicleSpec(
                vehicle_id=v["id"],
                vehicle_code=v["vehicle_code"],
                max_stops=int(v["max_stops"]),
                max_trips_per_shift=int(v["max_trips_per_shift"]),
                shift_start_min=ss.hour * 60 + ss.minute,
                shift_end_min=se.hour * 60 + se.minute,
                compartments=tuple(comps_by_vid.get(v["id"], [])),
            )
        )
    return dict(depot), vehicles


def build_dispatch_orders_from_forecasts(
    session: Session,
    depot: dict[str, Any],
    forecasts: list[InventoryForecastResult],
    vehicles: list[VehicleSpec],
) -> tuple[list[tuple[float, float]], list[DeliveryOrderSpec]]:
    """Build CVRPTW matrix point list (0=depot) and delivery orders for CRITICAL/SCHEDULE_SOON tanks."""
    # Derive drop ceilings strictly from ACTUAL discrete bound trip-leg capacities so
    # every generated delivery order is physically deliverable on at least 1 trip-leg.
    grouped: dict[str, dict[str, InventoryForecastResult]] = defaultdict(dict)
    for f in forecasts:
        grouped[f.station_code][f.grade] = f

    urgent_codes = [
        code
        for code, gmap in sorted(grouped.items())
        if any(f.alert_status in ("CRITICAL", "SCHEDULE_SOON") for f in gmap.values())
    ]
    if not urgent_codes:
        ranked = sorted(
            grouped.items(),
            key=lambda kv: min((f.time_to_safety_stock_hours if f.time_to_safety_stock_hours is not None else 9999.0) for f in kv[1].values()),
        )
        urgent_codes = [k for k, _ in ranked[:6]]

    approx_totals = {"91": 0, "95": 0, "DIESEL": 0}
    for code in urgent_codes:
        for g in ("91", "95", "DIESEL"):
            fc = grouped[code].get(g)
            if fc and fc.alert_status in ("CRITICAL", "SCHEDULE_SOON"):
                approx_totals[g] += int(round(fc.recommended_delivery_l))
    bound_legs = build_trip_leg_configs(vehicles, approx_totals)
    max_bound_cap = {
        g: max((l.grade_capacities_l[g] for l in bound_legs), default=0)
        for g in ("91", "95", "DIESEL")
    }
    # Largest 3-grade leg ensures multi-grade stops always have >= 1 fitting trip-leg.
    three_grade_legs = [
        l for l in bound_legs
        if all(l.grade_capacities_l[g] > 0 for g in ("91", "95", "DIESEL"))
    ]
    ref_leg = max(
        three_grade_legs,
        key=lambda l: sum(l.grade_capacities_l.values()),
    ) if three_grade_legs else (bound_legs[0] if bound_legs else None)
    drop_ceiling = {
        "91": min(12_000, max_bound_cap["91"]),
        "95": min(10_000, max_bound_cap["95"]),
        "DIESEL": min(8_000, max_bound_cap["DIESEL"]),
    }

    st_rows = session.execute(
        text(
            """
            SELECT id::text AS id, station_code, display_name, ST_X(geom) AS x, ST_Y(geom) AS y
            FROM fnp.stations
            WHERE station_code = ANY(CAST(:codes AS text[]))
            ORDER BY station_code
            """
        ),
        {"codes": urgent_codes},
    ).mappings().all()

    points_xy: list[tuple[float, float]] = [(float(depot["x"]), float(depot["y"]))]
    orders: list[DeliveryOrderSpec] = []

    for idx, st in enumerate(st_rows, start=1):
        code = st["station_code"]
        gmap = grouped[code]
        points_xy.append((float(st["x"]), float(st["y"])))
        statuses = {f.alert_status for f in gmap.values()}
        if "CRITICAL" in statuses:
            urgency = "CRITICAL"
        elif "SCHEDULE_SOON" in statuses:
            urgency = "SCHEDULE_SOON"
        else:
            urgency = "HEALTHY"

        demands: dict[str, int] = {}
        for g in ("91", "95", "DIESEL"):
            fc = gmap.get(g)
            if fc is None or drop_ceiling[g] <= 0:
                continue
            if fc.alert_status in ("CRITICAL", "SCHEDULE_SOON") or (urgency == "HEALTHY" and fc.recommended_delivery_l > 2000):
                raw_drop = max(2000.0, min(fc.recommended_delivery_l, float(drop_ceiling[g]))) if fc.recommended_delivery_l > 500 else 0.0
                if raw_drop > 0.0:
                    demands[g] = int(min(drop_ceiling[g], round(raw_drop / 500.0) * 500))
        # Guarantee every order fits on >= 1 actual bound trip-leg (no unassignable multi-grade combos).
        if demands and ref_leg and not any(
            all(demands.get(g, 0) <= l.grade_capacities_l[g] for g in ("91", "95", "DIESEL"))
            for l in bound_legs
        ):
            for g in list(demands.keys()):
                capped = min(demands[g], (ref_leg.grade_capacities_l[g] // 500) * 500)
                if capped > 0:
                    demands[g] = capped
                else:
                    del demands[g]
        if not demands:
            continue
        orders.append(
            DeliveryOrderSpec(
                station_id=st["id"],
                station_code=code,
                station_name=st["display_name"],
                point_index=idx,
                demands_l=demands,
                urgency=urgency,
                window_start_min=5 * 60,
                window_end_min=19 * 60,
                service_duration_min=25,
            )
        )
    return points_xy, orders
