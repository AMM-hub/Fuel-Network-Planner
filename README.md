# Fuel Network Planner

Brand-neutral, deterministic, synthetic-baseline geospatial decision-support platform for Bahrain fuel networks.

> **Governance notice:** Every station, sales record, tank level, and fleet asset is **100% synthetic** (`ESTIMATE · SYNTHETIC BASELINE`). Bahrain drivable road geometry comes from OpenStreetMap (`© OpenStreetMap contributors`, ODbL 1.0) with **zero real fuel-station POIs imported**.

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
