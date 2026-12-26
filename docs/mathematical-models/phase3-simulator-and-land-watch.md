# Phase 3 Mathematical & Guardrail Specification — What-If Simulator & Land Watch

**Model versions**: `simulator-1.0.0`, `land-watch-1.0.0`
**Baseline**: 100% synthetic demonstration network (`SYNTHETIC`), EPSG:32639 internal CRS, `Asia/Bahrain` timezone.
**Permanent label**: `ESTIMATE — Synthetic Baseline` (never observed sales, permits, or zoning approvals).

---

## 1. Interactive What-If Station Simulator (`POST /api/v1/simulations/what-if`)

### 1.1 Single Source of Truth
`apps/api/src/fuelnet/services/simulation/what_if.py` orchestrates existing Phase 1 and Phase 2 domain services with **zero duplicate formulas**:
- Road snapping: `fuelnet.domain.geography.snapping.snap_point_to_road` (PostGIS EPSG:32639, truck-accessible arterial filter, `snap_max_distance_m = 150 m` default; offshore/inaccessible clicks return `status = "REJECTED"`, `snapped = false`).
- Travel times: `fuelnet.domain.geography.road_graph.DirectedRoadGraph` (largest SCC: `8,225 / 8,976` nodes, `urban_congestion_multiplier = 1.6`, `local_access_speed_kph = 25.0`).
- Customer choice & demand shift: `fuelnet.services.gravity.evaluate_huff_intervention` (`AD-002` Huff Gravity with configurable outside option).
- Queues: `fuelnet.services.queueing.evaluate_station_pools` (`queue-1.0.0`, `AD-006` shared multi-grade gasoline pool `91/95` + optional dedicated `DIESEL` pool, exact `UNSTABLE` handling for `ρ >= 1.0`).
- Economics: `fuelnet.services.economics.evaluate_investment_economics` (`AD-003`), with Option C NPV computed **strictly on net-new captured litres** (cannibalized incumbent volume excluded).

### 1.2 Cached Baseline Architecture (`SimulationBaselineCache`)
At API lifespan startup, `build_simulation_baseline_cache` precomputes and caches:
- `baseline_t_mat`: `24 × 539` reverse-Dijkstra travel-time matrix (computed at `DEFAULT_URBAN_CONGESTION_MULTIPLIER = 1.6` + local-access offset penalty).
- `baseline_attractiveness`: vector of incumbent attractiveness scores.
- `demand_indices`, `total_network_weekly_l`, `depot_xy`, `fleet_mean_effective_payload_l` (`avg_total_capacity × 0.85`), `weekly_fleet_trip_capacity`, and network `grade_shares`.

For each interactive request:
1. PostGIS arterial road snap (~2–4 ms).
2. One reverse Dijkstra on `adjacency.T` from the snapped candidate coordinate to all `539` hex cells (~3 ms).
3. Vectorized NumPy Huff gravity redistribution & exact conservation check (~1 ms).
4. Exact Phase 1 M/M/c queue recalculation across affected incumbents (those with ≥ 0.5% volume shift) + new station (~2 ms).
5. Depot-to-candidate SCC travel time + fast deterministic marginal tanker estimator.

Target latency budget: **warm `p95 ≤ 1,000 ms`** (observed ~10 ms on local synthetic dataset). If the user changes `urban_congestion_multiplier` away from `1.6`, the baseline matrix is recomputed on demand for consistency.

### 1.3 Cross-Field Bay/Grade Validation & Active `operating_hours`
`WhatIfDesign` (`apps/api/src/fuelnet/schemas/phase3.py`) enforces:
- `gasoline_servers ∈ [0, 12]` and `diesel_servers ∈ [0, 6]`.
- `fuel_grades` subset of `{"91", "95", "DIESEL"}` (normalized uppercase, deduplicated).
- `gasoline_servers >= 1` iff `"91"` or `"95"` is selected; otherwise strictly `0`.
- `diesel_servers >= 1` iff `"DIESEL"` is selected; otherwise strictly `0`.
- Every selected grade must have `tank_capacity_l_by_grade[g] > 0`.

`compute_open_hours_per_day(days, open, close)` supports same-day, 24-hour (`open == close`), and overnight windows (e.g., `05:00 → 01:00` = `20.0 h/day`). The resulting average `open_hours_per_day` directly feeds:
1. `station_attractiveness(effective_servers, grade_count, open_hours_per_day)` inside Huff Gravity — changing operating hours genuinely alters simulated capture, cannibalization, and net-new volume.
2. Hourly arrival concentration (`hours_active_ratio = max(0.25, open_hours_per_day / 20.0)`) on the new station's M/M/c queue evaluation.

### 1.4 Demand-Shift Conservation (`AD-002`)
\[
V_{\text{new}} = V_{\text{cannibalized}} + V_{\text{net\_new}}
\]
Reported alongside `conservation_error_rel` and `conservation_check` (`PASS` / `FAIL`).

### 1.5 Fast Deterministic Marginal Tanker Estimator
Tag: `FAST_MARGINAL_ROUTE_ESTIMATE` (`exact_vrp_reoptimization: "NOT_RUN"` — never misrepresented as an exact OR-Tools route solve).

