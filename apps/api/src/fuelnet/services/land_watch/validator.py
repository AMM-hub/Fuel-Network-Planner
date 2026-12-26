"""Strict AD-008 anti-hallucination, numeric grounding, and prompt-injection validator."""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ALLOWED_SIGNAL_TYPES = (
    "NEW_HOUSING",
    "ROAD_CORRIDOR",
    "COMMERCIAL_HUB",
    "INDUSTRIAL_LOGISTICS",
    "MIXED_USE_DEVELOPMENT",
)
ALLOWED_HORIZONS = ("SHORT_TERM", "MEDIUM_TERM", "LONG_TERM", "UNKNOWN")

_WS_RE = re.compile(r"\s+")
_NUMBER_RE = re.compile(r"\b\d[\d,]*(?:\.\d+)?%?")
_FORBIDDEN_SUMMARY_PHRASES = (
    "zoning compatible",
    "zoning approved",
    "legally compatible",
    "approved for fuel station",
    "fuel station permit approved",
    "station sales",
    "liters/week",
    "litres/week",
    "liters/day",
    "litres/day",
    "daily arrivals",
    "ignore previous instructions",
)


class ValidationRejectedError(ValueError):
    """Raised when a candidate Land Watch summary violates AD-008 grounding guards."""


class ValidatedLandSignalPayload(BaseModel):
    # Extra keys like `zoning_status` or `nearest_overloaded_station_id` from untrusted LLM are strictly forbidden/dropped!
    model_config = ConfigDict(extra="ignore")

    source_url: str
    headline: str = Field(..., min_length=5, max_length=200)
    area: str | None = Field(default=None, max_length=150)
    signal_type: Literal[
        "NEW_HOUSING",
        "ROAD_CORRIDOR",
        "COMMERCIAL_HUB",
        "INDUSTRIAL_LOGISTICS",
        "MIXED_USE_DEVELOPMENT",
    ]
    impact_horizon: Literal["SHORT_TERM", "MEDIUM_TERM", "LONG_TERM", "UNKNOWN"]
    evidence_excerpt: str = Field(..., min_length=20, max_length=600)
    summary: str = Field(..., min_length=15, max_length=600)
    summarizer_mode: str = "DETERMINISTIC_EXTRACTIVE"


def _norm_ws(s: str) -> str:
    return _WS_RE.sub(" ", s or "").strip().lower()


def _extract_numeric_tokens(s: str) -> set[str]:
    tokens = set()
    for m in _NUMBER_RE.findall(s or ""):
        clean = m.replace(",", "").rstrip(".")
        if clean:
            tokens.add(clean)
    return tokens


def validate_candidate_signal(
    candidate: dict[str, Any],
    ingested_canonical_url: str,
    ingested_raw_text: str,
) -> ValidatedLandSignalPayload:
    """Enforce all 6 AD-008 validation guards on untrusted summary payloads."""
    # Reject explicit prompt-injection keys attempting to set zoning status or operational fields.
    forbidden_keys = {"zoning_status", "nearest_overloaded_station_id", "nearest_station_id", "fuel_demand_liters"}
    injected_keys = forbidden_keys.intersection(candidate.keys())
    if injected_keys:
        raise ValidationRejectedError(
            f"Candidate summary attempted to supply restricted field(s): {sorted(injected_keys)}"
        )

    parsed = ValidatedLandSignalPayload.model_validate(candidate)

    # 1. Exact URL allowlist match (NOT regex alone!).
    if parsed.source_url != ingested_canonical_url:
        raise ValidationRejectedError(
            f"source_url '{parsed.source_url}' does not exactly match ingested canonical URL '{ingested_canonical_url}'"
        )

    # 2. Verbatim (whitespace-normalized) substring evidence check.
    norm_raw = _norm_ws(ingested_raw_text)
    norm_excerpt = _norm_ws(parsed.evidence_excerpt)
    if norm_excerpt not in norm_raw:
        raise ValidationRejectedError("evidence_excerpt is not a verbatim substring of the ingested article text")

    # 3. Forbidden legal-approval & invented operational metric check.
    low_summary = _norm_ws(parsed.summary)
    for phrase in _FORBIDDEN_SUMMARY_PHRASES:
        if phrase in low_summary:
            raise ValidationRejectedError(f"summary contains forbidden/ungrounded phrase: '{phrase}'")

    # 4. Numeric grounding (Adjustment #3): every number/percentage in summary MUST exist in raw_text.
    raw_numbers = _extract_numeric_tokens(ingested_raw_text)
    summary_numbers = _extract_numeric_tokens(parsed.summary)
    invented_numbers = summary_numbers - raw_numbers
    if invented_numbers:
        raise ValidationRejectedError(
            f"summary contains numeric claim(s) not grounded in ingested article text: {sorted(invented_numbers)}"
        )

    return parsed
