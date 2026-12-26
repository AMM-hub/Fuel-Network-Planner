"""Phase 4 job hardening: error_detail JSONB and heartbeat_at for stale-lock reclamation.

Revision ID: 0004_phase4_job_hardening
Revises: 0003_phase3_sim_land_watch
Create Date: 2026-12-25
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0004_phase4_job_hardening"
down_revision: Union[str, None] = "0003_phase3_sim_land_watch"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE fnp.jobs
            ADD COLUMN IF NOT EXISTS error_detail JSONB,
            ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMPTZ;

        CREATE INDEX IF NOT EXISTS ix_jobs_running_lock
            ON fnp.jobs (status, heartbeat_at, locked_at)
            WHERE status = 'RUNNING';
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP INDEX IF EXISTS fnp.ix_jobs_running_lock;

        ALTER TABLE fnp.jobs
            DROP COLUMN IF EXISTS heartbeat_at,
            DROP COLUMN IF EXISTS error_detail;
        """
    )
