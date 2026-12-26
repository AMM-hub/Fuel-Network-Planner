export interface ResponseMeta {
  estimate: boolean
  estimate_label: string
  baseline: string
  timezone: string
  model_version: string
  scenario_id: string | null
  data_generated_at: string | null
  assumptions_available: boolean
  assumptions: Record<string, unknown>
  provenance: {
    sources?: Array<{
      source_key: string
      source_type: string
      license_label: string | null
      attribution_text: string | null
      spatial_resolution: string | null
      fetched_at: string | null
      content_hash: string | null
    }>
    scenario?: {
      id: string
      seed: number
      generator_version: string
      config_hash: string
      dataset_hash: string
      start_date: string
      days: number
      station_count: number
      hourly_grade_rows: number
    }
    fuel_station_pois_imported?: boolean
  }
}

export interface PoolLoadMetric {
  pool_code: string
  pool_type: 'SHARED_MULTI_GRADE' | 'DEDICATED_GRADE' | string
  fuel_grades: string[]
  service_discipline: string
  allocation_assumption: string
  effective_servers: number
  mean_service_minutes: number
  service_rate_per_server_per_hour: number
  service_capacity_vehicles_per_hour: number
  arrival_rate_vehicles_per_hour: number
  utilization: number | null
  utilization_pct: number | null
  status: 'GREEN' | 'AMBER' | 'RED' | 'UNAVAILABLE' | string
  queue_state: 'IDLE' | 'FINITE' | 'UNSTABLE' | 'UNAVAILABLE' | string
  wait_time_minutes: number | null
  system_time_minutes: number | null
  queue_length_vehicles: number | null
  probability_wait: number | null
  reason: string | null
}

export interface GradeLoadMetric {
  grade: string
  pool_code: string
  pool_type: string
  arrival_rate_vehicles_per_hour: number
  pool_arrival_rate_vehicles_per_hour: number
  pool_capacity_vehicles_per_hour: number
  effective_servers: number
  utilization: number | null
  utilization_pct: number | null
  status: string
  queue_state: string
  wait_time_minutes: number | null
  allocation_assumption: string
}

export interface StationLoadProperties {
  station_id: string
  station_code: string
  name: string
  cluster: string
  governorate_code: string | null
  snapped_road_class: string | null
  snapped_road_name: string | null
  snap_offset_m: number | null
  snap_confidence: number | null
  limiting_pool_code: string
  utilization: number | null
  utilization_pct: number | null
  status: string
  arrival_rate_vehicles_per_hour: number
  service_capacity_vehicles_per_hour: number
  queue_state: string
  wait_time_minutes: number | null
  pool_metrics: PoolLoadMetric[]
  fuel_grade_metrics: GradeLoadMetric[]
  estimate: boolean
  baseline: string
}

export interface StationLoadFeature {
  type: 'Feature'
  geometry: { type: 'Point'; coordinates: [number, number] }
  properties: StationLoadProperties
}

export interface NetworkLoadSummary {
  station_count: number
  green_count: number
  amber_count: number
  red_count: number
  unstable_count: number
  unavailable_count: number
  hour_local: number
  day_type: 'weekday' | 'weekend'
  fuel_grade_filter: string
}

export interface NetworkLoadResponse {
  meta: ResponseMeta
  summary: NetworkLoadSummary
  type: 'FeatureCollection'
  features: StationLoadFeature[]
}

export interface GeoJSONFeatureCollection {
  meta: ResponseMeta
  type: 'FeatureCollection'
  features: Array<{
    type: 'Feature'
    geometry: Record<string, unknown>
    properties: Record<string, unknown>
  }>
}

export interface StationDetailResponse {
  meta: ResponseMeta
  data: {
    station_id: string
    station_code: string
    name: string
    cluster: string
    governorate_code: string | null
    longitude: number
    latitude: number
    snapped_road_segment_id: number | null
    snapped_road_class: string | null
    snapped_road_name: string | null
    snap_offset_m: number | null
    snap_confidence: number | null
    opening_hours: Record<string, unknown>
    is_synthetic: boolean
    service_pools: Array<{
      pool_code: string
      pool_type: string
      fuel_grades: string[]
      effective_servers: number
      mean_service_minutes: number
      service_discipline: string
      allocation_assumption: string
    }>
    grade_assets: Array<{
      grade: string
      display_name: string
      pool_code: string
      pool_type: string
      pump_positions: number
      tank_capacity_l: number
      safe_fill_ratio: number
      safe_fill_capacity_l: number
      safety_stock_ratio: number
      safety_stock_l: number
    }>
  }
}

export interface HourlyProfilePoint {
  hour_local: number
  label: string
  arrivals_by_grade: Record<string, number>
  liters_by_grade: Record<string, number>
  total_arrivals_vehicles_per_hour: number
  limiting_pool_code: string
  utilization: number | null
  utilization_pct: number | null
  status: string
  queue_state: string
  wait_time_minutes: number | null
  pools: PoolLoadMetric[]
}

export interface StationProfileResponse {
  meta: ResponseMeta
  data: {
    station_id: string
    station_code: string
    name: string
    cluster: string
    weekday: HourlyProfilePoint[]
    weekend: HourlyProfilePoint[]
  }
}

export interface StationInventoryResponse {
  meta: ResponseMeta
  data: {
    station_id: string
    station_code: string
    name: string
    as_of: string | null
    grades: Array<{
      grade: string
      hour_start: string
      stock_open_l: number
      delivery_liters: number
      liters_sold: number
      stock_close_l: number
      tank_capacity_l: number
      safe_fill_capacity_l: number
      safety_stock_l: number
      fill_pct: number
      recent_series: Array<{
        hour_start: string
        stock_close_l: number
        delivery_liters: number
        liters_sold: number
      }>
    }>
  }
}

export interface NetworkMetadataResponse {
  meta: ResponseMeta
  data: {
    road_graph: {
      loaded: boolean
      node_count?: number
      directed_edge_count?: number
      segment_count?: number
      load_time_ms?: number
      crs?: string
      engine?: string
    }
    governorate_count: number
    demand_cell_count: number
    depot_count: number
    fleet_vehicle_count: number
    clusters: Array<{ cluster_code: string; station_count: number }>
    osm_attribution: string
  }
}

export interface CoverageResponse {
  meta: ResponseMeta
  summary: {
    cell_count: number
    counts: Record<string, number>
    max_cgi: number
    mean_cgi: number
  }
  type: 'FeatureCollection'
  features: Array<{
    type: 'Feature'
    geometry: Record<string, unknown>
    properties: {
      cell_id: string
      governorate_code: string | null
      area_km2: number
      population_estimate: number
      population_rank: number
      road_rank: number
      demand_index: number
      coverage_index: number
      coverage_gap_index: number
      nearest_station_minutes: number
      classification: 'HIGH_DEMAND_UNDERSERVED' | 'WELL_SERVED' | 'INVESTIGATE' | 'LOW_DEMAND' | string
      confidence: number
    }
  }>
}

export interface RealityCheckItem {
  station_code: string
  name: string
  cluster: string
  governorate_code: string | null
  weekly_liters_sold: number
  demand_index: number
  coverage_index: number
  nearest_cell_code: string
  peak_utilization: number
  peak_utilization_pct: number
  peak_queue_state: string
  peak_wait_min: number | null
  sales_percentile: number
  diagnosis: 'CAPACITY_PRESSURE' | 'LOW_DEMAND' | 'UNDER_CAPTURED' | 'INCONCLUSIVE' | 'BALANCED' | string
  recommended_action: string
  rationale: string
}

export interface TopUnderservedCell {
  cell_code: string
  governorate_code: string | null
  demand_index: number
  coverage_index: number
  coverage_gap_index: number
  classification: string
  longitude: number
  latitude: number
}

export interface AdvisorAlternativesResponse {
  meta: ResponseMeta
  data: {
    reality_checks: RealityCheckItem[]
    top_underserved_cells: TopUnderservedCell[]
    coverage_counts: Record<string, number>
  }
}

export interface OptionEconomics {
  estimate: boolean
  estimate_label: string
  currency: string
  capex_bhd: number
  annual_opex_bhd: number
  annual_maintenance_bhd: number
  contribution_margin_bhd_per_l: number
  discount_rate: number
  horizon_years: number
  incremental_weekly_liters: number
  annual_incremental_liters: number
  annual_gross_margin_bhd: number
  annual_net_cash_flow_bhd: number
  npv_bhd: number
  roi_pct: number | null
  payback_years: number | null
  break_even_weekly_liters?: number | null
  volume_basis_note: string
  cost_basis_note?: string
}

export interface OptionQueueSummary {
  peak_hour_local: number
  peak_utilization: number
  peak_utilization_pct: number
  peak_queue_state: string
  peak_wait_min: number | null
  avg_commuter_finite_wait_min: number | null
  unstable_hours_per_day: number
  red_hours_per_day: number
}

export interface QueueReliefEfficiency {
  peak_util_drop_pct: number
  peak_wait_min_reduced: number | null
  unstable_hours_eliminated: number
  red_hours_eliminated: number
  util_drop_pct_per_100k_bhd: number | null
  wait_min_reduced_per_100k_bhd: number | null
}

export interface AdvisorComparePayload {
  station_code: string
  service_time_reduction_pct: number
  extra_gasoline_servers: number
  extra_diesel_servers: number
  candidate_cell_code?: string | null
  candidate_gasoline_servers: number
  candidate_diesel_servers: number
  huff_alpha: number
  travel_time_half_decay_minutes: number
  urban_congestion_multiplier: number
  outside_option_attractiveness: number
  margin_bhd_per_l: number
  discount_rate: number
  horizon_years: number
}

export interface AdvisorCompareResponse {
  meta: ResponseMeta
  data: {
    target_station: {
      station_code: string
      name: string
      cluster: string
      baseline_queue: OptionQueueSummary
      weekly_liters_sold: number
    }
    recommended_option: string
    recommendation_reason: string
    options: {
      operational_fix: {
        label: string
        service_time_reduction_pct: number
        post_queue: OptionQueueSummary
        meets_service_target?: boolean
        queue_relief_efficiency: QueueReliefEfficiency
        economics: OptionEconomics
      }
      site_expansion: {
        label: string
        extra_gasoline_servers: number
        extra_diesel_servers: number
        autonomy_gain_hours: number
        post_queue: OptionQueueSummary
        meets_service_target?: boolean
        queue_relief_efficiency: QueueReliefEfficiency
        net_new_weekly_volume_l: number
        economics: OptionEconomics
      }
      new_station: {
        label: string
        meets_service_target?: boolean
        target_meets_service_target?: boolean
        candidate_site: {
          source_cell_code: string
          snapped_longitude: number
          snapped_latitude: number
          road_class: string
          road_name: string | null
          snap_offset_m: number
          snap_confidence: number
        }
        demand_shift: {
          weekly_candidate_volume_l: number
          cannibalized_weekly_volume_l: number
          net_new_weekly_volume_l: number
          outside_option_share_before: number
          outside_option_share_after: number
          conservation_error_l: number
          conservation_check: string
          station_impacts: Array<{
            station_code: string
            name: string
            volume_change_weekly_l: number
            volume_change_pct: number
          }>
        }
        tanker_impact_estimate: {
          new_station_gross_weekly_delivery_l: number
          incumbent_delivery_reduction_l: number
          net_depot_throughput_delta_l: number
          method: string
        }
        target_post_queue: OptionQueueSummary
        new_station_queue: OptionQueueSummary
        queue_relief_efficiency: QueueReliefEfficiency
        sensitivity: {
          decision_confidence: string
          net_new_weekly_min_l: number
          net_new_weekly_base_l: number
          net_new_weekly_max_l: number
          relative_spread: number
        }
        economics: OptionEconomics
      }
    }
    shared_assumptions: Record<string, unknown>
  }
}

