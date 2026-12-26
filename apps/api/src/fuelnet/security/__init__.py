"""Authentication and role-based access control utilities."""
from fuelnet.security.auth import (
    ALL_ROLES,
    DEMO_USERS,
    AuthenticatedUser,
    create_access_token,
    decode_access_token,
    ensure_default_demo_users,
    get_current_user,
    get_optional_user,
    hash_password,
    require_roles,
    verify_password,
)

__all__ = [
    "ALL_ROLES",
    "DEMO_USERS",
    "AuthenticatedUser",
    "create_access_token",
    "decode_access_token",
    "ensure_default_demo_users",
    "get_current_user",
    "get_optional_user",
    "hash_password",
    "require_roles",
    "verify_password",
]
