# Architecture Decisions — Fuel Network Planner

**Status:** Approved for Phase 1  
**Date:** 2026-12-25  
**Scope:** Decisions locked before Phase 1; changes require an explicit architecture decision record.

## AD-001 — Geographic coverage and station identity
- Map coverage includes all four Bahrain governorates.
- The 24 demonstration stations are 100% fictional and concentrated into three distinct showcase clusters: Overloaded Highway Hub, Underserved New Growth Zone, and Low-Demand Quiet Area.
- Fictional station points are snapped to real OpenStreetMap public road geometry.
- Do not import, mirror, geocode, or display real fuel-station locations. Station codes, names, sales, stock, fleet and operating records remain synthetic.
- OSM road data requires attribution and applicable ODbL compliance; road data is not a public tile-server entitlement.

## AD-002 — Huff outside option
- Use a configurable synthetic outside-option attractiveness parameter.
- Do not import competitor or external fuel-station locations.
- Expose the parameter and sensitivity range in model assumptions and sensitivity views.
- Enforce candidate volume = incumbent cannibalized volume + net-new captured volume within numerical tolerance.

## AD-003 — Investment economics
- Include a lightweight economics module in the Advisor: configurable synthetic CAPEX, OPEX, contribution margin per litre, payback and NPV.
- All economic outputs are explicitly labelled `ESTIMATE` and expose inputs, horizon, discount rate and model version.
- Economics is not a dependency of Phase 2 core mathematical calculations; it must not delay queue, coverage, Huff or tanker work.

## AD-004 — Fictional tanker fleet
- Model one fictional central depot and 4–5 fictional tankers.
- Vehicle capacities range from 20,000 L to 36,000 L, with 3–4 compartments per tanker.
- Supported grades: 91, 95 and Diesel, subject to explicit compartment-grade compatibility.
- A tanker may perform up to 2–3 depot reload trips per shift, subject to shift, loading, travel and delivery time constraints.
- `fleet_vehicles.shift_start` and `shift_end` represent recurring daily local times (`TIME`), not fixed dates (`TIMESTAMPTZ`). A dispatch run combines these with `plan_date` and the `Asia/Bahrain` timezone.
- Multiple trips per tanker per dispatch run are first-class records. Route uniqueness is `(dispatch_run_id, vehicle_id, trip_number)`.
- Central depot metadata lives in `fnp.depots` (EPSG:32639 geometry, GiST-indexed) and per-vehicle reload limits live in `fnp.fleet_vehicles.max_trips_per_shift`.

## AD-005 — In-memory directed road graph
- Load the OSM directed road graph into API process memory at startup.
- Use a sparse shortest-path implementation (SciPy sparse graph algorithms initially; rustworkx remains an interchangeable option).
- Road graph is directed and preserves one-way/access restrictions and edge travel-time weights.
- Target sub-20 ms shortest-path lookup is a benchmark objective, not a guaranteed SLA until measured on the packaged Bahrain graph and target hardware.
- PostGIS remains authoritative for spatial storage, filtering, indexing and candidate snapping; it is not used for expensive per-request route solving.
- Graph build/version metadata and source attribution are retained. Startup fails clearly if a required graph artifact is absent or invalid; offline demo mode may use a packaged synthetic graph fixture.

## AD-006 — Shared gasoline pump bays
- 91 and 95 gasoline can share one M/M/c server pool when the same bays physically serve both grades.
- Model gasoline demand as a shared arrival stream and service pool; grade-level litres remain separately accounted for.
- Optional Diesel bays are modelled as a dedicated server pool.
- Do not add 91 and 95 pump counts as if they were independent capacity when they share bays.
- Queue outputs must identify the pool and allocation assumptions. Grade-specific waiting estimates require a documented class-allocation/service discipline; otherwise report the shared gasoline-pool wait for both grades.
- Structurally enforced in PostGIS via `fnp.station_service_pools` (`SHARED_MULTI_GRADE` / `DEDICATED_GRADE`) linked from `fnp.station_grade_assets.service_pool_id`.

## AD-007 — Dispatch congestion modelling
- Do not duplicate every delivery node for 30-minute time slots in the initial VRP.
- Use 3–4 coarse time-of-day congestion bands or time-dimension cost penalties.
- Preserve hard station delivery windows and shift constraints independently of soft congestion penalties.
- Keep a strict 3-second solver budget for the demonstration workload; report FEASIBLE vs OPTIMAL accurately and return unserved demand explicitly.

## AD-008 — Land Watch citation integrity
- LLM-generated summaries are untrusted structured content.
- Every returned `source_url` must exactly match a canonical URL of an article already ingested by the worker (after deterministic URL canonicalization at ingestion).
- URL regex validation alone is insufficient.
- Reject any summary whose source URL is not in the ingested-article allowlist, or whose source evidence is missing.
- LLMs cannot create operational metrics, station facts, zoning decisions or unsupported numeric claims.

## AD-009 — Deterministic baseline and estimate transparency
- All station, sales, stock and tanker operational records are synthetic.
- Seed, generator version and configuration hash are persisted.
- All simulated and model-derived outputs are marked `ESTIMATE`, identify their model version and expose assumptions/provenance.
- No proprietary operational datasets or real fuel-company identities are permitted.

## AD-010 — Phase control
- Phase 1 scope: foundation, synthetic baseline, queue model, station load API and network diagnostics UI foundation.
- Phase 1 verification gates must pass before Phase 2 begins.
- No Phase 2 expansion/dispatch implementation is included in the Phase 1 deliverable.
