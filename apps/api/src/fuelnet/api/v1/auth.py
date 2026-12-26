"""Authentication and RBAC endpoints (`/api/v1/auth/*`)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from fuelnet.repositories.db import get_db
from fuelnet.security.auth import (
    ROLE_CAPABILITIES,
    AuthenticatedUser,
    create_access_token,
    get_current_user,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class UserPublic(BaseModel):
    id: str
    username: str
    display_name: str
    role: str
    permissions: list[str]


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_seconds: int
    user: UserPublic


class MeResponse(BaseModel):
    user: UserPublic


def _to_public(user: AuthenticatedUser) -> UserPublic:
    caps = ROLE_CAPABILITIES.get(user.role, {})
    perms = list(caps.get("permissions", []))  # type: ignore[arg-type]
    return UserPublic(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        role=user.role,
        permissions=perms,
    )


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> LoginResponse:
    row = db.execute(
        text(
            """
            SELECT id::text AS id, username, display_name, role, password_hash, active
            FROM fnp.users
            WHERE username = :u
            """
        ),
        {"u": payload.username.strip().lower()},
    ).mappings().first()
    if row is None or not row["active"] or not verify_password(payload.password, row["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user = AuthenticatedUser(
        id=row["id"],
        username=row["username"],
        display_name=row["display_name"],
        role=row["role"],
    )
    token, expires_in = create_access_token(user)
    return LoginResponse(
        access_token=token,
        expires_in_seconds=expires_in,
        user=_to_public(user),
    )


@router.get("/me", response_model=MeResponse)
def me(current_user: AuthenticatedUser = Depends(get_current_user)) -> MeResponse:
    return MeResponse(user=_to_public(current_user))


@router.get("/roles")
def list_roles() -> dict[str, object]:
    return {"roles": ROLE_CAPABILITIES}
