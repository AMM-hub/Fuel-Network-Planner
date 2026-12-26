"""In-memory directed road graph backed by scipy.sparse.csgraph (AD-005).

Loaded once at API/worker startup from PostGIS `fnp.road_nodes` and `fnp.road_segments`.
Computes and caches the largest Strongly Connected Component (SCC) so every Coverage Gap,
Huff Gravity, and CVRPTW travel-time matrix uses finite, directionally routable paths.
"""
from __future__ import annotations

import math
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components, dijkstra
from scipy.spatial import cKDTree
from sqlalchemy import text
from sqlalchemy.orm import Session

DEFAULT_URBAN_CONGESTION_MULTIPLIER = 1.6
DEFAULT_LOCAL_ACCESS_SPEED_KPH = 25.0


class RoadGraphNotLoadedError(RuntimeError):
    """Raised when shortest-path queries run before a valid road graph is loaded."""


@dataclass(frozen=True)
class RoadGraphMetadata:
    loaded: bool
    node_count: int
    scc_node_count: int
    scc_coverage_pct: float
    directed_edge_count: int
    segment_count: int
    load_time_ms: float
    crs: str = "EPSG:32639"
    engine: str = "scipy.sparse.csgraph.dijkstra"


def local_access_minutes(offset_m: float, speed_kph: float = DEFAULT_LOCAL_ACCESS_SPEED_KPH) -> float:
    """Convert a snap/centroid offset in metres into local access travel time in minutes."""
    if offset_m <= 0.0 or speed_kph <= 0.0:
        return 0.0
    return (float(offset_m) / 1000.0) / float(speed_kph) * 60.0


def _build_min_csr(rows: list[int], cols: list[int], weights: list[float], n: int) -> csr_matrix:
    if not rows:
        return csr_matrix((n, n), dtype=np.float64)
    min_edges: dict[tuple[int, int], float] = {}
    for r, c, w in zip(rows, cols, weights):
        key = (r, c)
        if key not in min_edges or w < min_edges[key]:
            min_edges[key] = w
    mr, mc, mw = zip(*((k[0], k[1], v) for k, v in min_edges.items()))
    return csr_matrix(
        (np.array(mw, dtype=np.float64), (np.array(mr, dtype=np.int32), np.array(mc, dtype=np.int32))),
        shape=(n, n),
        dtype=np.float64,
    )


