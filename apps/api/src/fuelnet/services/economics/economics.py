"""Lightweight synthetic investment economics module (AD-003).

All outputs are explicitly labeled ESTIMATE and decoupled from core mathematical models.
"""
from __future__ import annotations

from dataclasses import dataclass

MODEL_VERSION = "economics-1.1.0"

# Blended GCC forecourt contribution margin benchmark (synthetic BHD / litre):
#   0.018 BHD/L retail fuel margin
# + 0.027 BHD/L ancillary non-fuel forecourt contribution (C-store, coffee, car-wash, ATM lease
#   equivalent ~1.08 BHD per 40 L fill-up; non-fuel typically generates 40-60% of forecourt margin).
DEFAULT_MARGIN_BREAKDOWN_BHD_PER_L: dict[str, float] = {
    "fuel_retail_margin": 0.018,
    "ancillary_non_fuel_margin": 0.027,
}
DEFAULT_CONTRIBUTION_MARGIN_BHD_PER_L = 0.045

DEFAULT_OPTION_COSTS: dict[str, tuple[float, float, float]] = {
    # (capex_bhd, annual_opex_bhd, annual_maintenance_bhd)
    # Synthetic Bahrain modular leased-land benchmarks (excludes freehold land speculation).
    "OPERATIONAL_FIX": (18_000.0, 12_000.0, 2_500.0),
    "SITE_EXPANSION": (135_000.0, 18_000.0, 6_000.0),
    "NEW_STATION": (360_000.0, 42_000.0, 10_000.0),
}

COST_ASSUMPTION_NOTES: dict[str, str] = {
    "OPERATIONAL_FIX": "Workflow automation, lane signage, POS upgrades, and lean shift staffing (no new bays).",
    "SITE_EXPANSION": "Additional multi-product dispenser islands, underground tank extension, canopy tie-in, and minor opex.",
    "NEW_STATION": "Modular 6+2 bay station on leased municipal/commercial parcel (excludes freehold land), lean crew, utilities & HSE maintenance.",
}


@dataclass(frozen=True)
class EconomicsInputs:
    capex_bhd: float
    annual_opex_bhd: float
    annual_maintenance_bhd: float
    contribution_margin_bhd_per_l: float = DEFAULT_CONTRIBUTION_MARGIN_BHD_PER_L
    discount_rate: float = 0.08
    horizon_years: int = 10

    def validate(self) -> None:
        if self.capex_bhd < 0.0:
            raise ValueError("capex_bhd must be >= 0")
        if self.annual_opex_bhd < 0.0 or self.annual_maintenance_bhd < 0.0:
            raise ValueError("annual_opex_bhd and annual_maintenance_bhd must be >= 0")
        if self.contribution_margin_bhd_per_l < 0.0:
            raise ValueError("contribution_margin_bhd_per_l must be >= 0")
        if self.discount_rate < 0.0 or self.discount_rate >= 1.0:
            raise ValueError("discount_rate must be in [0, 1)")
        if self.horizon_years <= 0:
            raise ValueError("horizon_years must be >= 1")


@dataclass(frozen=True)
class EconomicsResult:
    estimate: bool
    estimate_label: str
    model_version: str
    currency: str
    capex_bhd: float
    annual_opex_bhd: float
    annual_maintenance_bhd: float
    contribution_margin_bhd_per_l: float
    discount_rate: float
    horizon_years: int
    incremental_weekly_liters: float
    annual_incremental_liters: float
    annual_gross_margin_bhd: float
    annual_net_cash_flow_bhd: float
    npv_bhd: float
    roi_pct: float | None
    payback_years: float | None
    break_even_weekly_liters: float | None
    volume_basis_note: str
    cost_basis_note: str = ""


def compute_break_even_weekly_liters(inputs: EconomicsInputs) -> float | None:
    """Return weekly net-new litres required for NPV = 0 over the evaluation horizon."""
    inputs.validate()
    if inputs.contribution_margin_bhd_per_l <= 0.0:
        return None
    pv_factor = sum(1.0 / ((1.0 + inputs.discount_rate) ** t) for t in range(1, inputs.horizon_years + 1))
    annual_hurdle = inputs.annual_opex_bhd + inputs.annual_maintenance_bhd + (inputs.capex_bhd / pv_factor)
    return round(annual_hurdle / (52.0 * inputs.contribution_margin_bhd_per_l), 1)


def evaluate_investment_economics(
    incremental_weekly_liters: float,
    inputs: EconomicsInputs,
    volume_basis_note: str = "Incremental net-new captured litres only (cannibalized volume excluded).",
    cost_basis_note: str = "Synthetic Bahrain modular leased-land benchmark; margin blends fuel (0.018) + ancillary non-fuel (0.027 BHD/L).",
) -> EconomicsResult:
    """Calculate NPV, ROI %, simple payback, and break-even weekly litres on net-new volume."""
    inputs.validate()
    inc_w = max(0.0, float(incremental_weekly_liters))
    annual_l = inc_w * 52.0
    annual_gross = annual_l * inputs.contribution_margin_bhd_per_l
    annual_ncf = annual_gross - inputs.annual_opex_bhd - inputs.annual_maintenance_bhd

    pv_cashflows = sum(
        annual_ncf / ((1.0 + inputs.discount_rate) ** t)
        for t in range(1, inputs.horizon_years + 1)
    )
    npv = pv_cashflows - inputs.capex_bhd
    payback = (inputs.capex_bhd / annual_ncf) if annual_ncf > 0.0 else None
    roi = ((annual_ncf * inputs.horizon_years - inputs.capex_bhd) / inputs.capex_bhd * 100.0) if inputs.capex_bhd > 0.0 else None
    break_even_w = compute_break_even_weekly_liters(inputs)

    return EconomicsResult(
        estimate=True,
        estimate_label="ESTIMATE — Synthetic Economics",
        model_version=MODEL_VERSION,
        currency="BHD",
        capex_bhd=round(inputs.capex_bhd, 2),
        annual_opex_bhd=round(inputs.annual_opex_bhd, 2),
        annual_maintenance_bhd=round(inputs.annual_maintenance_bhd, 2),
        contribution_margin_bhd_per_l=round(inputs.contribution_margin_bhd_per_l, 5),
        discount_rate=round(inputs.discount_rate, 4),
        horizon_years=inputs.horizon_years,
        incremental_weekly_liters=round(inc_w, 1),
        annual_incremental_liters=round(annual_l, 1),
        annual_gross_margin_bhd=round(annual_gross, 2),
        annual_net_cash_flow_bhd=round(annual_ncf, 2),
        npv_bhd=round(npv, 2),
        roi_pct=round(roi, 2) if roi is not None else None,
        payback_years=round(payback, 2) if payback is not None else None,
        break_even_weekly_liters=break_even_w,
        volume_basis_note=volume_basis_note,
        cost_basis_note=cost_basis_note,
    )
