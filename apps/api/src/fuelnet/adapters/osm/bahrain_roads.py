"""OpenStreetMap Bahrain road-network adapter (AD-001, AD-005).

Fetches drivable arterial/collector road geometry via Overpass API, splits ways at
shared intersection nodes into directed segments, projects lengths into EPSG:32639,
validates geometries, and writes offline GeoJSON + ODbL provenance manifest.

Strictly NEVER queries or stores `amenity=fuel` or any real fuel-station POI.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from pyproj import Transformer
from shapely.geometry import LineString, mapping
from shapely.ops import transform as shapely_transform

# Bahrain geographic bounding box (South, West, North, East)
BAHRAIN_BBOX = (25.78, 50.38, 26.33, 50.72)

HIGHWAY_CLASSES = (
    "motorway",
    "trunk",
    "primary",
    "secondary",
    "tertiary",
    "motorway_link",
    "trunk_link",
    "primary_link",
    "secondary_link",
    "tertiary_link",
)

DEFAULT_SPEED_KPH: dict[str, float] = {
    "motorway": 100.0,
    "motorway_link": 60.0,
    "trunk": 80.0,
    "trunk_link": 50.0,
    "primary": 70.0,
    "primary_link": 45.0,
    "secondary": 55.0,
    "secondary_link": 40.0,
    "tertiary": 45.0,
    "tertiary_link": 35.0,
}

OVERPASS_ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)

_MAXSPEED_RE = re.compile(r"(\d+(?:\.\d+)?)")
_TO_UTM = Transformer.from_crs("EPSG:4326", "EPSG:32639", always_xy=True).transform


def build_overpass_query(bbox: tuple[float, float, float, float] = BAHRAIN_BBOX) -> str:
    south, west, north, east = bbox
    cls_pattern = "|".join(HIGHWAY_CLASSES)
    return (
        f"[out:json][timeout:120];\n"
        f"(\n"
        f'  way["highway"~"^({cls_pattern})$"]({south},{west},{north},{east});\n'
        f");\n"
        f"(._;>;);\n"
        f"out body;\n"
    )


def _parse_speed_kph(tags: dict[str, Any], road_class: str) -> float:
    raw = str(tags.get("maxspeed", "")).strip().lower()
    if raw:
        m = _MAXSPEED_RE.search(raw)
        if m:
            val = float(m.group(1))
            if "mph" in raw:
                val *= 1.60934
            if 10.0 <= val <= 140.0:
                return round(val, 2)
    return DEFAULT_SPEED_KPH.get(road_class, 50.0)


def _parse_one_way(tags: dict[str, Any], road_class: str) -> int:
    ow = str(tags.get("oneway", "")).strip().lower()
    if ow in ("yes", "true", "1"):
        return 1
    if ow == "-1":
        return -1
    if ow in ("no", "false", "0"):
        return 0
    if tags.get("junction") == "roundabout":
        return 1
    if road_class in ("motorway", "motorway_link"):
        return 1
    return 0


def _parse_truck_access(tags: dict[str, Any]) -> bool:
    hgv = str(tags.get("hgv", "")).strip().lower()
    access = str(tags.get("access", "")).strip().lower()
    motor = str(tags.get("motor_vehicle", "")).strip().lower()
    if hgv in ("no", "private", "prohibited"):
        return False
    if access in ("no", "private") or motor in ("no", "private"):
        return False
    return True


def overpass_json_to_edges(data: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[int, tuple[float, float]]]:
    """Convert raw Overpass JSON into validated intersection-split road edge features."""
    elements = data.get("elements", [])
    nodes: dict[int, tuple[float, float]] = {}
    ways: list[dict[str, Any]] = []

    for el in elements:
        if el.get("type") == "node":
            nodes[int(el["id"])] = (float(el["lon"]), float(el["lat"]))
        elif el.get("type") == "way":
            tags = el.get("tags") or {}
            # Defensive guard against any accidental POI tags (AD-001).
            if tags.get("amenity") == "fuel":
                continue
            hw = tags.get("highway")
            if hw in HIGHWAY_CLASSES and len(el.get("nodes", [])) >= 2:
                ways.append(el)

    node_use_count: Counter[int] = Counter()
    for way in ways:
        nds = [int(n) for n in way["nodes"] if int(n) in nodes]
        if len(nds) < 2:
            continue
        node_use_count[nds[0]] += 1
        node_use_count[nds[-1]] += 1
        for nid in nds[1:-1]:
            node_use_count[nid] += 1

    # Nodes shared across >1 way or visited multiple times act as graph split points.
    edge_features: list[dict[str, Any]] = []
    used_nodes: dict[int, tuple[float, float]] = {}
    south, west, north, east = BAHRAIN_BBOX

    for way in ways:
        way_id = int(way["id"])
        tags = way.get("tags") or {}
        road_class = str(tags["highway"])
        speed_kph = _parse_speed_kph(tags, road_class)
        one_way = _parse_one_way(tags, road_class)
        truck_access = _parse_truck_access(tags)
        road_name = str(tags.get("name:en") or tags.get("name") or "").strip()[:160] or None

        nds = [int(n) for n in way["nodes"] if int(n) in nodes]
        if len(nds) < 2:
            continue

        # Split way into sub-chains terminating at endpoints or intersections (degree > 1).
        split_indices = [0]
        for idx in range(1, len(nds) - 1):
            if node_use_count[nds[idx]] > 1:
                split_indices.append(idx)
        split_indices.append(len(nds) - 1)

        seg_idx = 0
        for s_pos, e_pos in zip(split_indices, split_indices[1:]):
            chain = nds[s_pos : e_pos + 1]
            if len(chain) < 2 or chain[0] == chain[-1]:
                continue
            coords = [nodes[nid] for nid in chain]
            # Keep only segments intersecting the Bahrain bounding box cleanly.
            if not any(west <= lon <= east and south <= lat <= north for lon, lat in coords):
                continue
            geom_4326 = LineString(coords)
            if not geom_4326.is_valid or geom_4326.is_empty:
                continue
            geom_32639 = shapely_transform(_TO_UTM, geom_4326)
            length_m = float(geom_32639.length)
            if not geom_32639.is_valid or length_m < 1.0:
                continue

            from_id = chain[0]
            to_id = chain[-1]
            used_nodes[from_id] = nodes[from_id]
            used_nodes[to_id] = nodes[to_id]

            edge_features.append(
                {
                    "type": "Feature",
                    "properties": {
                        "source_feature_id": f"osm_way_{way_id}_{seg_idx}",
                        "from_node_id": from_id,
                        "to_node_id": to_id,
                        "road_class": road_class,
                        "road_name": road_name,
                        "speed_kph": speed_kph,
                        "length_m": round(length_m, 2),
                        "one_way": one_way,
                        "truck_access": truck_access,
                    },
                    "geometry": mapping(geom_4326),
                }
            )
            seg_idx += 1

    return edge_features, used_nodes


def fetch_and_save_bahrain_roads(
    output_dir: Path,
    timeout_seconds: float = 120.0,
) -> dict[str, Any]:
    """Fetch Bahrain drivable roads from Overpass and write GeoJSON + ODbL manifest."""
    query = build_overpass_query()
    raw_data: dict[str, Any] | None = None
    used_endpoint: str | None = None
    errors: list[str] = []

    headers = {"User-Agent": "FuelNetworkPlanner/0.1 (geospatial decision support; ODbL)"}
    with httpx.Client(timeout=timeout_seconds, headers=headers) as client:
        for endpoint in OVERPASS_ENDPOINTS:
            try:
                resp = client.post(endpoint, data={"data": query})
                resp.raise_for_status()
                raw_data = resp.json()
                used_endpoint = endpoint
                break
            except Exception as exc:
                errors.append(f"{endpoint}: {exc}")

    if raw_data is None:
        raise RuntimeError(f"Failed to fetch Bahrain OSM roads from Overpass mirrors: {'; '.join(errors)}")

    features, used_nodes = overpass_json_to_edges(raw_data)
    if len(features) < 500:
        raise RuntimeError(f"Unexpectedly few Bahrain road segments fetched: {len(features)}")

    output_dir.mkdir(parents=True, exist_ok=True)
    geojson_path = output_dir / "bahrain_roads.geojson"
    manifest_path = output_dir / "manifest.json"

    class_counts = Counter(f["properties"]["road_class"] for f in features)
    fetched_at = datetime.now(timezone.utc).isoformat()

    payload = {
        "type": "FeatureCollection",
        "name": "bahrain_osm_roads",
        "metadata": {
            "source_key": "osm_bahrain_roads",
            "source_url": used_endpoint,
            "license_label": "ODbL 1.0",
            "attribution_text": "© OpenStreetMap contributors",
            "fetched_at": fetched_at,
            "bbox_south_west_north_east": list(BAHRAIN_BBOX),
            "fuel_station_pois_imported": False,
        },
        "features": features,
    }
    raw_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    geojson_path.write_bytes(raw_bytes)
    content_hash = hashlib.sha256(raw_bytes).hexdigest()

    manifest = {
        "source_key": "osm_bahrain_roads",
        "source_url": used_endpoint,
        "source_type": "OPEN_STREET_MAP",
        "license_label": "ODbL 1.0",
        "attribution_text": "© OpenStreetMap contributors",
        "spatial_resolution": "directed_road_segments",
        "fetched_at": fetched_at,
        "content_hash": content_hash,
        "segment_count": len(features),
        "node_count": len(used_nodes),
        "road_class_counts": dict(sorted(class_counts.items())),
        "bbox": list(BAHRAIN_BBOX),
        "fuel_station_pois_imported": False,
        "output_file": f"data/osm/processed/{geojson_path.name}",
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest
