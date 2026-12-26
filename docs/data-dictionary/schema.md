# Database Schema Data Dictionary (`fnp`)

All metric geometries use **EPSG:32639** (WGS 84 / UTM zone 39N) with GiST spatial indexes. GeoJSON API responses transform to **EPSG:4326** at the boundary.

| Group | Tables | Notes |
| --- | --- | --- |
| Reference & Provenance | `fuel_grades`, `data_sources`, `model_runs`, `scenario_definitions` | Stores generator seed, version, `config_hash`, `dataset_hash`, OSM ODbL attribution. `model_runs.is_estimate` is CHECK-constrained `TRUE`. |
| Geography & Roads | `governorates`, `road_nodes`, `road_segments`, `demand_cells` | GiST indexes on all `geom` columns; B-tree on `road_segments.road_class`. Road data comes from real Bahrain OSM ways (no fuel-station POIs). |
| Stations & Pools (AD-006) | `stations`, `station_service_pools`, `station_grade_assets` | Every station enforces `is_synthetic = TRUE` and snaps to an accessible OSM segment. `station_service_pools` separates `SHARED_MULTI_GRADE` (91/95) from `DEDICATED_GRADE` (Diesel). |
| Synthetic Time Series | `station_hourly_grade` | 24 stations × 90 days × 24 hours × 3 grades = 155,520 rows. Enforces `synthetic = TRUE` and non-negative mass-balanced stock/deliveries. |
| Tanker Fleet (AD-004) | `depots`, `fleet_vehicles`, `fleet_compartments`, `compartment_grade_compatibility` | `fleet_vehicles.shift_start` / `shift_end` are recurring daily `TIME` values (`Asia/Bahrain`); supports 2–3 reload trips per shift via `max_trips_per_shift`. |
| Dispatch (Phase 2 schema) | `dispatch_runs`, `dispatch_routes`, `dispatch_stops`, `dispatch_deliveries`, `dispatch_compartment_loads` | `dispatch_routes` enforces `UNIQUE (dispatch_run_id, vehicle_id, trip_number)` for multi-trip shifts. |
| Simulation & Land Watch | `simulation_scenarios`, `news_sources`, `ingested_articles`, `land_signals`, `zoning_reviews` | `ingested_articles.canonical_url` enforces AD-008 URL allowlist backing `land_signals.ingested_article_id`. |
| Worker Queue | `jobs` | PostgreSQL job queue claimed with `SELECT ... FOR UPDATE SKIP LOCKED`. |
