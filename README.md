# Fuel Network Planner

Brand-neutral, deterministic, synthetic-baseline geospatial decision-support platform for Bahrain fuel networks.

> **Governance notice:** Every station, sales record, tank level, and fleet asset is **100% synthetic** (`ESTIMATE · SYNTHETIC BASELINE`). Bahrain land coastlines (`geoBoundaries gbOpen BHR ADM1`) and drivable road geometry come from OpenStreetMap (`© OpenStreetMap contributors`, ODbL 1.0) with **zero real fuel-station POIs imported**. Source code is MIT-licensed; see [`LICENSE`](LICENSE) for code and ODbL 1.0 open-data notices.

---

## The problem this is built around

Fuel retail networks in Bahrain — and across the Gulf — are planned with **three disconnected pictures** of the same territory:

1. **A queue picture** that lives in the head of whoever last visited a station at 17:30 on a Thursday.
2. **A demand picture** that lives in a spreadsheet of governorate growth, new housing phases, and road upgrades.
3. **A logistics picture** that lives in the dispatcher's shift sheet: five tankers, one depot, 24 stations, three grades, and a hard afternoon peak.

Because nobody holds all three at once, the same three errors repeat:

- **Investment is aimed by sales, not by congestion.** A station with low sales in a *quiet* area looks identical to a station with low sales in an *underserved* corridor — so capital goes to the wrong one, or nowhere.
- **New-build cases are argued with gross volume.** A candidate site's projected litres usually ignore the volume it **cannibalizes** from the stations next to it, so the business case is overstated at exactly the moment the decision is made.
- **Refusals are silent.** When utilisation hits or exceeds 100%, a queueing model has no honest answer — and most tools print a number anyway. The same happens when a public announcement does not name a parcel, or when an LLM is asked to summarise a development notice.

The result is a plan that cannot be audited after the fact: no shared assumptions, no provenance, no separation between *what we measured* and *what we assume*.

## The solution this platform provides

One workspace where the same synthetic, deterministic baseline answers the queue, demand, economics, fleet, and early-signal questions — and where **every number carries its assumptions, its model version, and an explicit `ESTIMATE` label**.

| The question a planner actually has | Where it is answered | What the engine computes |
| :--- | :--- | :--- |
| Which stations are overloaded *right now*, at this hour, on this day type? | `/` Network Overview | M/M/c (Erlang-C) queue per station on the 90-day synthetic hourly cohort, with the shared 91/95 gasoline pool (`AD-006`) and a dedicated diesel pool |
| Where is demand growing faster than coverage? | `/` Coverage Gap Layer | Coverage Gap Index over **637** hex demand cells in all four governorates — `HIGH_DEMAND_UNDERSERVED` (63), `INVESTIGATE` (341), `WELL_SERVED` (84), `LOW_DEMAND` (149) |
| Fix the station, expand it, or build a new one? | `/expansion` Advisor | Three-option comparison on one cost basis: operational fix, site expansion, new station — with Huff gravity + outside option (`AD-002`) and NPV on **net-new litres only** (`AD-003`) |
| Can the fleet actually resupply it before the tank runs dry? | `/tanker-planner` | Grade-level P90 safety stock, 36 h burn-down forecast, and OR-Tools multi-compartment multi-trip CVRPTW in a 3 s budget, reporting `FEASIBLE` (never "optimal") and unserved orders explicitly |
| What if we dropped a new station *here*? | `/simulator` | PostGIS arterial road snap, sub-second cached SCC shortest-path matrix, Huff capture with cannibalization flows, queue relief per incumbent, fast marginal tanker impact, immutable scenario snapshots, exact OR-Tools comparison |
| What is about to change around us? | `/land-watch` | Public development announcements validated against an exact ingested-URL allowlist, verbatim evidence excerpts, numeric grounding, deterministic nearest-station lookup, and a **human-only** zoning gate (`AD-008`) |

---

## A guided journey through the system

The screenshots below are the live application against the seeded demo scenario (`seed 42017`, 24 synthetic stations, 90 days of synthetic hourly history). Nothing is mocked up.

