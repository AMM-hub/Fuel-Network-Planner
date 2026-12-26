"""Integration tests for Phase 4 worker backoff, dead-lettering, and stale-lock reclamation."""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text

from fuelnet.config.settings import get_settings
from fuelnet.repositories.db import get_session_factory, reset_engine
from fuelnet.worker.runner import process_job, reclaim_stale_running_jobs


def _resolve_default_db_url() -> str:
    env_url = os.environ.get("DATABASE_URL")
    if env_url:
        return env_url
    env_file = Path(__file__).resolve().parents[4] / ".env"
    values: dict[str, str] = {}
    if env_file.exists():
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip()
    pwd = values.get("POSTGRES_PASSWORD", "fuelnet_dev_only")
    port = values.get("POSTGRES_HOST_PORT", "5436")
    return f"postgresql+psycopg://fuelnet:{pwd}@localhost:{port}/fuelnet"


@pytest.fixture(scope="module")
def db_session():
    os.environ["DATABASE_URL"] = _resolve_default_db_url()
    get_settings.cache_clear()
    reset_engine()
    factory = get_session_factory()
    with factory() as session:
        yield session


def test_exponential_backoff_and_dead_letter_on_repeated_failure(db_session):
    jid = uuid.uuid4()
    try:
        db_session.execute(
            text(
                """
                INSERT INTO fnp.jobs (id, job_type, status, payload, attempts, max_attempts, locked_at, heartbeat_at)
                VALUES (:id, 'PHASE4_ALWAYS_FAIL', 'RUNNING', '{}'::jsonb, 1, 2, NOW(), NOW())
                """
            ),
            {"id": jid},
        )
        db_session.commit()

        # Attempt 1 fails -> QUEUED with exponential backoff & dead_letter=False
        process_job(
            db_session,
            {"id": str(jid), "job_type": "PHASE4_ALWAYS_FAIL", "payload": {}, "attempts": 1, "max_attempts": 2},
        )
        r1 = db_session.execute(
            text(
                """
                SELECT status, (available_at > NOW()) AS backed_off, error_detail
                FROM fnp.jobs WHERE id = :id
                """
            ),
            {"id": jid},
        ).mappings().first()
        assert r1["status"] == "QUEUED"
        assert r1["backed_off"] is True
        assert r1["error_detail"]["dead_letter"] is False
        assert r1["error_detail"]["error_type"] == "NotImplementedError"

        # Attempt 2 fails -> dead-letter FAILED
        process_job(
            db_session,
            {"id": str(jid), "job_type": "PHASE4_ALWAYS_FAIL", "payload": {}, "attempts": 2, "max_attempts": 2},
        )
        r2 = db_session.execute(
            text("SELECT status, locked_at, heartbeat_at, error_detail FROM fnp.jobs WHERE id = :id"),
            {"id": jid},
        ).mappings().first()
        assert r2["status"] == "FAILED"
        assert r2["locked_at"] is None
        assert r2["heartbeat_at"] is None
        assert r2["error_detail"]["dead_letter"] is True
        assert r2["error_detail"]["attempt"] == 2
    finally:
        db_session.execute(text("DELETE FROM fnp.jobs WHERE id = :id"), {"id": jid})
        db_session.commit()


def test_reclaim_stale_running_jobs_requeues_or_dead_letters_with_sync(db_session):
    jid_requeue = uuid.uuid4()
    jid_dead = uuid.uuid4()
    comp_id = uuid.uuid4()
    scen_id = uuid.uuid4()
    mrun_id = uuid.uuid4()

    try:
        # Minimal model_run + scenario for FK on simulation_dispatch_comparisons
        db_session.execute(
            text(
                """
                INSERT INTO fnp.model_runs (id, model_type, model_version, input_hash, assumptions, provenance, synthetic_baseline, is_estimate)
                VALUES (:id, 'WHAT_IF_SIMULATION', 'test', 'hash', '{}'::jsonb, '{}'::jsonb, TRUE, TRUE)
                """
            ),
            {"id": mrun_id},
        )
        db_session.execute(
            text(
                """
                INSERT INTO fnp.simulation_scenarios (id, model_run_id, scenario_name, request_payload, result_payload)
                VALUES (:id, :mrid, 'Worker Dead-Letter Test', '{}'::jsonb, '{}'::jsonb)
                """
            ),
            {"id": scen_id, "mrid": mrun_id},
        )
        db_session.execute(
            text(
                """
                INSERT INTO fnp.simulation_dispatch_comparisons (id, scenario_id, status)
                VALUES (:id, :sid, 'RUNNING')
                """
            ),
            {"id": comp_id, "sid": scen_id},
        )

        # Case A: attempts < max_attempts -> requeue with backoff (90s stale: >60s test timeout, <120s live worker timeout)
        db_session.execute(
            text(
                """
                INSERT INTO fnp.jobs (id, job_type, status, payload, attempts, max_attempts, locked_at, heartbeat_at)
                VALUES (:id, 'NOOP_HEALTH', 'RUNNING', '{}'::jsonb, 1, 3, NOW() - interval '90 seconds', NULL)
                """
            ),
            {"id": jid_requeue},
        )
        # Case B: attempts >= max_attempts (Guard #1) -> dead-letter FAILED + sync comparison
        db_session.execute(
            text(
                """
                INSERT INTO fnp.jobs (id, job_type, status, payload, attempts, max_attempts, locked_at, heartbeat_at)
                VALUES (:id, 'SCENARIO_EXACT_DISPATCH', 'RUNNING', CAST(:payload AS jsonb), 3, 3, NOW() - interval '90 seconds', NOW() - interval '90 seconds')
                """
            ),
            {"id": jid_dead, "payload": json.dumps({"comparison_id": str(comp_id), "scenario_id": str(scen_id)})},
        )
        db_session.commit()

        summary = reclaim_stale_running_jobs(db_session, lock_timeout_seconds=60, backoff_base_seconds=5.0)
        assert summary["requeued"] >= 1
        assert summary["dead_lettered"] >= 1

        ra = db_session.execute(
            text("SELECT status, (available_at > NOW()) AS backed_off, error_detail FROM fnp.jobs WHERE id = :id"),
            {"id": jid_requeue},
        ).mappings().first()
        assert ra["status"] == "QUEUED"
        assert ra["backed_off"] is True
        assert ra["error_detail"]["dead_letter"] is False

        rb = db_session.execute(
            text("SELECT status, error_detail FROM fnp.jobs WHERE id = :id"),
            {"id": jid_dead},
        ).mappings().first()
        assert rb["status"] == "FAILED"
        assert rb["error_detail"]["dead_letter"] is True
        assert rb["error_detail"]["error_type"] == "StaleLockTimeout"

        comp_status = db_session.execute(
            text("SELECT status, solver_status FROM fnp.simulation_dispatch_comparisons WHERE id = :id"),
            {"id": comp_id},
        ).mappings().first()
        assert comp_status["status"] == "FAILED"
        assert comp_status["solver_status"] == "ERROR"
    finally:
        db_session.execute(text("DELETE FROM fnp.jobs WHERE id IN (:a, :b)"), {"a": jid_requeue, "b": jid_dead})
        db_session.execute(text("DELETE FROM fnp.simulation_dispatch_comparisons WHERE id = :id"), {"id": comp_id})
        db_session.execute(text("DELETE FROM fnp.simulation_scenarios WHERE id = :id"), {"id": scen_id})
        db_session.execute(text("DELETE FROM fnp.model_runs WHERE id = :id"), {"id": mrun_id})
        db_session.commit()
