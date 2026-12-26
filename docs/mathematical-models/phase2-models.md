# Phase 2 Mathematical & Optimization Models

## 1. Coverage Gap Index (`coverage-1.0.0`)
- Travel times come from the largest **Strongly Connected Component (SCC)** of the directed Bahrain OSM graph (`8,225 / 8,976` nodes, `91.6%`), multiplied by `urban_congestion_multiplier` (default `1.6`) plus local-access offset time (`25 kph`).
- `D_g = 0.65 · PercentileRank(PopDensity_g) + 0.35 · PercentileRank(RoadExposure_g) ∈ [0, 1]`
- `a_jg = min(0.75, min(1, K_j / 10) · exp(-β · t_gj) · G_jg)` for `t_gj ≤ 10 min`, else `0`, with `β = ln(2) / 5.0` (urban Bahrain default, configurable).
- `C_g = 1 - ∏_j (1 - a_jg) ∈ [0, 1]`
- `CGI_g = 100 · D_g · (1 - C_g) ∈ [0, 100]`
- Classifications: `LOW_DEMAND` (`D < 0.30`), `HIGH_DEMAND_UNDERSERVED` (`D ≥ 0.70, C ≤ 0.40`), `WELL_SERVED` (`D ≥ 0.70, C > 0.40`), `INVESTIGATE` (remainder).

## 2. Huff Gravity with Outside Option (`huff-1.0.0`, `AD-002`)
- Uses the exact same SCC road matrix, `urban_congestion_multiplier`, and local-access offset penalty as Coverage Gap.
- Utility: `w_ij = A_j^α · exp(-β · t_ij)`, with configurable synthetic outside option `w_i0 ≥ 0` (no competitor station locations imported).
- Enforces conservation `V_new = V_cannibalized + V_net_new` within `1e-6` relative error. Setting `w_i0 = 0` yields `V_net_new = 0`.

## 3. Calibrated Synthetic Economics (`economics-1.1.0`, `AD-003`) & SLA-Gated Advisor (`advisor-1.0.0`)
- `NPV = Σ_{t=1..T} NetCashFlow_t / (1 + r)^t - CAPEX` (`ESTIMATE`, BHD, `r = 8%`, `T = 10 yrs`).
- Option C NPV uses **strictly** net-new captured litres (`V_net_new`), excluding cannibalized volume.
- **Calibrated GCC/Bahrain Forecourt Cost & Margin Benchmarks (modular leased-land basis, excluding freehold land speculation):**
  - `OPERATIONAL_FIX`: `18,000` BHD CAPEX · `12,000` opex · `2,500` maint/yr
  - `SITE_EXPANSION`: `135,000` BHD CAPEX · `18,000` opex · `6,000` maint/yr
  - `NEW_STATION`: `360,000` BHD CAPEX · `42,000` opex · `10,000` maint/yr
  - **Blended Contribution Margin (`0.045 BHD/L`):** `0.018 BHD/L` retail fuel margin + `0.027 BHD/L` ancillary non-fuel contribution (C-store, coffee, car-wash, ATM lease ≈ `1.08 BHD` per `40 L` fill-up).
  - **Break-Even Net-New Volume:** `annual_hurdle / (52 · margin)` where `annual_hurdle = opex + maint + CAPEX / PV_factor` → **`~45,150 L/wk`** for a new modular station (~`67%` of network average station volume, vs `192,605 L/wk` under the uncalibrated `0.022 BHD/L` fuel-only / `680k` CAPEX placeholder).
- **Service-Level Target Gate:** An intervention is only recommended for an overloaded station if post-intervention peak `ρ ≤ 85%`, `unstable_hours == 0`, and `peak_wait_min ≤ 10.0 min` (configurable via `target_max_utilization` and `target_max_wait_minutes`). For `SYN-001`, `OPERATIONAL_FIX` leaves `98.2%` / `~89 min` (`FAIL`) so the advisor recommends **`SITE_EXPANSION`** (`77.0%` / `~2.9 min`, `PASS`).
- Options A and B also expose queue-relief efficiency (`peak_util_drop_pct / 100k BHD`, `wait_min_reduced / 100k BHD`, `unstable_hours_eliminated`).

## 4. Inventory Forecasting (`forecast-1.0.0`) & Multi-Trip Multi-Compartment CVRPTW (`cvrptw-1.0.0`, `AD-004`, `AD-007`)
- Hourly burn-down: `I_{t+1} = clamp(I_t - B_t + D_t, 0, SafeFillCapacity)`.
- Effective safety stock: `min(0.75 · SafeFill, max(TankCap · SafetyRatio, P90_24h_burn))`.
- `TTS` alerts: `< 12h CRITICAL`, `12–24h SCHEDULE_SOON`, `> 24h HEALTHY`, zero burn `NOT_APPLICABLE`.
- OR-Tools RoutingModel enforces:
  1. Consecutive trip non-overlap per physical tanker: `Start(trip_next) ≥ End(trip_prev) + reload_duration_minutes`.
  2. Exact discrete compartment-to-grade binding per trip-leg matching 3 independent capacity dimensions (`91`, `95`, `DIESEL`).
  3. Two-peak congestion avoidance via 3 coarse time-band alternatives per order (`EARLY_OFF_PEAK 05:00–07:00`, `MIDDAY_OFF_PEAK 09:30–15:30`, `PEAK_OR_ANYTIME` with explicit peak penalty).
  4. Honest `FEASIBLE` status reporting under GLS time limit (`3 s` default) and explicit unserved-order reporting.
