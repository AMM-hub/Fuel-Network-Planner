# Fuel Network Planner — 3-Minute Stakeholder Demo Script

**Opening disclaimer (always frame upfront):** All stations, sales volumes, tank levels, and fleet assets are **100% synthetic demonstration records** (`ESTIMATE · SYNTHETIC BASELINE`). Bahrain road geometry is real OpenStreetMap data (`© OpenStreetMap contributors`, ODbL 1.0) with **zero real fuel-station POIs imported**.

---

## 0:00 – 0:45 · Network Diagnostics (`/`)
1. Point to the permanent **`ESTIMATE · SYNTHETIC BASELINE`** header pill and open **Model Assumptions** drawer briefly to show traceability (`model_version`, CRS `EPSG:32639`, `Asia/Bahrain`).
2. Drag the **24-hour time scrubber** from `08:00` → `17:00` (weekday) → toggle to **Weekend** to show deterministic hourly queue shifts.
3. Click **`SYN-001`** to highlight shared multi-grade gasoline pool (`91/95`) vs dedicated `DIESEL` pool (`AD-006`) and honest **`UNSTABLE` (`wait_time_minutes: null`)** handling whenever utilization hits ≥ 100%.
4. Click **Coverage Gap Layer** to overlay Bahrain's `637` coastline-clipped hex demand cells, contrasting **High-Demand Underserved** pockets against **Low-Demand** areas.

## 0:45 – 1:25 · Expand vs. Build Advisor (`/expansion`)
1. Review the **Low-Sales Reality Check** table: explain why low sales in a quiet area (`LOW_DEMAND` — 4 stations) differs from low capture in an underserved corridor (`UNDER_CAPTURED`).
2. Click **Compare 3 Options** for `SYN-001` vs the top underserved cell:
   - **Option A (Operational Fix)** reduces utilization to `~98.2%` (`~89 min` wait) — visibly flagged **`FAIL (≤85% · ≤10m)`**, so it is **disqualified** despite low CAPEX.
   - **Option B (Site Expansion)** achieves `~77.0%` (`~2.9 min` wait) — **`PASS`** and therefore **Recommended**.
   - **Option C (New Station)**: show **Huff Volume Reconciliation (`AD-002`)** — `Candidate Total = Cannibalized + Net-New Captured`, calibrated **~45,150 L/wk net-new break-even** (`0.045 BHD/L` blended forecourt margin on modular leased-land capex), and NPV computed strictly on net-new litres (`AD-003`).

## 1:25 – 2:00 · Tanker Replenishment Planner (`/tanker-planner`)
1. Point to the **P90 Safety-Stock KPIs** (`CRITICAL < 12h`, `SCHEDULE_SOON 12–24h`, `HEALTHY > 24h`) and click any tank row to inspect the **36h burn-down forecast**.
2. Click **Sign In** (top bar) using `planner` / `planner123` (or `admin` / `admin123`) to unlock dispatch actions — note guests and `viewer` accounts see a read-only gate.
3. Click **Run Tanker Optimization**: note the asynchronous PostgreSQL `FOR UPDATE SKIP LOCKED` worker executing multi-compartment, multi-trip OR-Tools CVRPTW with 3 coarse AM/PM congestion bands (`AD-004`, `AD-007`).
4. Inspect the resulting route map, compartment loading bars, `FEASIBLE` status (never misrepresented as globally optimal), `Audit: PASS`, and explicit unserved orders if any.

## 2:00 – 2:40 · Hero Interactive What-If Simulator (`/simulator`)
1. Click a Bahrain arterial road (or enter Lon `50.538` / Lat `26.236` → **Run at Coordinates**). Show server-side PostGIS arterial snapping, sub-second latency pill (`p95 ~140 ms` warm), and amber cannibalization flow arrows.
2. Adjust **Shared Gasoline Bays** or **Operating Hours** (`05:00–01:00` = `20 h/day`) to show live Huff capture, queue relief cards, and **`FAST_MARGINAL_ROUTE_ESTIMATE`** tanker impact (`New Gross = Incumbent Saved + Net Depot Δ`).
3. Click **Save Scenario** (immutable snapshot with `input_hash`), compare two saved snapshots side-by-side, trigger **Run Exact OR-Tools Comparison** (scenario-scoped virtual candidate — **`fnp.stations` remains untouched at 24**), and point to the **UPDA Portal** link + append-only **Human Zoning Gate**.

## 2:40 – 3:00 · Land & Growth Watch (`/land-watch`)
1. Click **Ingest Public Feed** (runs `DETERMINISTIC_EXTRACTIVE` offline fallback against the packaged Bahrain synthetic feed; optional OpenAI-compatible LLM supported via `.env`).
2. Highlight **`AD-008` anti-hallucination guards**: exact allowlisted `source_url`, verbatim quoted `evidence_excerpt`, numeric grounding in article text, deterministic PostGIS/SCC `nearest_overloaded_station` (`null` if area unknown), and **human-only append-only zoning review** (sign in as `reviewer` / `reviewer123` — server binds the verified user identity and ignores spoofed names).
