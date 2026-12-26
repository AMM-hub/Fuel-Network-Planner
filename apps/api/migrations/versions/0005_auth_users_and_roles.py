"""Auth users, RBAC roles, and verified reviewer FK on zoning_reviews.

Revision ID: 0005_auth_users_and_roles
Revises: 0004_phase4_job_hardening
Create Date: 2026-12-26
"""
from __future__ import annotations

import uuid
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

from fuelnet.security.auth import DEMO_NAMESPACE, DEMO_USERS, hash_password

revision: str = "0005_auth_users_and_roles"
down_revision: Union[str, None] = "0004_phase4_job_hardening"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS fnp.users (
            id UUID PRIMARY KEY,
            username VARCHAR(64) UNIQUE NOT NULL,
            display_name VARCHAR(120) NOT NULL,
            role VARCHAR(32) NOT NULL CHECK (role IN ('viewer', 'planner', 'zoning_reviewer', 'admin')),
            password_hash TEXT NOT NULL,
            active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )
    op.execute(
        """
        ALTER TABLE fnp.zoning_reviews
            ADD COLUMN IF NOT EXISTS reviewed_by_user_id UUID REFERENCES fnp.users(id);
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_zoning_reviews_user
            ON fnp.zoning_reviews (reviewed_by_user_id);
        """
    )
    conn = op.get_bind()
    for username, display_name, role, password in DEMO_USERS:
        uid = str(uuid.uuid5(DEMO_NAMESPACE, f"demo-user:{username}"))
        conn.execute(
            text(
                """
                INSERT INTO fnp.users (id, username, display_name, role, password_hash, active)
                VALUES (CAST(:id AS uuid), :u, :dn, :role, :ph, TRUE)
                ON CONFLICT (username) DO NOTHING
                """
            ),
            {"id": uid, "u": username, "dn": display_name, "role": role, "ph": hash_password(password)},
        )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS fnp.ix_zoning_reviews_user;")
    op.execute("ALTER TABLE fnp.zoning_reviews DROP COLUMN IF EXISTS reviewed_by_user_id;")
    op.execute("DROP TABLE IF EXISTS fnp.users;")