export interface InventoryAlertItem {
  station_code: string
  grade: string
  current_stock_l: number
  tank_capacity_l: number
  safe_fill_capacity_l: number
  effective_safety_stock_l: number
  p90_lead_time_demand_l: number
  forecast_mean_hourly_burn_l: number
  time_to_safety_stock_hours: number | null
  alert_status: 'CRITICAL' | 'SCHEDULE_SOON' | 'HEALTHY' | 'NOT_APPLICABLE' | string
  projected_stock_at_arrival_l: number
  projected_ullage_at_arrival_l: number
  recommended_delivery_l: number
  forecast_series: Array<{
    hour_offset: number
    hour_start: string
    forecast_burn_l: number
    scheduled_delivery_l: number
    projected_stock_l: number
    safety_stock_l: number
  }>
}

export interface InventoryAlertsResponse {
  meta: ResponseMeta
  summary: {
    as_of: string | null
    total_tanks: number
    critical_count: number
    schedule_soon_count: number
    healthy_count: number
    not_applicable_count: number
    total_recommended_delivery_l: number
  }
  items: InventoryAlertItem[]
}

export interface DispatchRunListItem {
  run_id: string
  plan_date: string
  status: string
  solver_status: string | null
  objective_value: number | null
  runtime_ms: number | null
  summary: {
    total_vehicles_used?: number
    total_trips_used?: number
    total_stations_served?: number
    total_distance_km?: number
    total_fuel_delivered_l?: number
    unserved_orders_count?: number
    peak_stops_count?: number
    validation_status?: string
  } | null
  created_at: string | null
}

export interface DispatchRouteStop {
  station_id: string
  station_code: string
  station_name: string
  longitude: number
  latitude: number
  sequence_number: number
  arrival_time: string | null
  departure_time: string | null
  congestion_band: string | null
  peak_penalty_incurred: number
  deliveries: Record<string, number>
}

export interface DispatchRoute {
  route_id: string
  vehicle_id: string
  vehicle_code: string
  total_capacity_l: number
  shift_start: string
  shift_end: string
  trip_number: number
  route_sequence: number
  total_distance_km: number
  total_duration_minutes: number
  stops: DispatchRouteStop[]
  compartment_loads: Array<{
    compartment_number: number
    capacity_l: number
    fuel_grade: string
    loaded_liters: number
    utilization_pct: number
  }>
}

export interface DispatchRunDetailResponse {
  meta: ResponseMeta
  run_id: string
  plan_date: string
  status: string
  solver_status: string | null
  runtime_ms: number | null
  objective_value: number | null
  depot: {
    depot_code: string
    display_name: string
    reload_duration_minutes: number
    longitude: number
    latitude: number
  } | null
  summary: DispatchRunListItem['summary']
  routes: DispatchRoute[]
  unserved_orders: Array<{
    station_code: string
    station_name: string
    urgency: string
    demands_l: Record<string, number>
    reason: string
  }>
  assumptions: Record<string, unknown>
  created_at: string | null
}

export interface WhatIfRequestPayload {
  scenario_id: string
  candidate_site: {
    longitude: number
    latitude: number
    snap_max_distance_m: number
  }
  design: {
    gasoline_servers: number
    diesel_servers: number
    fuel_grades: string[]
    tank_capacity_l_by_grade: Record<string, number>
    operating_hours: {
      days: number[]
      open: string
      close: string
    }
  }
  model_options: {
    huff_alpha: number
    travel_time_half_decay_minutes: number
    urban_congestion_multiplier: number
    outside_option_attractiveness: number
    include_economics: boolean
    save_scenario: boolean
    scenario_name?: string | null
  }
}