### 1. Network Overview — where does the network break today?

![Network Overview: Bahrain map with 24 synthetic stations, KPI strip, and the SYN-001 inspector](docs/assets/01-network-overview.png)

The landing view answers the operational question first. At 08:00 on a weekday the network reads **19 green / 3 amber / 2 red / 1 unstable**, average utilisation **45%**. The inspector on the right is the honest part: **SYN-001** is at **115.5%** utilisation, so the queue state is `UNSTABLE QUEUE (ρ ≥ 100%)` and wait time is `—` rather than a fabricated number. The shared gasoline pool (91/95) and the dedicated diesel pool are reported separately, never added together.

### 2. Coverage Gap Layer — where is demand outrunning coverage?

![Coverage Gap Layer over Bahrain: 637 hex cells classified by Coverage Gap Index](docs/assets/02-coverage-gap.png)

Toggling the layer paints the **637** hex demand cells across all four governorates: **63** `HIGH_DEMAND_UNDERSERVED` (orange), **341** `INVESTIGATE` (blue), **84** `WELL_SERVED` (green), **149** `LOW_DEMAND` (slate). Clicking any cell opens its demand index, coverage index, CGI and nearest-station drive time. This is the layer that separates "low sales because nobody lives here" from "low sales because there is no station near enough".

### 3. Expand vs. Build Advisor — three options on one basis

![Expansion Advisor: SYN-001 compared against operational fix, site expansion, and a new station](docs/assets/03-expansion-advisor.png)

For **SYN-001** the advisor prices all three routes on one basis and enforces a **service-level target**: no option is recommended unless it lands at **≤ 85 % peak utilisation and ≤ 10 minutes' wait**. Operational Fix (18,000 BHD) is disqualified — it leaves the station at **98.21 %** and **88.7 min** — so **Site Expansion** is recommended: **135,000 BHD**, **77.03 %** peak, **2.6 min** wait, plus 67.2 h of tank autonomy (NPV −269,603 BHD). A new station costs **360,000 BHD** (NPV −557,061 BHD) and would need **45,150 net-new L/week** to break even. The Huff reconciliation is printed explicitly — **76,131 = 66,459 cannibalized + 9,672 net new** L/week, `AD-002` conservation **PASS** — so the new-build case cannot quietly count litres that already belong to a neighbour. Economics use a blended **0.045 BHD/L** margin (0.018 fuel + 0.027 ancillary) and the sensitivity band is shown as `LOW` confidence rather than hidden.

### 4. Tanker Replenishment Planner — can the fleet keep up?

![Tanker Planner: dispatch run with route map, per-trip compartment loading, audit status and unserved orders](docs/assets/04-tanker-planner.png)

The despatch run shows what a real plan has to admit: **5 vehicles, 8 trips, 9 stations served, 239.561 km, 132,000 L delivered** in a **3,000 ms** solve, status `FEASIBLE` (never "optimal"), `Audit: PASS`, and **6 unserved orders listed** rather than dropped. Each trip card shows the vehicle, trip number, compartment loading bars and the grade actually delivered.

### 5. What-If Simulator — what happens if we build *here*?

![What-If Simulator: candidate pin snapped to an arterial road with cannibalization flow lines and impact cards](docs/assets/05-whatif-simulator.png)

A candidate pin at `50.556, 26.191` is snapped server-side by PostGIS to **Avenue 23** — a tertiary road, **44.4 m** offset, snap confidence **0.84** — and evaluated in about **0.2 s**. The map shows the snap (dashed) and the **cannibalization flows** (amber) to the incumbents it would pull volume from. The cards underneath quantify it: candidate volume **87,312 L/week**, of which **78,215 L/week is cannibalized** and only **9,096 L/week net-new**; SYN-001's peak utilisation falls from **115.54%** to **108.05%** (still `UNSTABLE`); the depot needs **+9,096 L/week**, i.e. about **one extra weekly trip**; and the NPV is **−566,096 BHD** (break-even 45,150 net-new L/week). That is the answer, stated plainly.

