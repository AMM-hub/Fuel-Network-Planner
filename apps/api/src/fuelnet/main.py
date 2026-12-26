"""FastAPI application entrypoint with lifespan-loaded directed road graph (AD-005)."""
from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from fuelnet.api.v1 import advisor, auth, coverage, dispatch, inventory, land_watch, network, simulations, stations
from fuelnet.config.logging import configure_logging
from fuelnet.config.settings import get_settings
from fuelnet.domain.geography.road_graph import DirectedRoadGraph
from fuelnet.repositories.db import get_db, get_session_factory
from fuelnet.schemas.network import HealthResponse
from fuelnet.services.simulation import build_simulation_baseline_cache

logger = logging.getLogger("fuelnet.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(level=settings.log_level, json_logs=settings.log_json)
    app.state.road_graph = None
    app.state.sim_cache = None
    try:
        with get_session_factory()() as session:
            graph = DirectedRoadGraph.from_db(session)
            app.state.road_graph = graph
            meta = graph.metadata()
            logger.info(
                "Road graph loaded: loaded=%s nodes=%d directed_edges=%d segments=%d load_ms=%.2f",
                meta.loaded,
                meta.node_count,
                meta.directed_edge_count,
                meta.segment_count,
                meta.load_time_ms,
            )
            if settings.road_graph_required and not meta.loaded:
                raise RuntimeError("ROAD_GRAPH_REQUIRED is true but fnp.road_segments is empty.")
            if meta.loaded:
                app.state.sim_cache = build_simulation_baseline_cache(session, graph, settings.default_scenario_id)
                if app.state.sim_cache is not None:
                    logger.info("SimulationBaselineCache warmed (%d cells, %d stations)", len(app.state.sim_cache.cells), len(app.state.sim_cache.stations))
    except Exception as exc:
        if settings.road_graph_required:
            raise
        logger.warning("Could not load road graph at startup (non-fatal in dev): %s", exc)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Fuel Network Planner API",
        description="Deterministic, synthetic-baseline geospatial fuel network decision support.",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_logging_middleware(request: Request, call_next):
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        t0 = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            logger.exception(
                "HTTP request failed",
                extra={
                    "request_id": req_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": 500,
                    "duration_ms": dur_ms,
                },
            )
            raise
        dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        response.headers["X-Request-ID"] = req_id
        logger.info(
            "HTTP request completed",
            extra={
                "request_id": req_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": dur_ms,
            },
        )
        return response

    @app.get("/health", response_model=HealthResponse, tags=["health"])
    def health(db: Session = Depends(get_db)) -> HealthResponse:
        db_ok = False
        postgis_ver: str | None = None
        try:
            db.execute(text("SELECT 1"))
            postgis_ver = db.execute(text("SELECT PostGIS_Lib_Version()")).scalar()
            db_ok = True
        except Exception as exc:
            logger.warning("Health DB check failed: %s", exc)
        graph = getattr(app.state, "road_graph", None)
        graph_meta = graph.metadata_dict() if graph is not None else {"loaded": False}
        return HealthResponse(
            status="ok" if db_ok else "degraded",
            database_connected=db_ok,
            postgis_version=str(postgis_ver) if postgis_ver else None,
            road_graph=graph_meta,
        )

    app.include_router(auth.router, prefix="/api/v1")
    app.include_router(network.router, prefix="/api/v1")
    app.include_router(coverage.router, prefix="/api/v1")
    app.include_router(advisor.router, prefix="/api/v1")
    app.include_router(inventory.router, prefix="/api/v1")
    app.include_router(dispatch.router, prefix="/api/v1")
    app.include_router(simulations.router, prefix="/api/v1")
    app.include_router(land_watch.router, prefix="/api/v1")
    app.include_router(stations.router, prefix="/api/v1")
    return app


app = create_app()