Let:
- `gross = max(0, V_new)` (new station weekly replenishment requirement)
- `inc_reduction = max(0, V_cannibalized)` (incumbent weekly delivery reduction)
- `net_delta = V_net_new` (net depot throughput change; reconciliation requires `|gross - (inc_reduction + net_delta)| <= 1e-6 * max(1, gross)`)
- `payload = max(1000, mean_effective_payload_l)` where `mean_effective_payload_l = avg_fleet_capacity_l * 0.85`
- `d_factor = 1.0 + 0.15 * (max(0, depot_to_candidate_min) / 20.0)`
- `extra_weekly_trips_estimate = round((max(0, net_delta) / payload) * d_factor + 0.15 * (gross / payload), 2)`
- `fleet_utilization_delta_pct = round((extra_weekly_trips_estimate / max(1, weekly_fleet_trip_capacity)) * 100, 2)`

### 1.6 Scenario-Scoped Exact OR-Tools Dispatch (`SCENARIO_EXACT_DISPATCH`)
`POST /api/v1/simulations/scenarios/{id}/exact-dispatch` queues a PostgreSQL background job (`fnp.jobs`) executed by the worker:
- Runs OR-Tools multi-compartment multi-trip CVRPTW on:
  1. Baseline `24` stations (`base_res`).
  2. Post-intervention order set (`post_res`): incumbent order volumes scaled by each station's Huff `post_volume_ratio`, plus a **virtual in-memory candidate order** (`SIM-CANDIDATE`, placed at the snapped candidate coordinates).
- **Never inserts the proposed candidate into `fnp.stations`** (`fnp.stations` remains strictly `24` rows).
- Persists baseline summary, post-intervention summary, delta summary (`trips_delta`, `distance_km_delta`, `fuel_delivered_l_delta`), routes, and unserved orders in `fnp.simulation_dispatch_comparisons` linked to `scenario_id`.

### 1.7 Immutable Scenario Snapshots & Append-Only Zoning Audit
- `fnp.simulation_scenarios` persists `model_run_id`, `model_version`, `input_hash`, `assumptions`, `request_payload`, and `result_payload` as immutable snapshots.
- `fnp.zoning_reviews` is strictly **append-only**: every `PATCH /api/v1/simulations/scenarios/{id}/zoning` (and `PATCH /api/v1/land-signals/{id}/zoning`) inserts a new row; current status is always queried via `ORDER BY created_at DESC, id DESC LIMIT 1`.
- Allowed statuses: `Unverified`, `Zoning Compatible`, `Restricted`, `Shortlisted` (human-only transitions after UPDA Planning Portal verification handoff).

---

## 2. Land & Growth Watch (`AD-008`)

### 2.1 Provider-Agnostic Summarizer + Deterministic Offline Fallback
`apps/api/src/fuelnet/adapters/llm/summarizer.py`:
- When `LLM_BASE_URL` and `LLM_API_KEY` are configured, calls `{LLM_BASE_URL}/chat/completions` (`temperature=0`, JSON object output) with `<UNTRUSTED_ARTICLE>` framing and system rules forbidding fabricated numbers, URLs, sales figures, or zoning claims.
- When unset (offline demos / tests) or on remote error/timeout, falls back to `deterministic_extractive_summarize` (`summarizer_mode = "DETERMINISTIC_EXTRACTIVE"`), which skips sentences matching prompt-injection patterns and extracts clean verbatim sentences.

### 2.2 Six-Check Anti-Hallucination & Prompt-Injection Validator
Every candidate payload (whether from an LLM or fallback) passes `validate_candidate_signal` (`apps/api/src/fuelnet/services/land_watch/validator.py`):
1. **Forbidden injected keys**: rejects payloads containing `zoning_status`, `nearest_overloaded_station_id`, `nearest_station_id`, or `fuel_demand_liters`.
2. **Strict schema & enums**: `signal_type` ∈ `{NEW_HOUSING, ROAD_CORRIDOR, COMMERCIAL_HUB, INDUSTRIAL_LOGISTICS, MIXED_USE_DEVELOPMENT}`; `impact_horizon` ∈ `{SHORT_TERM, MEDIUM_TERM, LONG_TERM, UNKNOWN}`.
3. **Exact canonical URL allowlist**: `source_url == ingested_articles.canonical_url` (never regex-only HTTPS checks).
4. **Verbatim evidence excerpt**: whitespace-normalized `evidence_excerpt` must appear as a substring inside `ingested_article.raw_text`.
5. **Forbidden legal/operational phrases**: blocks phrases declaring zoning approval/compatibility or claiming station sales/arrivals/litres metrics in `summary`.
6. **Numeric grounding**: every numeric/percentage token (`\b\d[\d,]*(?:\.\d+)?%?`, commas stripped) appearing in `summary` must exist in `ingested_article.raw_text`.

### 2.3 Deterministic Bahrain Area Gazetteer
`apps/api/src/fuelnet/services/land_watch/gazetteer.py` maps 24 Bahrain area names (longest-match first, e.g. `East Riffa` before `Riffa`) to reference coordinates and computes:
- `nearest_station_id`
- `nearest_overloaded_station_id` (weekday peak `ρ > 0.85` or `UNSTABLE`)
- `distance_to_station_km` via the SCC directed road graph (PostGIS straight-line fallback only if graph unavailable)

If an article's `area` is `None` or absent from the gazetteer, lookup returns `None` cleanly for coordinates and station IDs — **never guessing or defaulting to an arbitrary station**.
