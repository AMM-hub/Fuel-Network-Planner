"""Phase 3 schema: scenario traceability, scenario dispatch comparison, Land Watch grounding, append-only zoning reviews.

Revision ID: 0003_phase3_simulator_and_land_watch
Revises: 0002_phase2_dispatch_metadata
Create Date: 2026-12-25
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0003_phase3_sim_land_watch"
down_revision: Union[str, None] = "0002_phase2_dispatch_metadata"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
ALTER TABLE fnp.simulation_scenarios
    ADD COLUMN IF NOT EXISTS baseline_scenario_key VARCHAR(64) NOT NULL DEFAULT 'demo-42017',
    ADD COLUMN IF NOT EXISTS model_version VARCHAR(50) NOT NULL DEFAULT 'simulator-1.0.0',
    ADD COLUMN IF NOT EXISTS input_hash VARCHAR(64) NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS assumptions JSONB NOT NULL DEFAULT '{}'::jsonb;

CREATE TABLE IF NOT EXISTS fnp.simulation_dispatch_comparisons (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    scenario_id UUID NOT NULL REFERENCES fnp.simulation_scenarios(id) ON DELETE CASCADE,
    status VARCHAR(25) NOT NULL DEFAULT 'QUEUED',
    solver_status VARCHAR(30),
    runtime_ms INTEGER,
    baseline_summary JSONB,
    post_intervention_summary JSONB,
    delta_summary JSONB,
    post_intervention_routes JSONB NOT NULL DEFAULT '[]'::jsonb,
    unserved_orders JSONB NOT NULL DEFAULT '[]'::jsonb,
    assumptions JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_sim_dispatch_scenario
    ON fnp.simulation_dispatch_comparisons (scenario_id, created_at DESC);

ALTER TABLE fnp.ingested_articles
    ADD COLUMN IF NOT EXISTS raw_text TEXT NOT NULL DEFAULT '';

ALTER TABLE fnp.land_signals
    ADD COLUMN IF NOT EXISTS nearest_overloaded_station_id UUID REFERENCES fnp.stations(id),
    ADD COLUMN IF NOT EXISTS distance_to_station_km NUMERIC(8,2),
    ADD COLUMN IF NOT EXISTS summarizer_mode VARCHAR(30) NOT NULL DEFAULT 'DETERMINISTIC_EXTRACTIVE',
    ADD COLUMN IF NOT EXISTS validation_status VARCHAR(20) NOT NULL DEFAULT 'VALIDATED';

ALTER TABLE fnp.zoning_reviews
    ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
CREATE INDEX IF NOT EXISTS ix_zoning_reviews_signal
    ON fnp.zoning_reviews (signal_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_zoning_reviews_scenario
    ON fnp.zoning_reviews (scenario_id, created_at DESC);
        """
    )


def downgrade() -> None:
    op.execute(
        """
DROP INDEX IF EXISTS fnp.ix_zoning_reviews_scenario;
DROP INDEX IF EXISTS fnp.ix_zoning_reviews_signal;
ALTER TABLE fnp.zoning_reviews DROP COLUMN IF EXISTS created_at;

ALTER TABLE fnp.land_signals
    DROP COLUMN IF EXISTS validation_status,
    DROP COLUMN IF EXISTS summarizer_mode,
    DROP COLUMN IF EXISTS distance_to_station_km,
    DROP COLUMN IF EXISTS nearest_overloaded_station_id;

ALTER TABLE fnp.ingested_articles DROP COLUMN IF EXISTS raw_text;

DROP TABLE IF EXISTS fnp.simulation_dispatch_comparisons CASCADE;

ALTER TABLE fnp.simulation_scenarios
    DROP COLUMN IF EXISTS assumptions,
    DROP COLUMN IF EXISTS input_hash,
    DROP COLUMN IF EXISTS model_version,
    DROP COLUMN IF EXISTS baseline_scenario_key;
        """
    )