### 6. Land & Growth Watch — what is about to change around us?

![Land Watch: six validated signals with verbatim evidence excerpts and the human zoning gate](docs/assets/06-land-watch.png)

Six public development announcements ingested and validated, each with its **verbatim evidence excerpt**, named area, publication date, source link, and the deterministically computed nearest overloaded station. The banner is not decoration: **every signal remains `UNVERIFIED` until a human reviews it**, and the zoning decision is append-only and attributed. The LLM (optional) can summarise; it cannot invent a source URL, a number, a station fact, or a zoning outcome.

### 7. What the model refuses to pretend

![Model Assumptions drawer: seed, model version, dataset hash and unstable-queue policy](docs/assets/07-model-assumptions.png)

Every screen carries **Model Assumptions**. It exposes the scenario id, seed (`42017`), generator and dataset hashes, CRS (`EPSG:32639`), timezone (`Asia/Bahrain`), the queue model (`M/M/c`), the shared-pool rule, and the unstable-queue policy: *when ρ ≥ 1.0, `queue_state = UNSTABLE` and `wait_time_minutes = null` — no fabricated wait*. If a number cannot be computed honestly, the platform shows the refusal, not an estimate dressed as a measurement.

---

## Architecture Overview

```mermaid
flowchart LR
    U[Planner Browser] --> W["Nuxt 3 Web UI (:3010)<br/>MapLibre GL + ECharts"]
    W --> A["FastAPI (:8010)<br/>M/M/c · CGI · Huff · Economics · What-If"]
    A --> D[("PostgreSQL 16 + PostGIS 3.4<br/>EPSG:32639 · fnp schema + jobs")]
    K["Background Worker<br/>OR-Tools CVRPTW · Land Watch"] --> D
    K -. optional .-> L["OpenAI-compatible LLM<br/>(AD-008 validated / extractive fallback)"]
```

## Five Analytical Views
| Route | Capability |
| :--- | :--- |
| `/` | **Network Diagnostics**: Bahrain 4-governorate map, OSM roads, 24-hour Asia/Bahrain scrubber, shared gasoline (`91/95`) vs dedicated `DIESEL` M/M/c queues (`UNSTABLE` guard), station inspector, and toggleable Coverage Gap hex layer. |
| `/expansion` | **Expand vs. Build Advisor**: Low-Sales Reality Check (`24` stations) + 3-option comparison (Operational Fix, Site Expansion, New Station) with Huff conservation (`AD-002`) and net-new NPV (`AD-003`). |
| `/tanker-planner` | **Tanker Replenishment Planner**: Grade-level P90 safety-stock alerts, 36h burn-down forecasts, and async OR-Tools multi-compartment multi-trip CVRPTW (`AD-004`, `AD-007`) with coarse AM/PM congestion bands. |
| `/simulator` | **What-If New Station Simulator**: Sub-second cached SCC matrix evaluation, PostGIS arterial road snap, active overnight `operating_hours`, demand-shift flow lines, fast marginal tanker estimate, immutable scenario snapshots, side-by-side compare, scenario-scoped exact OR-Tools comparison, and append-only human zoning gate. |
| `/land-watch` | **Land & Growth Watch**: Public announcement ingestion with `AD-008` exact URL allowlist, verbatim excerpt check, numeric grounding, prompt-injection defense, deterministic Bahrain gazetteer nearest-station lookup (`null` if unknown), and UPDA portal human zoning handoff. |

## Quick Start (Docker Compose)
```bash
cp .env.example .env
# Adjust POSTGRES_HOST_PORT / API_HOST_PORT / WEB_HOST_PORT / NUXT_PUBLIC_API_BASE if local ports are occupied.
docker compose --env-file .env -f infra/compose/docker-compose.yml up -d --build
docker compose --env-file .env -f infra/compose/docker-compose.yml exec api \
  python -m fuelnet.cli seed-demo --seed 42017 --start 2026-01-05 --days 90 --stations 24 --scenario all --reset
```
- **Web UI**: `http://localhost:${WEB_HOST_PORT}`
- **API Docs / Health**: `http://localhost:${API_HOST_PORT}/docs` · `http://localhost:${API_HOST_PORT}/health`
- **Stakeholder Walkthrough**: [`docs/demo-script.md`](docs/demo-script.md)

