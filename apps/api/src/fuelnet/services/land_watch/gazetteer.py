"""Deterministic Bahrain area gazetteer & PostGIS/SCC nearest-station lookup (Adjustment #3).

Returns None cleanly when an article's area is not present in the gazetteer — NEVER
guesses or defaults to a random station.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pyproj import Transformer
from sqlalchemy import text
from sqlalchemy.orm import Session

from fuelnet.api.v1.helpers import load_station_pools
from fuelnet.domain.geography.road_graph import (
    DEFAULT_LOCAL_ACCESS_SPEED_KPH,
    DEFAULT_URBAN_CONGESTION_MULTIPLIER,
    DirectedRoadGraph,
)
from fuelnet.services.queueing import evaluate_station_pools

_TO_UTM = Transformer.from_crs("EPSG:4326", "EPSG:32639", always_xy=True).transform

# Canonical Bahrain area reference coordinates (lon, lat) — never real fuel station sites.
BAHRAIN_AREA_GAZETTEER: dict[str, tuple[str, float, float]] = {
    "manama": ("Manama", 50.5860, 26.2285),
    "seef": ("Seef", 50.5380, 26.2360),
    "juffair": ("Juffair", 50.6080, 26.2140),
    "salmabad": ("Salmabad", 50.5280, 26.1850),
    "tubli": ("Tubli", 50.5560, 26.1910),
    "isa town": ("Isa Town", 50.5470, 26.1730),
    "sanad": ("Sanad", 50.5790, 26.1560),
    "sitra": ("Sitra", 50.6140, 26.1560),
    "al aker": ("Al Aker", 50.6050, 26.1400),
    "muharraq": ("Muharraq", 50.6119, 26.2572),
    "hidd": ("Hidd", 50.6540, 26.2450),
    "diyar al muharraq": ("Diyar Al Muharraq", 50.6460, 26.2860),
    "amwaj": ("Amwaj", 50.6620, 26.2880),
    "budaiya": ("Budaiya", 50.4530, 26.2160),
    "saar": ("Saar", 50.4830, 26.1960),
    "janabiya": ("Janabiya", 50.4660, 26.1820),
    "hamad town": ("Hamad Town", 50.5060, 26.1150),
    "salman town": ("Salman Town", 50.4820, 26.2310),
    "riffa": ("Riffa", 50.5550, 26.1300),
    "east riffa": ("East Riffa", 50.5680, 26.1260),
    "askar": ("Askar", 50.6150, 26.0540),
    "zallaq": ("Zallaq", 50.4840, 26.0490),
    "sakhir": ("Sakhir", 50.5110, 26.0320),
    "durrat al bahrain": ("Durrat Al Bahrain", 50.6040, 25.8400),
}


@dataclass(frozen=True)
class NearestStationMatch:
    canonical_area: str | None
    lon: float | None
    lat: float | None
    x: float | None
    y: float | None
    nearest_station_id: str | None
    nearest_overloaded_station_id: str | None
    distance_to_station_km: float | None


def lookup_area_coords(area: str | None) -> tuple[str, float, float] | None:
    """Return (canonical_area_name, lon, lat) if area is in Bahrain gazetteer, else None."""
    if not area:
        return None
    norm = area.strip().lower()
    if norm in BAHRAIN_AREA_GAZETTEER:
        return BAHRAIN_AREA_GAZETTEER[norm]
    # Substring scan preferring longest canonical area name (e.g., 'east riffa' before 'riffa').
    for key in sorted(BAHRAIN_AREA_GAZETTEER.keys(), key=len, reverse=True):
        if key in norm:
            return BAHRAIN_AREA_GAZETTEER[key]
    return None


def extract_area_from_text(text_content: str) -> str | None:
    low = (text_content or "").lower()
    for key in sorted(BAHRAIN_AREA_GAZETTEER.keys(), key=len, reverse=True):
        if key in low:
            return BAHRAIN_AREA_GAZETTEER[key][0]
    return None


def resolve_nearest_stations(
    session: Session,
    graph: DirectedRoadGraph | None,
    area: str | None,
) -> NearestStationMatch:
    """Deterministically resolve nearest station & nearest overloaded station (never LLM)."""
    matched = lookup_area_coords(area)
    if matched is None:
        return NearestStationMatch(None, None, None, None, None, None, None, None)

    canon_area, lon, lat = matched
    x, y = _TO_UTM(lon, lat)

    rows = session.execute(
        text(
            """
            SELECT id::text AS id, station_code, ST_X(geom) AS sx, ST_Y(geom) AS sy,
                   ST_Distance(geom, ST_SetSRID(ST_MakePoint(:x, :y), 32639)) / 1000.0 AS straight_km
            FROM fnp.stations
            ORDER BY straight_km ASC
            """
        ),
        {"x": x, "y": y},
    ).mappings().all()
    if not rows:
        return NearestStationMatch(canon_area, lon, lat, x, y, None, None, None)

    sids = [r["id"] for r in rows]
    pools_by_sid = load_station_pools(session, sids)

    # Identify overloaded stations (weekday peak utilization > 0.85 or UNSTABLE)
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
              AND EXTRACT(HOUR FROM (sh.hour_start AT TIME ZONE 'Asia/Bahrain')) IN (7, 8, 17, 18)
            GROUP BY 1, 2, 3
            """
        ),
        {"sids": sids},
    ).mappings().all()
    arr_map: dict[str, dict[int, dict[str, float]]] = {}
    for ar in arr_rows:
        arr_map.setdefault(ar["sid"], {}).setdefault(int(ar["hr"]), {})[ar["grade"]] = float(ar["mean_arr"])

    overloaded_sids: set[str] = set()
    for sid in sids:
        pools = pools_by_sid.get(sid, [])
        if not pools:
            continue
        for hr_arr in arr_map.get(sid, {}).values():
            q = evaluate_station_pools(pools, hr_arr, active_grade_filter="ALL")
            if q.queue_state == "UNSTABLE" or (q.utilization is not None and q.utilization > 0.85):
                overloaded_sids.add(sid)
                break

    # Compute road distance via SCC graph when loaded; else straight-line PostGIS distance.
    dist_by_sid: dict[str, float] = {}
    if graph is not None and graph.is_loaded:
        pts = [(float(x), float(y))] + [(float(r["sx"]), float(r["sy"])) for r in rows]
        _, d_mat = graph.pair_time_and_distance_matrices_xy(
            pts,
            congestion_multiplier=DEFAULT_URBAN_CONGESTION_MULTIPLIER,
            local_access_speed_kph=DEFAULT_LOCAL_ACCESS_SPEED_KPH,
        )
        for idx, r in enumerate(rows, start=1):
            dist_by_sid[r["id"]] = float(d_mat[0, idx])
    else:
        for r in rows:
            dist_by_sid[r["id"]] = float(r["straight_km"])

    nearest_sid = min(sids, key=lambda sid: dist_by_sid[sid])
    overloaded_candidates = [sid for sid in sids if sid in overloaded_sids]
    nearest_overloaded = (
        min(overloaded_candidates, key=lambda sid: dist_by_sid[sid])
        if overloaded_candidates
        else None
    )
    reported_sid = nearest_overloaded or nearest_sid
    return NearestStationMatch(
        canonical_area=canon_area,
        lon=lon,
        lat=lat,
        x=x,
        y=y,
        nearest_station_id=nearest_sid,
        nearest_overloaded_station_id=nearest_overloaded,
        distance_to_station_km=round(dist_by_sid[reported_sid], 2),
    )
