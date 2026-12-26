"""Shared API response metadata schemas (AD-009 estimate transparency)."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ResponseMeta(BaseModel):
    estimate: bool = True
    estimate_label: str = "ESTIMATE — Synthetic Baseline"
    baseline: str = "SYNTHETIC"
    timezone: str = "Asia/Bahrain"
    model_version: str
    scenario_id: str | None = None
    data_generated_at: str | None = None
    assumptions_available: bool = True
    assumptions: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)
