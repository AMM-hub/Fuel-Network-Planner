"""Phase 3 Land & Growth Watch endpoints + append-only human zoning review gate."""
from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from fuelnet.api.v1.helpers import build_meta
from fuelnet.api.v1.simulations import _load_zoning_history
from fuelnet.config.settings import get_settings
from fuelnet.repositories.db import get_db
from fuelnet.security.auth import AuthenticatedUser, require_roles
from fuelnet.schemas.phase3 import (
    LandSignalsResponse,
    LandWatchIngestRequest,
    LandWatchIngestResponse,
    ZoningReviewRequest,
    ZoningReviewResponse,
)
from fuelnet.services.land_watch.pipeline import run_land_watch_ingestion

router = APIRouter(prefix="/land-signals", tags=["land-watch"])


@router.get("", response_model=LandSignalsResponse)
def list_land_signals(
    signal_type: str | None = Query(None),
    zoning_status: str | None = Query(None),
    area: str | None = Query(None),
    db: Session = Depends(get_db),
) -> LandSignalsResponse:
    settings = get_settings()
    rows = db.execute(
        text(
            """
            SELECT
                ls.id::text AS id,
                ls.source_url,
                ls.source_title,
                ls.headline,
                ls.area,
                ls.signal_type,
                ls.impact_horizon,
                ls.published_at,
                ls.fetched_at,
                ls.evidence_excerpt,
                ls.ai_summary,
                ls.summarizer_mode,
                ls.validation_status,
                ls.distance_to_station_km,
                st_near.station_code AS nearest_station_code,
                st_near.display_name AS nearest_station_name,
                st_ov.station_code AS nearest_overloaded_station_code,
                st_ov.display_name AS nearest_overloaded_station_name,
                ST_X(ST_Transform(ls.geom, 4326)) AS lon,
                ST_Y(ST_Transform(ls.geom, 4326)) AS lat
            FROM fnp.land_signals ls
            LEFT JOIN fnp.stations st_near ON st_near.id = ls.nearest_station_id
            LEFT JOIN fnp.stations st_ov ON st_ov.id = ls.nearest_overloaded_station_id
            ORDER BY COALESCE(ls.published_at, ls.fetched_at) DESC
            LIMIT 100
            """
        )
    ).mappings().all()

    items: list[dict[str, Any]] = []
    for r in rows:
        history = _load_zoning_history(db, signal_id=r["id"])
        cur_status = history[0]["status"] if history else "Unverified"

        if signal_type and signal_type != "ALL" and r["signal_type"] != signal_type:
            continue
        if zoning_status and zoning_status != "ALL" and cur_status != zoning_status:
            continue
        if area and area.strip() and area.strip().lower() not in (r["area"] or "").lower():
            continue

        items.append(
            {
                "id": r["id"],
                "source_url": r["source_url"],
                "source_title": r["source_title"],
                "headline": r["headline"],
                "area": r["area"],
                "signal_type": r["signal_type"],
                "impact_horizon": r["impact_horizon"],
                "published_at": r["published_at"].isoformat() if r["published_at"] else None,
                "fetched_at": r["fetched_at"].isoformat() if r["fetched_at"] else None,
                "evidence_excerpt": r["evidence_excerpt"],
                "ai_summary": r["ai_summary"],
                "summarizer_mode": r["summarizer_mode"],
                "validation_status": r["validation_status"],
                "nearest_station_code": r["nearest_station_code"],
                "nearest_station_name": r["nearest_station_name"],
                "nearest_overloaded_station_code": r["nearest_overloaded_station_code"],
                "nearest_overloaded_station_name": r["nearest_overloaded_station_name"],
                "distance_to_station_km": float(r["distance_to_station_km"]) if r["distance_to_station_km"] is not None else None,
                "longitude": float(r["lon"]) if r["lon"] is not None else None,
                "latitude": float(r["lat"]) if r["lat"] is not None else None,
                "current_zoning_status": cur_status,
                "zoning_review_history": history,
            }
        )

    return LandSignalsResponse(
        meta=build_meta(
            db,
            model_version="land-watch-1.0.0",
            extra_assumptions={
                "source_url_validation": "Exact match against fnp.ingested_articles.canonical_url (AD-008)",
                "evidence_validation": "Verbatim whitespace-normalized substring inside raw_text",
                "numeric_grounding": "Every number/percentage in summary must appear in raw_text",
                "nearest_station_method": "Deterministic Bahrain gazetteer + PostGIS/SCC graph (null if area unknown)",
                "zoning_gate": "Human-only append-only review trail via UPDA portal handoff",
            },
        ),
        upda_portal_url=settings.upda_portal_url,
        items=items,
    )


