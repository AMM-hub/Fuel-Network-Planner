"""Pure-stdlib PBKDF2 password hashing, HMAC-SHA256 Bearer tokens, and FastAPI RBAC."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Callable

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from fuelnet.config.settings import get_settings
from fuelnet.repositories.db import get_db

PBKDF2_ITERATIONS = 200_000
ALL_ROLES = ("viewer", "planner", "zoning_reviewer", "admin")

ROLE_CAPABILITIES: dict[str, dict[str, object]] = {
    "viewer": {
        "label": "Viewer",
        "description": "Read-only dashboards, diagnostics, expansion comparison, and What-If preview.",
        "permissions": ["read_analytics", "what_if_preview"],
    },
    "planner": {
        "label": "Network Planner",
        "description": "Viewer access plus tanker optimization runs, saved scenarios, exact OR-Tools VRP, and feed ingestion.",
        "permissions": ["read_analytics", "what_if_preview", "run_dispatch", "save_scenarios", "ingest_land_watch"],
    },
    "zoning_reviewer": {
        "label": "UPDA Zoning Reviewer",
        "description": "Viewer access plus append-only human zoning verification on signals and saved scenarios.",
        "permissions": ["read_analytics", "what_if_preview", "review_zoning"],
    },
    "admin": {
        "label": "Administrator",
        "description": "Full access across planning mutations, feed ingestion, and human zoning review decisions.",
        "permissions": ["read_analytics", "what_if_preview", "run_dispatch", "save_scenarios", "ingest_land_watch", "review_zoning"],
    },
}

DEMO_NAMESPACE = uuid.UUID("a3f0791e-1d82-4a2b-9e65-5f2a903f44c1")

# Demo-only accounts seeded idempotently for local/portfolio evaluation.
DEMO_USERS: tuple[tuple[str, str, str, str], ...] = (
    ("viewer", "Read-Only Viewer", "viewer", "viewer123"),
    ("planner", "Network Operations Planner", "planner", "planner123"),
    ("reviewer", "UPDA Zoning Reviewer", "zoning_reviewer", "reviewer123"),
    ("admin", "System Administrator", "admin", "admin123"),
)


@dataclass(frozen=True)
class AuthenticatedUser:
    id: str
    username: str
    display_name: str
    role: str

    @property
    def audit_label(self) -> str:
        return f"{self.display_name} ({self.username}, {self.role})"


def hash_password(password: str, salt_hex: str | None = None) -> str:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, iter_str, salt_hex, expected_hex = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(expected_hex)
    except (ValueError, TypeError):
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + padding).encode("ascii"))


def create_access_token(
    user: AuthenticatedUser,
    secret_key: str | None = None,
    ttl_minutes: int | None = None,
) -> tuple[str, int]:
    settings = get_settings()
    secret = (secret_key or settings.auth_secret_key).encode("utf-8")
    ttl_sec = int((ttl_minutes if ttl_minutes is not None else settings.auth_token_ttl_minutes) * 60)
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "iat": now,
        "exp": now + ttl_sec,
    }
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(secret, signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}", ttl_sec


def decode_access_token(token: str, secret_key: str | None = None) -> dict[str, object]:
    settings = get_settings()
    secret = (secret_key or settings.auth_secret_key).encode("utf-8")
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("Malformed token")
    h_b64, p_b64, s_b64 = parts
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    expected_sig = hmac.new(secret, signing_input, hashlib.sha256).digest()
    try:
        actual_sig = _b64url_decode(s_b64)
    except Exception as exc:
        raise ValueError("Invalid token signature encoding") from exc
    if not hmac.compare_digest(actual_sig, expected_sig):
        raise ValueError("Invalid token signature")
    try:
        payload = json.loads(_b64url_decode(p_b64).decode("utf-8"))
    except Exception as exc:
        raise ValueError("Invalid token payload") from exc
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or int(exp) <= int(time.time()):
        raise ValueError("Token expired")
    if payload.get("role") not in ALL_ROLES or not payload.get("sub"):
        raise ValueError("Invalid token claims")
    return payload


def _extract_bearer_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization") or ""
    if not auth_header:
        return None
    parts = auth_header.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header; expected 'Bearer <token>'",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return parts[1].strip()


def get_optional_user(request: Request, db: Session = Depends(get_db)) -> AuthenticatedUser | None:
    token = _extract_bearer_token(request)
    if token is None:
        return None
    try:
        claims = decode_access_token(token)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired access token: {exc}",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    row = db.execute(
        text(
            """
            SELECT id::text AS id, username, display_name, role, active
            FROM fnp.users
            WHERE id = CAST(:uid AS uuid)
            """
        ),
        {"uid": str(claims["sub"])},
    ).mappings().first()
    if row is None or not row["active"]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account not found or inactive",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return AuthenticatedUser(
        id=row["id"],
        username=row["username"],
        display_name=row["display_name"],
        role=row["role"],
    )


def get_current_user(user: AuthenticatedUser | None = Depends(get_optional_user)) -> AuthenticatedUser:
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Sign in via POST /api/v1/auth/login.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_roles(*allowed_roles: str) -> Callable[[AuthenticatedUser], AuthenticatedUser]:
    allowed = set(allowed_roles)

    def _checker(user: AuthenticatedUser = Depends(get_current_user)) -> AuthenticatedUser:
        if user.role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{user.role}' is not permitted; requires one of {sorted(allowed)}.",
            )
        return user

    return _checker


def ensure_default_demo_users(session: Session) -> None:
    """Idempotently seed demo evaluation accounts (viewer, planner, reviewer, admin)."""
    for username, display_name, role, password in DEMO_USERS:
        uid = uuid.uuid5(DEMO_NAMESPACE, f"demo-user:{username}")
        exists = session.execute(
            text("SELECT 1 FROM fnp.users WHERE username = :u"),
            {"u": username},
        ).scalar()
        if exists:
            continue
        session.execute(
            text(
                """
                INSERT INTO fnp.users (id, username, display_name, role, password_hash, active)
                VALUES (:id, :u, :dn, :role, :ph, TRUE)
                ON CONFLICT (username) DO NOTHING
                """
            ),
            {
                "id": uid,
                "u": username,
                "dn": display_name,
                "role": role,
                "ph": hash_password(password),
            },
        )
    session.commit()