class DirectedRoadGraph:
    """Directed travel-time (minutes) & distance (km) road graph with main SCC routing."""

    def __init__(
        self,
        node_ids: np.ndarray,
        node_coords: np.ndarray,
        adjacency_minutes: csr_matrix,
        adjacency_km: csr_matrix,
        segment_count: int,
        load_time_ms: float,
    ) -> None:
        self._node_ids = node_ids
        self._node_coords = node_coords
        self._id_to_idx = {int(nid): idx for idx, nid in enumerate(node_ids)}
        self._adjacency = adjacency_minutes
        self._adjacency_T = adjacency_minutes.T.tocsr()
        self._adjacency_km = adjacency_km
        self._segment_count = segment_count
        self._load_time_ms = load_time_ms
        self._kdtree = cKDTree(node_coords) if len(node_coords) > 0 else None

        if len(node_ids) > 0 and adjacency_minutes.nnz > 0:
            _, labels = connected_components(adjacency_minutes, directed=True, connection="strong")
            counts = np.bincount(labels)
            main_label = int(np.argmax(counts))
            self._scc_indices = np.where(labels == main_label)[0]
            self._scc_node_ids = node_ids[self._scc_indices]
            self._scc_kdtree = cKDTree(node_coords[self._scc_indices])
        else:
            self._scc_indices = np.empty(0, dtype=np.int64)
            self._scc_node_ids = np.empty(0, dtype=np.int64)
            self._scc_kdtree = None

    @classmethod
    def from_db(cls, session: Session) -> DirectedRoadGraph:
        t0 = time.perf_counter()
        node_rows = session.execute(
            text("SELECT id, ST_X(geom) AS x, ST_Y(geom) AS y FROM fnp.road_nodes ORDER BY id")
        ).all()
        if not node_rows:
            elapsed = (time.perf_counter() - t0) * 1000.0
            empty = csr_matrix((0, 0), dtype=np.float64)
            return cls(
                node_ids=np.empty(0, dtype=np.int64),
                node_coords=np.empty((0, 2), dtype=np.float64),
                adjacency_minutes=empty,
                adjacency_km=empty,
                segment_count=0,
                load_time_ms=round(elapsed, 2),
            )

        node_ids = np.array([int(r.id) for r in node_rows], dtype=np.int64)
        node_coords = np.array([[float(r.x), float(r.y)] for r in node_rows], dtype=np.float64)
        id_to_idx = {int(nid): idx for idx, nid in enumerate(node_ids)}

        seg_rows = session.execute(
            text(
                """
                SELECT from_node_id, to_node_id, length_m, speed_kph, one_way
                FROM fnp.road_segments
                """
            )
        ).all()

        rows: list[int] = []
        cols: list[int] = []
        time_weights: list[float] = []
        dist_weights: list[float] = []

        for seg in seg_rows:
            u = id_to_idx.get(int(seg.from_node_id))
            v = id_to_idx.get(int(seg.to_node_id))
            if u is None or v is None or u == v:
                continue
            length_km = float(seg.length_m) / 1000.0
            speed_kph = float(seg.speed_kph)
            if speed_kph <= 0.0 or length_km <= 0.0:
                continue
            minutes = (length_km / speed_kph) * 60.0
            ow = int(seg.one_way)
            if ow == 1:
                rows.append(u)
                cols.append(v)
                time_weights.append(minutes)
                dist_weights.append(length_km)
            elif ow == -1:
                rows.append(v)
                cols.append(u)
                time_weights.append(minutes)
                dist_weights.append(length_km)
            else:
                rows.extend((u, v))
                cols.extend((v, u))
                time_weights.extend((minutes, minutes))
                dist_weights.extend((length_km, length_km))

        n = len(node_ids)
        adjacency_min = _build_min_csr(rows, cols, time_weights, n)
        adjacency_km = _build_min_csr(rows, cols, dist_weights, n)
        elapsed = (time.perf_counter() - t0) * 1000.0
        return cls(
            node_ids=node_ids,
            node_coords=node_coords,
            adjacency_minutes=adjacency_min,
            adjacency_km=adjacency_km,
            segment_count=len(seg_rows),
            load_time_ms=round(elapsed, 2),
        )

    @property
    def is_loaded(self) -> bool:
        return len(self._node_ids) > 0 and self._adjacency.nnz > 0

    def metadata(self) -> RoadGraphMetadata:
        n_total = int(len(self._node_ids))
        n_scc = int(len(self._scc_indices))
        pct = round((n_scc / n_total) * 100.0, 2) if n_total > 0 else 0.0
        return RoadGraphMetadata(
            loaded=self.is_loaded,
            node_count=n_total,
            scc_node_count=n_scc,
            scc_coverage_pct=pct,
            directed_edge_count=int(self._adjacency.nnz),
            segment_count=int(self._segment_count),
            load_time_ms=self._load_time_ms,
        )

    def metadata_dict(self) -> dict[str, Any]:
        m = self.metadata()
        return {
            "loaded": m.loaded,
            "node_count": m.node_count,
            "scc_node_count": m.scc_node_count,
            "scc_coverage_pct": m.scc_coverage_pct,
            "directed_edge_count": m.directed_edge_count,
            "segment_count": m.segment_count,
            "load_time_ms": m.load_time_ms,
            "crs": m.crs,
            "engine": m.engine,
        }

    def nearest_node_id(self, x: float, y: float) -> int:
        if not self.is_loaded or self._kdtree is None:
            raise RoadGraphNotLoadedError("DirectedRoadGraph has no loaded nodes")
        _, idx = self._kdtree.query([x, y])
        return int(self._node_ids[int(idx)])

    def nearest_routable_node_with_offset(self, x: float, y: float) -> tuple[int, float]:
        """Return (main_scc_node_id, euclidean_offset_m) in EPSG:32639."""
        if not self.is_loaded or self._scc_kdtree is None:
            raise RoadGraphNotLoadedError("DirectedRoadGraph has no loaded SCC nodes")
        dist, loc = self._scc_kdtree.query([x, y])
        return int(self._scc_node_ids[int(loc)]), float(dist)

    def nearest_routable_node_id(self, x: float, y: float) -> int:
        nid, _ = self.nearest_routable_node_with_offset(x, y)
        return nid

    def _map_xy_to_scc_idx_and_offset(self, points_xy: Sequence[tuple[float, float]]) -> tuple[np.ndarray, np.ndarray]:
        if not self.is_loaded or self._scc_kdtree is None:
            raise RoadGraphNotLoadedError("DirectedRoadGraph has no loaded SCC nodes")
        arr = np.asarray(points_xy, dtype=np.float64)
        dists, locs = self._scc_kdtree.query(arr)
        dists = np.atleast_1d(np.asarray(dists, dtype=np.float64))
        locs = np.atleast_1d(np.asarray(locs, dtype=np.int64))
        return self._scc_indices[locs], dists

    def shortest_path_minutes(self, from_node_id: int, to_node_id: int) -> float | None:
        """Compute directed shortest-path travel time in minutes; None if unreachable."""
        if not self.is_loaded:
            raise RoadGraphNotLoadedError("DirectedRoadGraph is not loaded")
        src = self._id_to_idx.get(int(from_node_id))
        dst = self._id_to_idx.get(int(to_node_id))
        if src is None or dst is None:
            raise KeyError(f"Unknown node id(s): {from_node_id}, {to_node_id}")
        if src == dst:
            return 0.0
        dists = dijkstra(csgraph=self._adjacency, directed=True, indices=src, limit=np.inf)
        val = float(dists[dst])
        if not math.isfinite(val):
            return None
        return val

    def reverse_travel_time_matrix_xy(
        self,
        station_xy: Sequence[tuple[float, float]],
        cell_xy: Sequence[tuple[float, float]],
        congestion_multiplier: float = DEFAULT_URBAN_CONGESTION_MULTIPLIER,
        local_access_speed_kph: float = DEFAULT_LOCAL_ACCESS_SPEED_KPH,
    ) -> np.ndarray:
        """Compute finite (n_stations, n_cells) travel times from each cell TO each station.

        Uses transpose adjacency so only n_stations Dijkstra runs execute. Applies
        `congestion_multiplier` to road-network time and adds local-access offset penalties
        consistently across Coverage Gap and Huff Gravity models.
        """
        if not station_xy or not cell_xy:
            return np.empty((len(station_xy), len(cell_xy)), dtype=np.float64)
        st_idx, st_offsets = self._map_xy_to_scc_idx_and_offset(station_xy)
        cell_idx, cell_offsets = self._map_xy_to_scc_idx_and_offset(cell_xy)

        raw = dijkstra(csgraph=self._adjacency_T, directed=True, indices=st_idx)[:, cell_idx]
        st_access = np.array([local_access_minutes(float(d), local_access_speed_kph) for d in st_offsets])[:, None]
        cell_access = np.array([local_access_minutes(float(d), local_access_speed_kph) for d in cell_offsets])[None, :]
        return raw * float(congestion_multiplier) + st_access + cell_access

    def pair_time_and_distance_matrices_xy(
        self,
        points_xy: Sequence[tuple[float, float]],
        congestion_multiplier: float = DEFAULT_URBAN_CONGESTION_MULTIPLIER,
        local_access_speed_kph: float = DEFAULT_LOCAL_ACCESS_SPEED_KPH,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Compute finite (N, N) directed travel-time (min) and road-distance (km) matrices."""
        n = len(points_xy)
        if n == 0:
            empty = np.empty((0, 0), dtype=np.float64)
            return empty, empty
        idx, offsets = self._map_xy_to_scc_idx_and_offset(points_xy)
        raw_t = dijkstra(csgraph=self._adjacency, directed=True, indices=idx)[:, idx]
        raw_d = dijkstra(csgraph=self._adjacency_km, directed=True, indices=idx)[:, idx]

        access_min = np.array([local_access_minutes(float(o), local_access_speed_kph) for o in offsets])
        access_km = offsets / 1000.0

        t_mat = raw_t * float(congestion_multiplier) + access_min[:, None] + access_min[None, :]
        d_mat = raw_d + access_km[:, None] + access_km[None, :]
        np.fill_diagonal(t_mat, 0.0)
        np.fill_diagonal(d_mat, 0.0)
        return t_mat, d_mat
