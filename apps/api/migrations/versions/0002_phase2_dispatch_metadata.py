"""Add Phase 2 dispatch run summary/unserved JSONB and stop congestion-band columns.

Revision ID: 0002_phase2_dispatch_metadata
Revises: 0001_initial_schema
Create Date: 2026-12-25
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0002_phase2_dispatch_metadata"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
ALTER TABLE fnp.dispatch_runs
    ADD COLUMN IF NOT EXISTS summary JSONB,
    ADD COLUMN IF NOT EXISTS unserved_orders JSONB NOT NULL DEFAULT '[]'::jsonb;

ALTER TABLE fnp.dispatch_stops
    ADD COLUMN IF NOT EXISTS congestion_band VARCHAR(30),
    ADD COLUMN IF NOT EXISTS peak_penalty_incurred NUMERIC(12,2) NOT NULL DEFAULT 0;
        """
    )


def downgrade() -> None:
    op.execute(
        """
ALTER TABLE fnp.dispatch_stops
    DROP COLUMN IF EXISTS peak_penalty_incurred,
    DROP COLUMN IF EXISTS congestion_band;

ALTER TABLE fnp.dispatch_runs
    DROP COLUMN IF EXISTS unserved_orders,
    DROP COLUMN IF EXISTS summary;
        """
    )
