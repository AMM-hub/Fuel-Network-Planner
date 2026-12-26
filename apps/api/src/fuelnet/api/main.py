"""Compatibility re-export for older imports (`fuelnet.api.main:app`)."""
from fuelnet.main import app, create_app

__all__ = ["app", "create_app"]