export interface WhatIfResponse {
  meta: ResponseMeta
  status: 'COMPLETED' | 'REJECTED' | string
  input_hash: string
  saved_scenario_id: string | null
  candidate_site: {
    snapped: boolean
    input_location: { longitude: number; latitude: number }
    snapped_location: { longitude: number; latitude: number } | null
    snap_offset_m: number | null
    road_class: string | null
    road_name: string | null
    confidence: number | null
    routing_accessible: boolean
    rejection_reason: string | null
  }
  demand_shift: {
    weekly_candidate_volume_l: number
    cannibalized_weekly_volume_l: number
    net_new_weekly_volume_l: number
    outside_option_share_before: number
    outside_option_share_after: number
    conservation_error_rel: number
    conservation_check: string
    open_hours_per_day: number
    candidate_attractiveness: number
    station_impacts: Array<{
      station_code: string
      name: string
      longitude: number
      latitude: number
      volume_before_weekly_l: number
      volume_after_weekly_l: number
      volume_change_weekly_l: number
      volume_change_pct: number
    }>
  } | null
  queue_relief: {
    affected_stations: Array<{
      station_code: string
      name: string
      before_peak_utilization_pct: number
      after_peak_utilization_pct: number
      utilization_change_pct: number
      before_queue_state: string
      after_queue_state: string
      before_wait_min: number | null
      after_wait_min: number | null
      wait_change_min: number | null
      stabilized_from_unstable: boolean
    }>
    new_station: {
      peak_hour_local: number
      peak_utilization_pct: number
      status: string
      queue_state: string
      estimated_wait_min: number | null
    }
  } | null
  tanker_impact: {
    new_station_gross_weekly_delivery_l: number
    incumbent_delivery_reduction_l: number
    net_depot_throughput_delta_l: number
    reconciliation_check: string
    extra_weekly_trips_estimate: number
    fleet_utilization_delta_pct: number
    estimation_method: string
    exact_vrp_reoptimization: string
  } | null
  economics: OptionEconomics | null
  zoning: {
    status: string
    upda_portal_url: string
  }
}

export interface ZoningReviewItem {
  id: string
  status: string
  parcel_reference: string | null
  reviewer_reference: string | null
  official_reference_url: string | null
  reviewed_at: string | null
  notes: string | null
  created_at: string | null
}

export interface SavedScenarioListItem {
  id: string
  scenario_name: string
  model_version: string
  input_hash: string
  current_zoning_status: string
  road_class: string | null
  weekly_candidate_volume_l: number | null
  cannibalized_weekly_volume_l: number | null
  net_new_weekly_volume_l: number | null
  extra_weekly_trips_estimate: number | null
  npv_bhd: number | null
  created_at: string | null
}

export interface ScenarioCompareResponse {
  meta: ResponseMeta
  scenarios: Array<{
    id: string
    scenario_name: string
    model_version: string
    current_zoning_status: string
    gasoline_servers: number | null
    diesel_servers: number | null
    open_hours_per_day: number | null
    weekly_candidate_volume_l: number | null
    cannibalized_weekly_volume_l: number | null
    net_new_weekly_volume_l: number | null
    conservation_check: string | null
    new_station_peak_util_pct: number | null
    extra_weekly_trips_estimate: number | null
    net_depot_throughput_delta_l: number | null
    npv_bhd: number | null
    payback_years: number | null
  }>
}

export interface LandSignalItem {
  id: string
  source_url: string
  source_title: string
  headline: string
  area: string | null
  signal_type: string
  impact_horizon: string
  published_at: string | null
  evidence_excerpt: string
  ai_summary: string
  summarizer_mode: string
  validation_status: string
  nearest_station_code: string | null
  nearest_station_name: string | null
  nearest_overloaded_station_code: string | null
  nearest_overloaded_station_name: string | null
  distance_to_station_km: number | null
  longitude: number | null
  latitude: number | null
  current_zoning_status: string
  zoning_review_history: ZoningReviewItem[]
}

export interface LandSignalsResponse {
  meta: ResponseMeta
  upda_portal_url: string
  items: LandSignalItem[]
}
