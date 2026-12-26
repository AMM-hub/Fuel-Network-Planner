"""Server-side road snapping using PostGIS GiST-indexed queries (EPSG:32639)."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

# Forecourt access classes: exclude bare motorway carriageways for station snapping.
DEFAULT_SNAPPABLE_CLASSES: tuple[str, ...] = (
    "trunk",
    "primary",
    "secondary",
    "tertiary",
    "trunk_link",
    "primary_link",
    "secondary_link",
    "tertiary_link",
)

ROAD_CLASS_CONFIDENCE_BASE: dict[str, float] = {
    "primary": 0.98,
    "trunk": 0.96,
    "secondary": 0.95,
    "tertiary": 0.91,
    "primary_link": 0.86,
    "trunk_link": 0.85,
    "secondary_link": 0.83,
    "tertiary_link": 0.80,
    "motorway": 0.72,
    "motorway_link": 0.78,
}


@dataclass(frozen=True)
class SnapResult:
    snapped: bool
    input_longitude: float
    input_latitude: float
    snapped_longitude: float | None = None
    snapped_latitude: float | None = None
    snapped_x: float | None = None
    snapped_y: float | None = None
    segment_id: int | None = None
    road_class: str | None = None
    road_name: str | None = None
    offset_m: float | None = None
    confidence: float | None = None
    routing_accessible: bool = False
    rejection_reason: str | None = None


def snap_point_to_road(
    session: Session,
    longitude: float,
    latitude: float,
    max_distance_m: float = 150.0,
    allowed_classes: tuple[str, ...] = DEFAULT_SNAPPABLE_CLASSES,
    require_truck_access: bool = True,
    exclude_segment_ids: set[int] | None = None,
) -> SnapResult:
    """Snap a WGS84 point to the nearest accessible directed OSM road segment in EPSG:32639."""
    if max_distance_m <= 0:
        raise ValueError("max_distance_m must be positive")

    excluded = list(exclude_segment_ids) if exclude_segment_ids else []
    sql = text(
        """
        WITH input_pt AS (
            SELECT ST_Transform(ST_SetSRID(ST_MakePoint(:lon, :lat), 4326), 32639) AS geom
        ),
        candidates AS (
            SELECT
                rs.id,
                rs.road_class,
                rs.road_name,
                rs.truck_access,
                ST_Distance(rs.geom, ip.geom) AS offset_m,
                ST_ClosestPoint(rs.geom, ip.geom) AS snapped_geom
            FROM fnp.road_segments rs
            CROSS JOIN input_pt ip
            WHERE ST_DWithin(rs.geom, ip.geom, :max_dist)
              AND rs.road_class = ANY(:allowed_classes)
              AND (:require_truck = FALSE OR rs.truck_access = TRUE)
              AND (CARDINALITY(CAST(:excluded_ids AS bigint[])) = 0 OR rs.id <> ALL(CAST(:excluded_ids AS bigint[])))
            ORDER BY
                -- Prefer primary/secondary/trunk slightly when two roads are very close.
                ST_Distance(rs.geom, ip.geom) +
                CASE rs.road_class
                    WHEN 'primary' THEN 0.0
                    WHEN 'trunk' THEN 2.0
                    WHEN 'secondary' THEN 4.0
                    WHEN 'tertiary' THEN 8.0
                    ELSE 18.0
                END ASC
            LIMIT 1
        )
        SELECT
            id,
            road_class,
            road_name,
            truck_access,
            offset_m,
            ST_X(snapped_geom) AS snapped_x,
            ST_Y(snapped_geom) AS snapped_y,
            ST_X(ST_Transform(snapped_geom, 4326)) AS snapped_lon,
            ST_Y(ST_Transform(snapped_geom, 4326)) AS snapped_lat
        FROM candidates
        """
    )

    row = session.execute(
        sql,
        {
            "lon": float(longitude),
            "lat": float(latitude),
            "max_dist": float(max_distance_m),
            "allowed_classes": list(allowed_classes),
            "require_truck": bool(require_truck_access),
            "excluded_ids": excluded,
        },
    ).mappings().first()

    if row is None:
        return SnapResult(
            snapped=False,
            input_longitude=longitude,
            input_latitude=latitude,
            rejection_reason=f"No accessible road segment found within {max_distance_m:.0f} m",
        )

    offset = float(row["offset_m"])
    base_conf = ROAD_CLASS_CONFIDENCE_BASE.get(str(row["road_class"]), 0.78)
    distance_penalty = min(0.35, (offset / max_distance_m) * 0.25)
    confidence = max(0.0, min(1.0, round(base_conf - distance_penalty, 3)))

    return SnapResult(
        snapped=True,
        input_longitude=longitude,
        input_latitude=latitude,
        snapped_longitude=float(row["snapped_lon"]),
        snapped_latitude=float(row["snapped_lat"]),
        snapped_x=float(row["snapped_x"]),
        snapped_y=float(row["snapped_y"]),
        segment_id=int(row["id"]),
        road_class=str(row["road_class"]),
        road_name=str(row["road_name"]) if row["road_name"] else None,
        offset_m=round(offset, 2),
        confidence=confidence,
        routing_accessible=bool(row["truck_access"]),
    )
