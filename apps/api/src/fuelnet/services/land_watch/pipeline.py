"""End-to-end Land Watch ingestion, summarization, AD-008 validation, and persistence."""
from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from fuelnet.adapters.llm.summarizer import summarize_article
from fuelnet.adapters.rss.feed_ingestor import (
    load_feed_bytes,
    parse_rss_xml,
    persist_ingested_articles,
)
from fuelnet.config.settings import Settings
from fuelnet.domain.geography.road_graph import DirectedRoadGraph
from fuelnet.services.land_watch.gazetteer import resolve_nearest_stations
from fuelnet.services.land_watch.validator import ValidationRejectedError, validate_candidate_signal

logger = logging.getLogger("fuelnet.land_watch")


def run_land_watch_ingestion(
    session: Session,
    settings: Settings,
    graph: DirectedRoadGraph | None = None,
    feed_url_override: str | None = None,
) -> dict[str, Any]:
    """Ingest RSS feed -> persist allowlist -> summarize -> AD-008 validate -> persist signals."""
    default_seed_feed = str(settings.data_dir / "public" / "bahrain" / "land_watch_seed_feed.xml")
    feed_target = feed_url_override or default_seed_feed
    canonical_feed_key = feed_url_override or "synthetic://bahrain-land-watch-seed-feed"
    source_name = "Bahrain Public Announcements (Synthetic Demo Feed)" if feed_target == default_seed_feed else "Configured RSS Feed"

    xml_bytes = load_feed_bytes(feed_target)
    raw_items = parse_rss_xml(xml_bytes)
    src_id, persisted_articles = persist_ingested_articles(
        session=session,
        source_name=source_name,
        feed_url=canonical_feed_key,
        items=raw_items,
    )

    accepted = 0
    rejected: list[dict[str, str]] = []

    for art in persisted_articles:
        candidate = summarize_article(
            canonical_url=art["canonical_url"],
            title=art["title"],
            raw_text=art["raw_text"],
            settings=settings,
        )
        try:
            validated = validate_candidate_signal(
                candidate=candidate,
                ingested_canonical_url=art["canonical_url"],
                ingested_raw_text=art["raw_text"],
            )
        except ValidationRejectedError as exc:
            rejected.append({"url": art["canonical_url"], "reason": str(exc)})
            logger.warning("Rejected Land Watch candidate %s: %s", art["canonical_url"], exc)
            continue

        # Deterministic PostGIS / SCC lookup — NEVER accepted from LLM!
        match = resolve_nearest_stations(session, graph, validated.area)
        geom_sql = (
            "ST_SetSRID(ST_MakePoint(:mx, :my), 32639)"
            if (match.x is not None and match.y is not None)
            else "NULL"
        )
        params: dict[str, Any] = {
            "id": uuid.uuid4(),
            "src_id": src_id,
            "art_id": art["id"],
            "url": validated.source_url,
            "source_title": art["title"],
            "headline": validated.headline,
            "area": match.canonical_area or validated.area,
            "signal_type": validated.signal_type,
            "nearest_sid": match.nearest_station_id,
            "nearest_ov_sid": match.nearest_overloaded_station_id,
            "dist_km": match.distance_to_station_km,
            "horizon": validated.impact_horizon,
            "pub": art["published_at"],
            "excerpt": validated.evidence_excerpt,
            "summary": validated.summary,
            "mode": validated.summarizer_mode,
        }
        if match.x is not None and match.y is not None:
            params["mx"] = match.x
            params["my"] = match.y

        session.execute(
            text(
                f"""
                INSERT INTO fnp.land_signals (
                    id, news_source_id, ingested_article_id, source_url, source_title,
                    headline, area, signal_type, nearest_station_id,
                    nearest_overloaded_station_id, distance_to_station_km,
                    impact_horizon, published_at, evidence_excerpt, ai_summary,
                    summarizer_mode, validation_status, geom
                )
                VALUES (
                    :id, CAST(:src_id AS uuid), CAST(:art_id AS uuid), :url, :source_title,
                    :headline, :area, :signal_type, CAST(:nearest_sid AS uuid),
                    CAST(:nearest_ov_sid AS uuid), :dist_km,
                    :horizon, :pub, :excerpt, :summary,
                    :mode, 'VALIDATED', {geom_sql}
                )
                ON CONFLICT (news_source_id, source_url) DO UPDATE SET
                    headline = EXCLUDED.headline,
                    area = EXCLUDED.area,
                    signal_type = EXCLUDED.signal_type,
                    nearest_station_id = EXCLUDED.nearest_station_id,
                    nearest_overloaded_station_id = EXCLUDED.nearest_overloaded_station_id,
                    distance_to_station_km = EXCLUDED.distance_to_station_km,
                    impact_horizon = EXCLUDED.impact_horizon,
                    evidence_excerpt = EXCLUDED.evidence_excerpt,
                    ai_summary = EXCLUDED.ai_summary,
                    summarizer_mode = EXCLUDED.summarizer_mode,
                    validation_status = 'VALIDATED',
                    geom = EXCLUDED.geom
                """
            ),
            params,
        )
        accepted += 1

    session.commit()
    return {
        "source_id": src_id,
        "feed_url": canonical_feed_key,
        "articles_ingested": len(persisted_articles),
        "signals_validated": accepted,
        "signals_rejected": len(rejected),
        "rejected_details": rejected,
    }
