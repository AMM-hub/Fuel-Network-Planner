"""Lightweight synthetic investment economics module (AD-003).

All outputs are explicitly labeled ESTIMATE and decoupled from core mathematical models.
"""
from __future__ import annotations

from dataclasses import dataclass

MODEL_VERSION = "economics-1.0.0"

DEFAULT_OPTION_COSTS: dict[str, tuple[float, float, float]] = {
    # (capex_bhd, annual_opex_bhd, annual_maintenance_bhd)
    "OPERATIONAL_FIX": (18_000.0, 24_000.0, 3_000.0),
    "SITE_EXPANSION": (145_000.0, 36_000.0, 9_000.0),
    "NEW_STATION": (680_000.0, 95_000.0, 24_000.0),
}


@dataclass(frozen=True)
class EconomicsInputs:
    capex_bhd: float
    annual_opex_bhd: float
    annual_maintenance_bhd: float
    contribution_margin_bhd_per_l: float = 0.022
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
    volume_basis_note: str


def evaluate_investment_economics(
    incremental_weekly_liters: float,
    inputs: EconomicsInputs,
    volume_basis_note: str = "Incremental net-new captured litres only (cannibalized volume excluded).",
) -> EconomicsResult:
    """Calculate NPV, ROI %, and simple payback on incremental net-new fuel volume."""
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
        volume_basis_note=volume_basis_note,
    )