@router.post("/ingest", response_model=LandWatchIngestResponse)
def ingest_land_signals(
    payload: LandWatchIngestRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(require_roles("planner", "admin")),
    db: Session = Depends(get_db),
) -> LandWatchIngestResponse:
    settings = get_settings()
    if payload.run_async:
        job_id = uuid.uuid4()
        db.execute(
            text(
                """
                INSERT INTO fnp.jobs (id, job_type, status, payload, max_attempts)
                VALUES (:id, 'LAND_WATCH_INGEST', 'QUEUED', CAST(:payload AS jsonb), :max_attempts)
                """
            ),
            {
                "id": job_id,
                "payload": json.dumps({"feed_url": payload.feed_url}),
                "max_attempts": settings.worker_max_attempts,
            },
        )
        db.commit()
        return LandWatchIngestResponse(
            meta=build_meta(db, model_version="land-watch-1.0.0"),
            result={"status": "QUEUED", "job_id": str(job_id)},
        )

    graph = getattr(request.app.state, "road_graph", None)
    result = run_land_watch_ingestion(
        session=db,
        settings=settings,
        graph=graph,
        feed_url_override=payload.feed_url,
    )
    return LandWatchIngestResponse(
        meta=build_meta(db, model_version="land-watch-1.0.0"),
        result=result,
    )


@router.patch("/{signal_id}/zoning", response_model=ZoningReviewResponse)
def review_signal_zoning(
    signal_id: str,
    payload: ZoningReviewRequest,
    current_user: AuthenticatedUser = Depends(require_roles("zoning_reviewer", "admin")),
    db: Session = Depends(get_db),
) -> ZoningReviewResponse:
    """Append-only human zoning review entry for a Land Signal (identity strictly server-derived)."""
    try:
        uuid.UUID(signal_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid signal UUID") from exc

    exists = db.execute(
        text("SELECT 1 FROM fnp.land_signals WHERE id = CAST(:id AS uuid)"),
        {"id": signal_id},
    ).scalar()
    if not exists:
        raise HTTPException(status_code=404, detail=f"Land signal '{signal_id}' not found")

    # Anti-spoofing: ignore any client-supplied reviewer_reference; derive from verified token.
    db.execute(
        text(
            """
            INSERT INTO fnp.zoning_reviews (
                id, signal_id, parcel_reference, status,
                reviewer_reference, reviewed_by_user_id, official_reference_url, reviewed_at, notes
            )
            VALUES (
                :id, CAST(:sid AS uuid), :parcel, :status,
                :reviewer, CAST(:uid AS uuid), :url, NOW(), :notes
            )
            """
        ),
        {
            "id": uuid.uuid4(),
            "sid": signal_id,
            "parcel": payload.parcel_reference,
            "status": payload.status,
            "reviewer": current_user.audit_label,
            "uid": current_user.id,
            "url": payload.official_reference_url,
            "notes": payload.notes,
        },
    )
    db.commit()
    history = _load_zoning_history(db, signal_id=signal_id)
    return ZoningReviewResponse(
        meta=build_meta(db, model_version="land-watch-1.0.0"),
        signal_id=signal_id,
        current_zoning_status=history[0]["status"],
        zoning_review_history=history,
    )