## Key Environment Variables (`.env.example`)
| Variable | Purpose |
| :--- | :--- |
| `POSTGRES_HOST_PORT`, `API_HOST_PORT`, `WEB_HOST_PORT` | Host port bindings (`5433`, `8000`, `3000` defaults) |
| `NUXT_PUBLIC_API_BASE` | Browser-reachable FastAPI base URL |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | Optional OpenAI-compatible summarizer for Land Watch (falls back cleanly to `DETERMINISTIC_EXTRACTIVE` when unset) |
| `WORKER_MAX_ATTEMPTS`, `WORKER_LOCK_TIMEOUT_SECONDS`, `WORKER_BACKOFF_BASE_SECONDS` | PostgreSQL job queue retries, stale-lock dead-letter timeout, and exponential backoff |
| `LOG_JSON` | Emit structured JSON logs with `request_id`, `duration_ms`, and `solver_status` (`true` default) |
| `AUTH_SECRET_KEY`, `AUTH_TOKEN_TTL_MINUTES` | HMAC-SHA256 signing key and Bearer token TTL for RBAC login (`480` min default; **change secret in production**) |

## Demo Accounts & RBAC Roles
Read-only analytics and What-If previews work without logging in. Protected mutations enforce Bearer tokens + roles (`401`/`403`), and zoning decisions derive reviewer identity strictly from the verified token (client-supplied names are ignored):

| Username | Password | Role | Permitted Actions |
| :--- | :--- | :--- | :--- |
| `viewer` | `viewer123` | `viewer` | Read-only dashboards, advisor compare, What-If preview |
| `planner` | `planner123` | `planner` | + Dispatch runs, saved scenarios, exact VRP, feed ingestion |
| `reviewer` | `reviewer123` | `zoning_reviewer` | + Append-only human zoning review decisions |
| `admin` | `admin123` | `admin` | Full access |

## Backup & Restore Verification
```powershell
# PowerShell (Windows) — saves dump under infra/backups/ and verifies restore into temporary fuelnet_restore_check DB
.\infra\scripts\backup_restore.ps1 -VerifyRestore
```
```bash
# Bash (Linux/macOS)
./infra/scripts/backup_restore.sh --verify-restore
```

## Verification Commands
```bash
# 1. Combined backend mathematical, unit, audit, integration, and latency tests (Phases 1–4)
cd apps/api
pytest -v -s -W ignore::DeprecationWarning

# 2. Frontend typecheck & production build
cd ../web
npx nuxi prepare
npm run typecheck
npm run build

# 3. Headless Playwright E2E across all 5 routes (against running Docker Compose stack)
npm run test:e2e
```

## Documentation
- Architecture Decisions (`AD-001`–`AD-010`): [`docs/architecture/decisions.md`](docs/architecture/decisions.md)
- Phase 2 Mathematical Spec: [`docs/mathematical-models/phase2-models.md`](docs/mathematical-models/phase2-models.md)
- Phase 3 Simulator & Land Watch Spec: [`docs/mathematical-models/phase3-simulator-and-land-watch.md`](docs/mathematical-models/phase3-simulator-and-land-watch.md)
- 3-Minute Demo Walkthrough: [`docs/demo-script.md`](docs/demo-script.md)

## Status
**Phases 1, 2, 3, and 4 complete** (Foundation, Decision Engine & Tanker Optimization, Interactive What-If & Land Watch, and Hardening / Audit / Portfolio Readiness).

## What this is, and what it is not
- It **is** a decision-support prototype on a deterministic synthetic baseline, with auditable assumptions and explicit refusal states.
- It **is not** a live feed of any operator's data, a commercial product, or a legal/compliance certification.
- No real fuel-station location, brand, volume, or price is imported, mirrored, or displayed anywhere in this repository.
