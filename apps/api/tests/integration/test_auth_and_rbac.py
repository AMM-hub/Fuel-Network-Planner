"""Integration tests for PBKDF2 auth, Bearer tokens, RBAC, and anti-spoofing zoning audit."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from fuelnet.config.settings import get_settings
from fuelnet.main import create_app
from fuelnet.repositories.db import get_session_factory, reset_engine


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
    with get_session_factory()() as session:
        yield session


@pytest.fixture(scope="module")
def api_client(db_session):
    with TestClient(create_app()) as client:
        yield client


def _login_headers(client: TestClient, username: str, password: str) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_unauthenticated_and_tampered_tokens_return_401(api_client):
    assert api_client.get("/api/v1/auth/me").status_code == 401
    assert api_client.post("/api/v1/dispatch/runs", json={}).status_code == 401
    assert api_client.post("/api/v1/land-signals/ingest", json={}).status_code == 401
    assert api_client.patch(
        "/api/v1/land-signals/00000000-0000-0000-0000-000000000001/zoning",
        json={"status": "Shortlisted"},
    ).status_code == 401
    assert api_client.post(
        "/api/v1/simulations/what-if",
        json={
            "candidate_site": {"longitude": 50.538, "latitude": 26.236, "snap_max_distance_m": 250},
            "model_options": {"save_scenario": True},
        },
    ).status_code == 401

    # Tampered signature must be rejected
    bad_headers = {"Authorization": "Bearer abc.def.tampered"}
    assert api_client.get("/api/v1/auth/me", headers=bad_headers).status_code == 401
    assert api_client.post("/api/v1/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401


def test_rbac_role_matrix_and_zoning_anti_spoofing(api_client, db_session):
    viewer_h = _login_headers(api_client, "viewer", "viewer123")
    planner_h = _login_headers(api_client, "planner", "planner123")
    reviewer_h = _login_headers(api_client, "reviewer", "reviewer123")

    # Viewer is strictly read-only
    assert api_client.get("/api/v1/auth/me", headers=viewer_h).json()["user"]["role"] == "viewer"
    assert api_client.post("/api/v1/dispatch/runs", json={}, headers=viewer_h).status_code == 403
    assert api_client.post("/api/v1/land-signals/ingest", json={}, headers=viewer_h).status_code == 403
    assert api_client.patch(
        "/api/v1/land-signals/00000000-0000-0000-0000-000000000001/zoning",
        json={"status": "Shortlisted"},
        headers=viewer_h,
    ).status_code == 403

    # Planner can ingest & queue dispatch, but CANNOT record zoning reviews
    ing = api_client.post("/api/v1/land-signals/ingest", json={}, headers=planner_h)
    assert ing.status_code == 200
    sig_id = api_client.get("/api/v1/land-signals").json()["items"][0]["id"]
    assert api_client.patch(
        f"/api/v1/land-signals/{sig_id}/zoning",
        json={"status": "Shortlisted"},
        headers=planner_h,
    ).status_code == 403

    # Zoning reviewer CANNOT run dispatch or ingest, CAN record zoning with verified identity overriding spoofed name
    assert api_client.post("/api/v1/dispatch/runs", json={}, headers=reviewer_h).status_code == 403
    assert api_client.post("/api/v1/land-signals/ingest", json={}, headers=reviewer_h).status_code == 403

    rev = api_client.patch(
        f"/api/v1/land-signals/{sig_id}/zoning",
        json={
            "status": "Shortlisted",
            "parcel_reference": "RBAC-TEST-1",
            "reviewer_reference": "Forged CEO Name",
            "notes": "RBAC anti-spoofing test",
        },
        headers=reviewer_h,
    )
    assert rev.status_code == 200, rev.text
    latest = rev.json()["zoning_review_history"][0]
    assert latest["reviewer_reference"] == "UPDA Zoning Reviewer (reviewer, zoning_reviewer)"
    assert latest["reviewer_reference"] != "Forged CEO Name"
    assert latest["reviewed_by_user_id"] is not None

    # Clean up test review row
    db_session.execute(text("DELETE FROM fnp.zoning_reviews WHERE notes = 'RBAC anti-spoofing test'"))
    db_session.commit()
