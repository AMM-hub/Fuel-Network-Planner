"""Deterministic synthetic demo baseline generator (Phase 1).

Generates a reproducible Bahrain-wide synthetic fuel network dataset anchored to
real OSM road geometry (never real fuel-station locations, per AD-001):
  - 4 Bahrain governorate reference polygons (EPSG:32639)
  - Bahrain-wide ~500m hexagonal demand cells with synthetic governorate disaggregation
  - 24 fictional stations across 3 showcase clusters (8 per cluster), snapped to real roads
  - Shared multi-grade gasoline pool (91/95) + dedicated Diesel pool (AD-006)
  - 90 days x 24 hours x 3 grades = 155,520 hourly mass-balanced synthetic records
  - 1 fictional central depot + 5 multi-compartment tankers (AD-004)
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import random
import uuid
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pyproj import Transformer
from shapely.geometry import Polygon, mapping, shape
from shapely.ops import transform as shapely_transform
from shapely.ops import unary_union
from sqlalchemy import text
from sqlalchemy.orm import Session

from fuelnet.domain.geography.snapping import snap_point_to_road

GENERATOR_VERSION = "1.2.0"
SCENARIO_NAMESPACE = uuid.UUID("7f3d4c2a-91b0-4e8e-b752-5f6c1a2d9001")
LOCAL_TZ = ZoneInfo("Asia/Bahrain")

GRADES: tuple[tuple[str, str], ...] = (
    ("91", "Gasoline 91"),
    ("95", "Gasoline 95"),
    ("DIESEL", "Diesel"),
)

ROAD_EXPOSURE_WEIGHTS: dict[str, float] = {
    "motorway": 1.00,
    "motorway_link": 0.90,
    "trunk": 0.90,
    "trunk_link": 0.80,
    "primary": 0.75,
    "primary_link": 0.65,
    "secondary": 0.55,
    "secondary_link": 0.48,
    "tertiary": 0.35,
    "tertiary_link": 0.30,
    "residential": 0.15,
    "service": 0.05,
}

# Fictional showcase cluster seeds in Bahrain (NEVER sourced from real fuel stations).
CLUSTER_CONFIGS: dict[str, dict[str, Any]] = {
    "OVERLOADED_HIGHWAY_HUB": {
        "display_name": "Overloaded Highway Hub",
        "center": (50.562, 26.200),
        "spread_lon": 0.022,
        "spread_lat": 0.016,
        "base_arrival_range": (38.0, 52.0),
        "gasoline_servers": [4, 5, 5, 6, 6, 6, 7, 7],
        "diesel_servers": 2,
        "mean_gas_service_min": 7.8,
        "mean_diesel_service_min": 9.2,
    },
    "UNDERSERVED_NEW_GROWTH_ZONE": {
        "display_name": "Underserved New Growth Zone",
        "center": (50.640, 26.256),
        "spread_lon": 0.024,
        "spread_lat": 0.022,
        "base_arrival_range": (21.0, 31.0),
        "gasoline_servers": [5, 5, 6, 6, 6, 6, 7, 7],
        "diesel_servers": 2,
        "mean_gas_service_min": 7.4,
        "mean_diesel_service_min": 8.8,
    },
    "LOW_DEMAND_QUIET_AREA": {
        "display_name": "Low-Demand Quiet Area",
        "center": (50.525, 26.062),
        "spread_lon": 0.032,
        "spread_lat": 0.040,
        "base_arrival_range": (6.5, 13.0),
        "gasoline_servers": [5, 5, 6, 6, 6, 6, 6, 7],
        "diesel_servers": 2,
        "mean_gas_service_min": 7.0,
        "mean_diesel_service_min": 8.5,
    },
}

LITERS_PER_VEHICLE: dict[str, float] = {
    "91": 34.0,
    "95": 31.0,
    "DIESEL": 68.0,
}

# Fictional Bahrain multi-compartment tanker fleet (AD-004: 20k-36k L, 3-4 compartments, 2-3 trips/shift).
FLEET_SPECS: list[dict[str, Any]] = [
    {
        "vehicle_code": "TANKER-001",
        "max_stops": 5,
        "max_trips_per_shift": 3,
        "shift_start": time(5, 0),
        "shift_end": time(17, 0),
        "compartments": [
            (1, 8000, ("91", "95")),
            (2, 6000, ("91", "95")),
            (3, 6000, ("DIESEL",)),
        ],
    },
    {
        "vehicle_code": "TANKER-002",
        "max_stops": 6,
        "max_trips_per_shift": 3,
        "shift_start": time(6, 0),
        "shift_end": time(18, 0),
        "compartments": [
            (1, 8000, ("91", "95")),
            (2, 8000, ("91", "95")),
            (3, 8000, ("95", "DIESEL")),
        ],
    },
    {
        "vehicle_code": "TANKER-003",
        "max_stops": 6,
        "max_trips_per_shift": 2,
        "shift_start": time(5, 30),
        "shift_end": time(17, 30),
        "compartments": [
            (1, 8000, ("91", "95")),
            (2, 7000, ("91", "95")),
            (3, 7000, ("95", "DIESEL")),
            (4, 6000, ("DIESEL",)),
        ],
    },
    {
        "vehicle_code": "TANKER-004",
        "max_stops": 7,
        "max_trips_per_shift": 2,
        "shift_start": time(7, 0),
        "shift_end": time(19, 0),
        "compartments": [
            (1, 10000, ("91", "95")),
            (2, 8000, ("91", "95")),
            (3, 7000, ("95",)),
            (4, 7000, ("DIESEL",)),
        ],
    },
    {
        "vehicle_code": "TANKER-005",
        "max_stops": 7,
        "max_trips_per_shift": 2,
        "shift_start": time(4, 30),
        "shift_end": time(16, 30),
        "compartments": [
            (1, 10000, ("91", "95")),
            (2, 10000, ("91", "95")),
            (3, 8000, ("95", "DIESEL")),
            (4, 8000, ("DIESEL",)),
        ],
    },
]

_TO_UTM = Transformer.from_crs("EPSG:4326", "EPSG:32639", always_xy=True).transform


def det_uuid(kind: str, key: str, seed: int) -> uuid.UUID:
    return uuid.uuid5(SCENARIO_NAMESPACE, f"{GENERATOR_VERSION}:{seed}:{kind}:{key}")


def hour_demand_factor(hour: int, is_weekend: bool, day_index: int) -> float:
    """Deterministic Bahrain local-time commuter profile (Fri/Sat weekend)."""
    if not is_weekend:
        morning = 0.72 * math.exp(-((hour - 7.5) / 1.9) ** 2)
        midday = 0.24 * math.exp(-((hour - 13.0) / 3.4) ** 2)
        afternoon = 0.62 * math.exp(-((hour - 17.0) / 2.2) ** 2)
        evening = 0.22 * math.exp(-((hour - 20.5) / 2.1) ** 2)
        base = 0.14 + morning + midday + afternoon + evening
    else:
        late_morning = 0.42 * math.exp(-((hour - 10.5) / 2.6) ** 2)
        afternoon = 0.44 * math.exp(-((hour - 16.5) / 2.8) ** 2)
        evening = 0.34 * math.exp(-((hour - 21.0) / 2.4) ** 2)
        base = 0.12 + late_morning + afternoon + evening
    seasonal = 1.0 + 0.04 * math.sin((2.0 * math.pi * day_index) / 90.0)
    return base * seasonal


@dataclass(frozen=True)
class SyntheticStationSpec:
    id: str
    station_code: str
    display_name: str
    cluster_code: str
    longitude: float
    latitude: float
    gasoline_servers: int
    diesel_servers: int
    mean_gasoline_service_minutes: float
    mean_diesel_service_minutes: float
    base_arrivals_per_hour: float
    grade_mix: dict[str, float]
    tank_capacities_l: dict[str, float]
    opening_hours: dict[str, Any]
    is_synthetic: bool = True


def build_synthetic_dataset(
    seed: int = 42017,
    start: str = "2026-01-05",
    days: int = 90,
    stations_count: int = 24,
) -> tuple[list[SyntheticStationSpec], list[dict[str, Any]], dict[str, Any]]:
    """Pure in-memory deterministic generator (used by both DB seeder and unit tests)."""
    if days <= 0 or stations_count <= 0 or stations_count % 3 != 0:
        raise ValueError("days must be > 0 and stations_count must be a positive multiple of 3")

    per_cluster = stations_count // 3
    rng = random.Random(seed)
    start_d = date.fromisoformat(start)
    stations: list[SyntheticStationSpec] = []
    hourly_rows: list[dict[str, Any]] = []
    dataset_hasher = hashlib.sha256()

    station_idx = 1
    for cluster_code, cfg in CLUSTER_CONFIGS.items():
        lon0, lat0 = cfg["center"]
        spread_lon = cfg["spread_lon"]
        spread_lat = cfg["spread_lat"]
        lo_arr, hi_arr = cfg["base_arrival_range"]
        gas_servers_list = cfg["gasoline_servers"]

        for local_i in range(per_cluster):
            code = f"SYN-{station_idx:03d}"
            # Spread fictional candidates across a grid + deterministic jitter within the cluster.
            gx = (local_i % 4) - 1.5
            gy = (local_i // 4) - 0.5
            lon = lon0 + gx * (spread_lon / 2.2) + rng.uniform(-0.0025, 0.0025)
            lat = lat0 + gy * (spread_lat / 1.5) + rng.uniform(-0.0020, 0.0020)

            gas_servers = gas_servers_list[local_i % len(gas_servers_list)]
            diesel_servers = int(cfg["diesel_servers"])
            if cluster_code == "OVERLOADED_HIGHWAY_HUB" and local_i == 0:
                # Guarantee a clearly overloaded central hub station (UNSTABLE during peak).
                base_arr = 46.5
                gas_servers = 4
            elif cluster_code == "OVERLOADED_HIGHWAY_HUB" and local_i == 1:
                base_arr = 43.0
                gas_servers = 5
            else:
                base_arr = rng.uniform(lo_arr, hi_arr)

            mean_gas_min = round(cfg["mean_gas_service_min"] + rng.uniform(-0.4, 0.45), 3)
            mean_diesel_min = round(cfg["mean_diesel_service_min"] + rng.uniform(-0.4, 0.5), 3)

            share_91 = round(rng.uniform(0.51, 0.58), 3)
            share_diesel = round(rng.uniform(0.08, 0.14), 3)
            share_95 = round(1.0 - share_91 - share_diesel, 3)
            grade_mix = {"91": share_91, "95": share_95, "DIESEL": share_diesel}

            tank_caps = {
                "91": 70000.0 if cluster_code != "LOW_DEMAND_QUIET_AREA" else 45000.0,
                "95": 55000.0 if cluster_code != "LOW_DEMAND_QUIET_AREA" else 35000.0,
                "DIESEL": 45000.0 if cluster_code != "LOW_DEMAND_QUIET_AREA" else 30000.0,
            }
            opening_hours = {"days": [0, 1, 2, 3, 4, 5, 6], "open": "05:00", "close": "01:00", "tz": "Asia/Bahrain"}

            spec = SyntheticStationSpec(
                id=str(det_uuid("station", code, seed)),
                station_code=code,
                display_name=f"Synthetic Station {station_idx:02d}",
                cluster_code=cluster_code,
                longitude=round(lon, 6),
                latitude=round(lat, 6),
                gasoline_servers=gas_servers,
                diesel_servers=diesel_servers,
                mean_gasoline_service_minutes=mean_gas_min,
                mean_diesel_service_minutes=mean_diesel_min,
                base_arrivals_per_hour=round(base_arr, 3),
                grade_mix=grade_mix,
                tank_capacities_l=tank_caps,
                opening_hours=opening_hours,
            )
            stations.append(spec)

            gas_cap = gas_servers * (60.0 / mean_gas_min)
            diesel_cap = diesel_servers * (60.0 / mean_diesel_min)
            safe_fill = 0.90
            stock = {g: round(tank_caps[g] * rng.uniform(0.58, 0.80), 2) for g, _ in GRADES}

            for day in range(days):
                current_d = start_d + timedelta(days=day)
                is_weekend = current_d.weekday() in (4, 5)  # Friday/Saturday in Bahrain
                for hour in range(24):
                    local_dt = datetime(current_d.year, current_d.month, current_d.day, hour, 0, tzinfo=LOCAL_TZ)
                    factor = hour_demand_factor(hour, is_weekend, day)
                    noise = rng.uniform(0.93, 1.07)
                    total_arr = max(0.0, base_arr * factor * noise)
                    arr_gas_total = total_arr * (grade_mix["91"] + grade_mix["95"])
                    gas_served_ratio = 1.0 if arr_gas_total <= 0 else min(1.0, gas_cap / arr_gas_total)

                    for grade_code, _ in GRADES:
                        arr = round(total_arr * grade_mix[grade_code], 3)
                        if grade_code in ("91", "95"):
                            served = round(arr * gas_served_ratio, 3)
                        else:
                            diesel_ratio = 1.0 if arr <= 0 else min(1.0, diesel_cap / arr)
                            served = round(arr * diesel_ratio, 3)

                        max_stock = tank_caps[grade_code] * safe_fill
                        stock_open = stock[grade_code]
                        desired_liters = round(served * LITERS_PER_VEHICLE[grade_code], 2)

                        # Deterministic synthetic replenishment when below 22% of capacity,
                        # capped strictly to available ullage so stock never exceeds safe fill.
                        # Suppress automatic synthetic top-ups in the final 24h for high-burn/growth
                        # clusters so the end-of-horizon snapshot exhibits realistic pre-dispatch
                        # CRITICAL (<12h) and SCHEDULE_SOON (12-24h) inventory alerts.
                        suppress_final_replenish = (
                            days >= 14
                            and day >= days - 2
                            and station_idx in (1, 2, 3, 4, 6, 8, 9, 10, 13, 14, 15)
                        )
                        delivery = 0.0
                        if (
                            not suppress_final_replenish
                            and stock_open < tank_caps[grade_code] * 0.22
                            and hour in (2, 3, 4, 10, 11, 22, 23)
                        ):
                            ullage = max(0.0, max_stock - stock_open)
                            delivery = round(min(ullage, max(0.0, tank_caps[grade_code] * 0.50)), 2)

                        available = stock_open + delivery
                        liters_sold = round(min(available, desired_liters), 2)
                        stock_close = round(max(0.0, available - liters_sold), 2)
                        stock[grade_code] = stock_close

                        row = {
                            "station_code": code,
                            "fuel_grade": grade_code,
                            "hour_start": local_dt.isoformat(),
                            "arrivals_vehicles": arr,
                            "served_vehicles": served,
                            "liters_sold": liters_sold,
                            "stock_open_l": round(stock_open, 2),
                            "delivery_liters": delivery,
                            "stock_close_l": stock_close,
                            "synthetic": True,
                        }
                        hourly_rows.append(row)
                        dataset_hasher.update(
                            f"{code}|{grade_code}|{row['hour_start']}|{arr:.3f}|{served:.3f}|"
                            f"{liters_sold:.2f}|{stock_open:.2f}|{delivery:.2f}|{stock_close:.2f}\n".encode("utf-8")
                        )

            station_idx += 1

    config_payload = {
        "seed": seed,
        "start": start,
        "days": days,
        "stations_count": stations_count,
        "generator_version": GENERATOR_VERSION,
        "timezone": "Asia/Bahrain",
        "grades": [g for g, _ in GRADES],
        "clusters": sorted(CLUSTER_CONFIGS.keys()),
    }
    config_hash = hashlib.sha256(json.dumps(config_payload, sort_keys=True).encode("utf-8")).hexdigest()
    dataset_hash = dataset_hasher.hexdigest()

    manifest = {
        **config_payload,
        "scenario_id": f"demo-{seed}",
        "station_count": len(stations),
        "hourly_grade_rows": len(hourly_rows),
        "config_hash": config_hash,
        "dataset_hash": dataset_hash,
        "is_synthetic": True,
    }
    return stations, hourly_rows, manifest


def _make_hex_grid(bounds: tuple[float, float, float, float], edge_m: float = 750.0) -> list[Polygon]:
    minx, miny, maxx, maxy = bounds
    dx = 1.5 * edge_m
    dy = math.sqrt(3.0) * edge_m
    polys: list[Polygon] = []
    col = 0
    x = minx - edge_m
    while x <= maxx + edge_m:
        y_offset = (dy / 2.0) if (col % 2 == 1) else 0.0
        y = miny - edge_m + y_offset
        while y <= maxy + edge_m:
            pts = [
                (
                    x + edge_m * math.cos(math.radians(60 * k)),
                    y + edge_m * math.sin(math.radians(60 * k)),
                )
                for k in range(6)
            ]
            polys.append(Polygon(pts))
            y += dy
        x += dx
        col += 1
    return polys


def _percentile_ranks(values: list[float]) -> list[float]:
    n = len(values)
    if n == 0:
        return []
    if n == 1:
        return [0.5]
    indexed = sorted(enumerate(values), key=lambda pair: pair[1])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg_rank = ((i + j) / 2.0) / (n - 1)
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg_rank
        i = j + 1
    return ranks


def seed_demo_to_db(
    session: Session,
    data_dir: Path,
    seed: int = 42017,
    start: str = "2026-01-05",
    days: int = 90,
    stations_count: int = 24,
    reset: bool = False,
) -> dict[str, Any]:
    """Load real OSM roads, governorates, hex cells, and full deterministic demo into PostGIS."""
    roads_path = data_dir / "osm" / "processed" / "bahrain_roads.geojson"
    roads_manifest_path = data_dir / "osm" / "processed" / "manifest.json"
    gov_path = data_dir / "public" / "bahrain" / "governorates.geojson"

    if not roads_path.exists():
        raise FileNotFoundError(
            f"Packaged Bahrain OSM road file missing at {roads_path}. "
            "Run `python -m fuelnet.cli fetch-osm` first."
        )
    if not gov_path.exists():
        raise FileNotFoundError(f"Governorate polygons missing at {gov_path}.")

    if reset:
        session.execute(
            text(
                """
                TRUNCATE TABLE
                    fnp.zoning_reviews,
                    fnp.land_signals,
                    fnp.ingested_articles,
                    fnp.news_sources,
                    fnp.simulation_scenarios,
                    fnp.dispatch_compartment_loads,
                    fnp.dispatch_deliveries,
                    fnp.dispatch_stops,
                    fnp.dispatch_routes,
                    fnp.dispatch_runs,
                    fnp.compartment_grade_compatibility,
                    fnp.fleet_compartments,
                    fnp.fleet_vehicles,
                    fnp.depots,
                    fnp.station_hourly_grade,
                    fnp.station_grade_assets,
                    fnp.station_service_pools,
                    fnp.stations,
                    fnp.demand_cells,
                    fnp.road_segments,
                    fnp.road_nodes,
                    fnp.governorates,
                    fnp.scenario_definitions,
                    fnp.model_runs,
                    fnp.data_sources,
                    fnp.fuel_grades
                RESTART IDENTITY CASCADE
                """
            )
        )
        session.commit()

    # 1. Fuel grades
    grade_ids: dict[str, uuid.UUID] = {}
    for code, display_name in GRADES:
        gid = det_uuid("grade", code, seed)
        grade_ids[code] = gid
        session.execute(
            text(
                """
                INSERT INTO fnp.fuel_grades (id, code, display_name)
                VALUES (:id, :code, :display_name)
                ON CONFLICT (code) DO UPDATE SET display_name = EXCLUDED.display_name
                """
            ),
            {"id": gid, "code": code, "display_name": display_name},
        )

    # 2. Data sources & provenance
    roads_manifest = json.loads(roads_manifest_path.read_text(encoding="utf-8")) if roads_manifest_path.exists() else {}
    osm_source_id = det_uuid("source", "osm_bahrain_roads", seed)
    gov_source_id = det_uuid("source", "bahrain_governorates_ref", seed)
    synth_source_id = det_uuid("source", "synthetic_demo_baseline", seed)

    gov_bytes = gov_path.read_bytes()
    gov_hash = hashlib.sha256(gov_bytes).hexdigest()

    for src in (
        {
            "id": osm_source_id,
            "source_key": "osm_bahrain_roads",
            "source_url": roads_manifest.get("source_url", "https://overpass-api.de/api/interpreter"),
            "source_type": "OPEN_STREET_MAP",
            "license_label": "ODbL 1.0",
            "attribution_text": "© OpenStreetMap contributors",
            "spatial_resolution": "directed_road_segments",
            "fetched_at": roads_manifest.get("fetched_at"),
            "content_hash": roads_manifest.get("content_hash"),
        },
        {
            "id": gov_source_id,
            "source_key": "bahrain_governorates_ref",
            "source_url": "https://www.geoboundaries.org/api/current/gbOpen/BHR/ADM1/",
            "source_type": "OPEN_STREET_MAP",
            "license_label": "ODbL 1.0",
            "attribution_text": "geoBoundaries gbOpen BHR ADM1 · © OpenStreetMap contributors (ODbL 1.0)",
            "spatial_resolution": "governorate_polygons",
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "content_hash": gov_hash,
        },
        {
            "id": synth_source_id,
            "source_key": "synthetic_demo_baseline",
            "source_url": None,
            "source_type": "SYNTHETIC",
            "license_label": "Synthetic Demo Data",
            "attribution_text": "Fuel Network Planner synthetic operational baseline",
            "spatial_resolution": "station_grade_hour",
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "content_hash": None,
        },
    ):
        session.execute(
            text(
                """
                INSERT INTO fnp.data_sources (
                    id, source_key, source_url, source_type, license_label,
                    attribution_text, spatial_resolution, fetched_at, content_hash
                )
                VALUES (
                    :id, :source_key, :source_url, :source_type, :license_label,
                    :attribution_text, :spatial_resolution, :fetched_at, :content_hash
                )
                ON CONFLICT (source_key) DO UPDATE SET
                    source_url = EXCLUDED.source_url,
                    source_type = EXCLUDED.source_type,
                    license_label = EXCLUDED.license_label,
                    attribution_text = EXCLUDED.attribution_text,
                    content_hash = EXCLUDED.content_hash,
                    fetched_at = EXCLUDED.fetched_at
                """
            ),
            src,
        )

    # 3. Governorates (EPSG:32639)
    gov_fc = json.loads(gov_bytes.decode("utf-8"))
    gov_polys_32639: list[tuple[str, float, Any]] = []
    for feat in gov_fc["features"]:
        props = feat["properties"]
        code = props["code"]
        is_synth_boundary = bool(props.get("is_synthetic_boundary", False))
        geom_32639 = shapely_transform(_TO_UTM, shape(feat["geometry"]))
        gov_polys_32639.append((code, float(props["population_reference"]), geom_32639))
        session.execute(
            text(
                """
                INSERT INTO fnp.governorates (
                    code, display_name, population_reference, population_source_id,
                    is_synthetic_boundary, geom
                )
                VALUES (
                    :code, :display_name, :pop, :src_id, :is_synth,
                    ST_Multi(ST_GeomFromText(:wkt, 32639))
                )
                ON CONFLICT (code) DO UPDATE SET
                    display_name = EXCLUDED.display_name,
                    population_reference = EXCLUDED.population_reference,
                    is_synthetic_boundary = EXCLUDED.is_synthetic_boundary,
                    geom = EXCLUDED.geom
                """
            ),
            {
                "code": code,
                "display_name": props["display_name"],
                "pop": props["population_reference"],
                "src_id": gov_source_id,
                "is_synth": is_synth_boundary,
                "wkt": geom_32639.wkt,
            },
        )
    session.commit()

    # 4. OSM roads -> road_nodes + road_segments via COPY for speed
    roads_fc = json.loads(roads_path.read_text(encoding="utf-8"))
    nodes_seen: dict[int, tuple[float, float]] = {}
    seg_records: list[tuple[Any, ...]] = []
    for feat in roads_fc["features"]:
        props = feat["properties"]
        coords = feat["geometry"]["coordinates"]
        geom_32639 = shapely_transform(_TO_UTM, shape(feat["geometry"]))
        if not geom_32639.is_valid or geom_32639.length < 1.0:
            continue
        from_id = int(props["from_node_id"])
        to_id = int(props["to_node_id"])
        if from_id not in nodes_seen:
            fx, fy = _TO_UTM(coords[0][0], coords[0][1])
            nodes_seen[from_id] = (fx, fy)
        if to_id not in nodes_seen:
            tx, ty = _TO_UTM(coords[-1][0], coords[-1][1])
            nodes_seen[to_id] = (tx, ty)
        seg_records.append(
            (
                str(osm_source_id),
                props.get("source_feature_id"),
                from_id,
                to_id,
                props["road_class"],
                props.get("road_name"),
                props["speed_kph"],
                props["length_m"],
                props["one_way"],
                "t" if props["truck_access"] else "f",
                f"SRID=32639;{geom_32639.wkt}",
            )
        )

    raw_conn = session.connection().connection.driver_connection
    with raw_conn.cursor() as cur:
        with cur.copy("COPY fnp.road_nodes (id, geom) FROM STDIN") as copy:
            for nid, (x, y) in nodes_seen.items():
                copy.write_row((nid, f"SRID=32639;POINT({x} {y})"))
        with cur.copy(
            """
            COPY fnp.road_segments (
                source_id, source_feature_id, from_node_id, to_node_id,
                road_class, road_name, speed_kph, length_m, one_way, truck_access, geom
            ) FROM STDIN
            """
        ) as copy:
            for rec in seg_records:
                copy.write_row(rec)
    session.commit()

    # 5. Demand cells (road/causeway-connected Bahrain hex grid clipped to real coastline; excludes Hawar Islands)
    gov_polys_for_cells: list[tuple[str, float, Any]] = []
    for code, pop, g in gov_polys_32639:
        parts = list(g.geoms) if g.geom_type == "MultiPolygon" else [g]
        connected_parts = [p for p in parts if p.bounds[3] > 2852000.0]
        if connected_parts:
            gov_polys_for_cells.append((code, pop, unary_union(connected_parts)))

    all_gov_union = unary_union([g for _, _, g in gov_polys_for_cells])
    raw_hexes = _make_hex_grid(all_gov_union.bounds, edge_m=750.0)
    cell_records: list[dict[str, Any]] = []
    gov_areas: dict[str, float] = {code: geom.area / 1_000_000.0 for code, _, geom in gov_polys_for_cells}
    gov_pops: dict[str, float] = {code: pop for code, pop, _ in gov_polys_for_cells}

    hex_idx = 1
    for hx in raw_hexes:
        if not hx.intersects(all_gov_union):
            continue
        clipped = hx.intersection(all_gov_union)
        if clipped.is_empty or clipped.area < 15_000.0:
            continue
        # Keep largest Polygon part if clipped into MultiPolygon to satisfy Polygon column.
        if clipped.geom_type == "MultiPolygon":
            clipped = max(clipped.geoms, key=lambda g: g.area)
        if clipped.geom_type != "Polygon" or not clipped.is_valid:
            continue
        area_km2 = clipped.area / 1_000_000.0
        rep_pt = clipped.representative_point()
        assigned_gov = "SOUTHERN"
        for code, _, ggeom in gov_polys_for_cells:
            if ggeom.contains(rep_pt):
                assigned_gov = code
                break
        # Simple uniform governorate disaggregation baseline for Phase 1.
        pop_est = gov_pops[assigned_gov] * (area_km2 / max(gov_areas[assigned_gov], 1e-6))
        cell_records.append(
            {
                "id": det_uuid("demand_cell", f"HEX-{hex_idx:04d}", seed),
                "cell_code": f"HEX-{hex_idx:04d}",
                "governorate_code": assigned_gov,
                "area_km2": round(area_km2, 5),
                "population_estimate": round(pop_est, 2),
                "population_density": round(pop_est / max(area_km2, 1e-6), 4),
                "wkt": clipped.wkt,
            }
        )
        hex_idx += 1

    raw_conn_cells = session.connection().connection.driver_connection
    with raw_conn_cells.cursor() as cur:
        with cur.copy(
            """
            COPY fnp.demand_cells (
                id, cell_code, governorate_code, area_km2, population_estimate,
                population_method, population_source_id, population_density,
                road_exposure_index, demand_index, confidence, geom
            ) FROM STDIN
            """
        ) as copy:
            for c in cell_records:
                copy.write_row(
                    (
                        str(c["id"]),
                        c["cell_code"],
                        c["governorate_code"],
                        c["area_km2"],
                        c["population_estimate"],
                        "SYNTHETIC_GOVERNORATE_DISAGGREGATION",
                        str(gov_source_id),
                        c["population_density"],
                        0.0,
                        0.0,
                        0.45,
                        f"SRID=32639;{c['wkt']}",
                    )
                )
    session.commit()

    # Compute weighted road exposure per cell in PostGIS (Phase 1 stores index for Phase 2 readiness).
    exposure_rows = session.execute(
        text(
            """
            SELECT
                dc.id,
                dc.population_density,
                COALESCE(SUM(
                    (ST_Length(ST_Intersection(rs.geom, dc.geom)) / 1000.0) *
                    CASE rs.road_class
                        WHEN 'motorway' THEN 1.00
                        WHEN 'motorway_link' THEN 0.90
                        WHEN 'trunk' THEN 0.90
                        WHEN 'trunk_link' THEN 0.80
                        WHEN 'primary' THEN 0.75
                        WHEN 'primary_link' THEN 0.65
                        WHEN 'secondary' THEN 0.55
                        WHEN 'secondary_link' THEN 0.48
                        WHEN 'tertiary' THEN 0.35
                        WHEN 'tertiary_link' THEN 0.30
                        ELSE 0.15
                    END
                ) / NULLIF(dc.area_km2, 0), 0.0) AS road_exposure
            FROM fnp.demand_cells dc
            LEFT JOIN fnp.road_segments rs ON ST_Intersects(rs.geom, dc.geom)
            GROUP BY dc.id, dc.population_density, dc.area_km2
            ORDER BY dc.id
            """
        )
    ).all()
    if exposure_rows:
        pop_ranks = _percentile_ranks([float(r.population_density or 0.0) for r in exposure_rows])
        road_ranks = _percentile_ranks([float(r.road_exposure or 0.0) for r in exposure_rows])
        for row, pr, rr in zip(exposure_rows, pop_ranks, road_ranks):
            d_idx = round(0.65 * pr + 0.35 * rr, 5)
            session.execute(
                text(
                    """
                    UPDATE fnp.demand_cells
                    SET road_exposure_index = :re, demand_index = :di
                    WHERE id = :id
                    """
                ),
                {"id": row.id, "re": round(float(row.road_exposure or 0.0), 5), "di": d_idx},
            )
        session.commit()

    # 6. Pure synthetic station & time-series generation
    stations, hourly_rows, manifest = build_synthetic_dataset(
        seed=seed, start=start, days=days, stations_count=stations_count
    )
    manifest["osm_segment_count"] = len(seg_records)
    manifest["osm_node_count"] = len(nodes_seen)
    manifest["demand_cell_count"] = len(cell_records)

    # Update synthetic data_source hash
    session.execute(
        text("UPDATE fnp.data_sources SET content_hash = :h WHERE source_key = 'synthetic_demo_baseline'"),
        {"h": manifest["dataset_hash"]},
    )

    # 7. Scenario definition
    scenario_id = manifest["scenario_id"]
    session.execute(
        text(
            """
            INSERT INTO fnp.scenario_definitions (
                id, display_name, description, seed, generator_version,
                start_date, days, station_count, hourly_grade_rows,
                config_hash, dataset_hash, is_synthetic, manifest
            )
            VALUES (
                :id, :name, :desc, :seed, :ver,
                :start_date, :days, :scount, :hrows,
                :chash, :dhash, TRUE, CAST(:manifest AS jsonb)
            )
            ON CONFLICT (id) DO UPDATE SET
                dataset_hash = EXCLUDED.dataset_hash,
                config_hash = EXCLUDED.config_hash,
                manifest = EXCLUDED.manifest
            """
        ),
        {
            "id": scenario_id,
            "name": f"Bahrain Synthetic Showcase (seed {seed})",
            "desc": "24 fictional stations snapped to real Bahrain OSM roads across 3 clusters.",
            "seed": seed,
            "ver": GENERATOR_VERSION,
            "start_date": start,
            "days": days,
            "scount": len(stations),
            "hrows": len(hourly_rows),
            "chash": manifest["config_hash"],
            "dhash": manifest["dataset_hash"],
            "manifest": json.dumps(manifest),
        },
    )

    # 8. Snap stations to distinct real OSM public road segments (AD-001)
    used_segments: set[int] = set()
    station_uuid_by_code: dict[str, uuid.UUID] = {}
    snapped_stations_export: list[dict[str, Any]] = []

    for st in stations:
        snap = snap_point_to_road(
            session,
            st.longitude,
            st.latitude,
            max_distance_m=1500.0,
            require_truck_access=True,
            exclude_segment_ids=used_segments,
        )
        if not snap.snapped or snap.segment_id is None:
            raise RuntimeError(f"Could not snap fictional station {st.station_code} to an OSM road: {snap.rejection_reason}")
        used_segments.add(snap.segment_id)

        gov_row = session.execute(
            text(
                """
                SELECT code FROM fnp.governorates
                ORDER BY ST_Distance(geom, ST_SetSRID(ST_MakePoint(:x, :y), 32639)) ASC
                LIMIT 1
                """
            ),
            {"x": snap.snapped_x, "y": snap.snapped_y},
        ).scalar()

        sid = uuid.UUID(st.id)
        station_uuid_by_code[st.station_code] = sid
        session.execute(
            text(
                """
                INSERT INTO fnp.stations (
                    id, station_code, display_name, cluster_code, governorate_code, scenario_id,
                    geom, input_geom, snapped_road_segment_id, snap_offset_m, snap_confidence,
                    opening_hours, is_synthetic
                )
                VALUES (
                    :id, :code, :name, :cluster, :gov, :scenario_id,
                    ST_SetSRID(ST_MakePoint(:sx, :sy), 32639),
                    ST_Transform(ST_SetSRID(ST_MakePoint(:ilon, :ilat), 4326), 32639),
                    :seg_id, :offset_m, :conf,
                    CAST(:hours AS jsonb), TRUE
                )
                """
            ),
            {
                "id": sid,
                "code": st.station_code,
                "name": st.display_name,
                "cluster": st.cluster_code,
                "gov": gov_row,
                "scenario_id": scenario_id,
                "sx": snap.snapped_x,
                "sy": snap.snapped_y,
                "ilon": st.longitude,
                "ilat": st.latitude,
                "seg_id": snap.segment_id,
                "offset_m": snap.offset_m,
                "conf": snap.confidence,
                "hours": json.dumps(st.opening_hours),
            },
        )

        # AD-006: Shared gasoline pool (91/95) + dedicated Diesel pool
        gas_pool_id = det_uuid("pool", f"{st.station_code}:GASOLINE_SHARED", seed)
        diesel_pool_id = det_uuid("pool", f"{st.station_code}:DIESEL_DEDICATED", seed)

        session.execute(
            text(
                """
                INSERT INTO fnp.station_service_pools (
                    id, station_id, pool_code, pool_type, effective_servers,
                    mean_service_minutes, service_discipline, allocation_assumption
                )
                VALUES (
                    :id, :sid, :pcode, :ptype, :servers,
                    :svc_min, 'FCFS_SHARED', :assumption
                )
                """
            ),
            [
                {
                    "id": gas_pool_id,
                    "sid": sid,
                    "pcode": "GASOLINE_SHARED",
                    "ptype": "SHARED_MULTI_GRADE",
                    "servers": st.gasoline_servers,
                    "svc_min": st.mean_gasoline_service_minutes,
                    "assumption": (
                        "Gasoline 91 and 95 share the same multi-product pump bays under FCFS discipline; "
                        "server counts are not duplicated across 91 and 95."
                    ),
                },
                {
                    "id": diesel_pool_id,
                    "sid": sid,
                    "pcode": "DIESEL_DEDICATED",
                    "ptype": "DEDICATED_GRADE",
                    "servers": st.diesel_servers,
                    "svc_min": st.mean_diesel_service_minutes,
                    "assumption": "Dedicated Diesel pump bays evaluated as an independent M/M/c pool.",
                },
            ],
        )

        for grade_code, _ in GRADES:
            pool_id = gas_pool_id if grade_code in ("91", "95") else diesel_pool_id
            pump_pos = st.gasoline_servers if grade_code in ("91", "95") else st.diesel_servers
            session.execute(
                text(
                    """
                    INSERT INTO fnp.station_grade_assets (
                        id, station_id, fuel_grade_id, service_pool_id,
                        pump_positions, tank_capacity_l, safe_fill_ratio, safety_stock_ratio
                    )
                    VALUES (:id, :sid, :gid, :pid, :ppos, :cap, 0.900, 0.200)
                    """
                ),
                {
                    "id": det_uuid("asset", f"{st.station_code}:{grade_code}", seed),
                    "sid": sid,
                    "gid": grade_ids[grade_code],
                    "pid": pool_id,
                    "ppos": pump_pos,
                    "cap": st.tank_capacities_l[grade_code],
                },
            )

        d = asdict(st)
        d.update(
            {
                "snapped_longitude": snap.snapped_longitude,
                "snapped_latitude": snap.snapped_latitude,
                "snapped_road_segment_id": snap.segment_id,
                "snapped_road_class": snap.road_class,
                "snapped_road_name": snap.road_name,
                "snap_offset_m": snap.offset_m,
                "snap_confidence": snap.confidence,
                "governorate_code": gov_row,
            }
        )
        snapped_stations_export.append(d)

    session.commit()

    # 9. Bulk COPY 155,520 hourly grade rows
    raw_conn_hourly = session.connection().connection.driver_connection
    with raw_conn_hourly.cursor() as cur:
        with cur.copy(
            """
            COPY fnp.station_hourly_grade (
                station_id, fuel_grade_id, hour_start, arrivals_vehicles, served_vehicles,
                liters_sold, stock_open_l, delivery_liters, stock_close_l, synthetic
            ) FROM STDIN
            """
        ) as copy:
            for row in hourly_rows:
                copy.write_row(
                    (
                        str(station_uuid_by_code[row["station_code"]]),
                        str(grade_ids[row["fuel_grade"]]),
                        row["hour_start"],
                        row["arrivals_vehicles"],
                        row["served_vehicles"],
                        row["liters_sold"],
                        row["stock_open_l"],
                        row["delivery_liters"],
                        row["stock_close_l"],
                        True,
                    )
                )
    session.commit()

    # 10. Fictional central depot + 5 multi-compartment tankers (AD-004)
    depot_snap = snap_point_to_road(session, 50.612, 26.158, max_distance_m=2000.0, require_truck_access=True)
    if not depot_snap.snapped:
        raise RuntimeError(f"Could not snap fictional central depot: {depot_snap.rejection_reason}")
    depot_id = det_uuid("depot", "DEPOT-01", seed)
    session.execute(
        text(
            """
            INSERT INTO fnp.depots (
                id, depot_code, display_name, geom, snapped_road_segment_id,
                loading_bays, reload_duration_minutes, is_synthetic
            )
            VALUES (
                :id, 'DEPOT-01', 'Synthetic Central Fuel Terminal',
                ST_SetSRID(ST_MakePoint(:x, :y), 32639), :seg_id, 4, 35, TRUE
            )
            """
        ),
        {"id": depot_id, "x": depot_snap.snapped_x, "y": depot_snap.snapped_y, "seg_id": depot_snap.segment_id},
    )

    for vspec in FLEET_SPECS:
        vid = det_uuid("vehicle", vspec["vehicle_code"], seed)
        total_cap = sum(cap for _, cap, _ in vspec["compartments"])
        session.execute(
            text(
                """
                INSERT INTO fnp.fleet_vehicles (
                    id, vehicle_code, depot_id, total_capacity_l, max_stops,
                    max_trips_per_shift, shift_start, shift_end, shift_timezone, synthetic
                )
                VALUES (
                    :id, :code, :depot_id, :total_cap, :max_stops,
                    :max_trips, :s_start, :s_end, 'Asia/Bahrain', TRUE
                )
                """
            ),
            {
                "id": vid,
                "code": vspec["vehicle_code"],
                "depot_id": depot_id,
                "total_cap": total_cap,
                "max_stops": vspec["max_stops"],
                "max_trips": vspec["max_trips_per_shift"],
                "s_start": vspec["shift_start"],
                "s_end": vspec["shift_end"],
            },
        )
        for comp_num, comp_cap, allowed_grades in vspec["compartments"]:
            cid = det_uuid("compartment", f"{vspec['vehicle_code']}:C{comp_num}", seed)
            session.execute(
                text(
                    """
                    INSERT INTO fnp.fleet_compartments (id, vehicle_id, compartment_number, capacity_l)
                    VALUES (:id, :vid, :cnum, :cap)
                    """
                ),
                {"id": cid, "vid": vid, "cnum": comp_num, "cap": comp_cap},
            )
            for gc in allowed_grades:
                session.execute(
                    text(
                        """
                        INSERT INTO fnp.compartment_grade_compatibility (compartment_id, fuel_grade_id)
                        VALUES (:cid, :gid)
                        """
                    ),
                    {"cid": cid, "gid": grade_ids[gc]},
                )

    # 11. Model run provenance record
    session.execute(
        text(
            """
            INSERT INTO fnp.model_runs (
                id, model_type, model_version, input_hash, data_window_start, data_window_end,
                assumptions, provenance, synthetic_baseline, is_estimate
            )
            VALUES (
                :id, 'SYNTHETIC_SEED', :ver, :ihash, :ws, :we,
                CAST(:assumptions AS jsonb), CAST(:provenance AS jsonb), TRUE, TRUE
            )
            """
        ),
        {
            "id": det_uuid("model_run", scenario_id, seed),
            "ver": GENERATOR_VERSION,
            "ihash": manifest["config_hash"],
            "ws": f"{start}T00:00:00+03:00",
            "we": (date.fromisoformat(start) + timedelta(days=days)).isoformat() + "T00:00:00+03:00",
            "assumptions": json.dumps(
                {
                    "timezone": "Asia/Bahrain",
                    "weekend_days": ["Friday", "Saturday"],
                    "shared_gasoline_pool": True,
                    "dedicated_diesel_pool": True,
                    "population_method": "SYNTHETIC_GOVERNORATE_DISAGGREGATION",
                }
            ),
            "provenance": json.dumps(
                {
                    "osm_attribution": "© OpenStreetMap contributors",
                    "osm_license": "ODbL 1.0",
                    "fuel_station_pois_imported": False,
                    "synthetic_stations": len(stations),
                }
            ),
        },
    )
    session.commit()

    # 12. Integrity checks
    checks = run_integrity_checks(session, expected_stations=stations_count, expected_hourly=len(hourly_rows))
    manifest["integrity_checks"] = checks

    # Write generated artifacts
    gen_dir = data_dir / "synthetic" / "generated"
    gen_dir.mkdir(parents=True, exist_ok=True)
    (gen_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (gen_dir / "stations.json").write_text(json.dumps(snapped_stations_export, indent=2), encoding="utf-8")
    return manifest


def run_integrity_checks(session: Session, expected_stations: int, expected_hourly: int) -> dict[str, Any]:
    invalid_geoms = session.execute(
        text(
            """
            SELECT
                (SELECT COUNT(*) FROM fnp.governorates WHERE NOT ST_IsValid(geom) OR ST_SRID(geom) <> 32639) +
                (SELECT COUNT(*) FROM fnp.road_nodes WHERE NOT ST_IsValid(geom) OR ST_SRID(geom) <> 32639) +
                (SELECT COUNT(*) FROM fnp.road_segments WHERE NOT ST_IsValid(geom) OR ST_SRID(geom) <> 32639) +
                (SELECT COUNT(*) FROM fnp.demand_cells WHERE NOT ST_IsValid(geom) OR ST_SRID(geom) <> 32639) +
                (SELECT COUNT(*) FROM fnp.stations WHERE NOT ST_IsValid(geom) OR ST_SRID(geom) <> 32639) +
                (SELECT COUNT(*) FROM fnp.depots WHERE NOT ST_IsValid(geom) OR ST_SRID(geom) <> 32639)
            """
        )
    ).scalar_one()

    station_count = session.execute(text("SELECT COUNT(*) FROM fnp.stations")).scalar_one()
    unsnapped = session.execute(text("SELECT COUNT(*) FROM fnp.stations WHERE snapped_road_segment_id IS NULL")).scalar_one()
    hourly_count = session.execute(text("SELECT COUNT(*) FROM fnp.station_hourly_grade")).scalar_one()
    mass_violations = session.execute(
        text(
            """
            SELECT COUNT(*) FROM fnp.station_hourly_grade
            WHERE ABS((stock_open_l + delivery_liters - liters_sold) - stock_close_l) > 0.05
            """
        )
    ).scalar_one()
    overfill_violations = session.execute(
        text(
            """
            SELECT COUNT(*) FROM fnp.station_hourly_grade sh
            JOIN fnp.station_grade_assets ga
              ON ga.station_id = sh.station_id AND ga.fuel_grade_id = sh.fuel_grade_id
            WHERE sh.stock_close_l > (ga.tank_capacity_l * ga.safe_fill_ratio) + 0.05
               OR sh.stock_close_l < 0
            """
        )
    ).scalar_one()
    fleet_count = session.execute(text("SELECT COUNT(*) FROM fnp.fleet_vehicles")).scalar_one()
    pool_count = session.execute(text("SELECT COUNT(*) FROM fnp.station_service_pools")).scalar_one()

    all_ok = (
        invalid_geoms == 0
        and station_count == expected_stations
        and unsnapped == 0
        and hourly_count == expected_hourly
        and mass_violations == 0
        and overfill_violations == 0
        and fleet_count == len(FLEET_SPECS)
        and pool_count == expected_stations * 2
    )
    if not all_ok:
        raise RuntimeError(
            f"Seed integrity check failed: invalid_geoms={invalid_geoms}, stations={station_count}, "
            f"unsnapped={unsnapped}, hourly={hourly_count}, mass_violations={mass_violations}, "
            f"overfill_violations={overfill_violations}, fleet={fleet_count}, pools={pool_count}"
        )
    return {
        "status": "PASS",
        "invalid_geometries": int(invalid_geoms),
        "station_count": int(station_count),
        "unsnapped_stations": int(unsnapped),
        "hourly_grade_rows": int(hourly_count),
        "mass_balance_violations": int(mass_violations),
        "overfill_violations": int(overfill_violations),
        "fleet_vehicles": int(fleet_count),
        "service_pools": int(pool_count),
    }
