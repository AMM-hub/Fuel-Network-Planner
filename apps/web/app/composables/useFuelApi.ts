import type {
  AdvisorAlternativesResponse,
  AdvisorComparePayload,
  AdvisorCompareResponse,
  CoverageResponse,
  DispatchRunDetailResponse,
  DispatchRunListItem,
  GeoJSONFeatureCollection,
  InventoryAlertsResponse,
  LandSignalsResponse,
  NetworkLoadResponse,
  NetworkMetadataResponse,
  ResponseMeta,
  SavedScenarioListItem,
  ScenarioCompareResponse,
  StationDetailResponse,
  StationInventoryResponse,
  StationProfileResponse,
  WhatIfRequestPayload,
  WhatIfResponse,
  ZoningReviewItem,
} from '~/types/api'

function isAbortError(err: unknown): boolean {
  const e = err as { name?: string; cause?: { name?: string } } | null
  return e?.name === 'AbortError' || e?.cause?.name === 'AbortError'
}

export function useFuelApi() {
  const config = useRuntimeConfig()
  const auth = useAuth()
  const base = (config.public.apiBase as string).replace(/\/+$/, '')

  let loadAbort: AbortController | null = null
  let whatIfAbort: AbortController | null = null

  async function fetchMetadata(): Promise<NetworkMetadataResponse> {
    return await $fetch<NetworkMetadataResponse>(`${base}/api/v1/network/metadata`)
  }

  async function fetchGovernorates(): Promise<GeoJSONFeatureCollection> {
    return await $fetch<GeoJSONFeatureCollection>(`${base}/api/v1/network/governorates`)
  }

  async function fetchRoads(roadClasses = 'motorway,trunk,primary,secondary,motorway_link,trunk_link,primary_link'): Promise<GeoJSONFeatureCollection> {
    return await $fetch<GeoJSONFeatureCollection>(`${base}/api/v1/network/roads`, {
      query: { road_class: roadClasses, limit: 8000 },
    })
  }

  async function fetchNetworkLoad(params: {
    hour: number
    dayType: 'weekday' | 'weekend'
    fuelGrade: string
    cluster?: string
  }): Promise<NetworkLoadResponse | null> {
    if (loadAbort) loadAbort.abort()
    loadAbort = new AbortController()
    try {
      const query: Record<string, string | number> = {
        hour: params.hour,
        day_type: params.dayType,
        fuel_grade: params.fuelGrade,
      }
      if (params.cluster && params.cluster !== 'ALL') {
        query.cluster = params.cluster
      }
      return await $fetch<NetworkLoadResponse>(`${base}/api/v1/network/load`, {
        query,
        signal: loadAbort.signal,
      })
    } catch (err: unknown) {
      if (isAbortError(err)) return null
      throw err
    }
  }

  async function fetchStationDetail(stationRef: string): Promise<StationDetailResponse> {
    return await $fetch<StationDetailResponse>(`${base}/api/v1/stations/${encodeURIComponent(stationRef)}`)
  }

  async function fetchStationProfile(stationRef: string, fuelGrade = 'ALL'): Promise<StationProfileResponse> {
    return await $fetch<StationProfileResponse>(`${base}/api/v1/stations/${encodeURIComponent(stationRef)}/profile`, {
      query: { fuel_grade: fuelGrade },
    })
  }

  async function fetchStationInventory(stationRef: string, hours = 72): Promise<StationInventoryResponse> {
    return await $fetch<StationInventoryResponse>(`${base}/api/v1/stations/${encodeURIComponent(stationRef)}/inventory`, {
      query: { hours },
    })
  }

  async function fetchCoverage(params?: {
    urbanCongestionMultiplier?: number
    halfDecayMinutes?: number
    catchmentCutoffMinutes?: number
  }): Promise<CoverageResponse> {
    const query: Record<string, number> = {}
    if (params?.urbanCongestionMultiplier != null) query.urban_congestion_multiplier = params.urbanCongestionMultiplier
    if (params?.halfDecayMinutes != null) query.travel_time_half_decay_minutes = params.halfDecayMinutes
    if (params?.catchmentCutoffMinutes != null) query.catchment_cutoff_minutes = params.catchmentCutoffMinutes
    return await $fetch<CoverageResponse>(`${base}/api/v1/network/coverage`, { query })
  }

  async function fetchAdvisorAlternatives(): Promise<AdvisorAlternativesResponse> {
    return await $fetch<AdvisorAlternativesResponse>(`${base}/api/v1/advisor/alternatives`)
  }

  async function postAdvisorCompare(payload: AdvisorComparePayload): Promise<AdvisorCompareResponse> {
    return await $fetch<AdvisorCompareResponse>(`${base}/api/v1/advisor/compare`, {
      method: 'POST',
      body: payload,
    })
  }

  async function fetchInventoryAlerts(horizonHours = 36): Promise<InventoryAlertsResponse> {
    return await $fetch<InventoryAlertsResponse>(`${base}/api/v1/inventory/alerts`, {
      query: { horizon_hours: horizonHours },
    })
  }

  async function submitDispatchRun(payload: {
    plan_date: string
    planning_horizon_hours: number
    maximum_runtime_seconds: number
    peak_penalty_enabled: boolean
  }): Promise<{ run_id: string; job_id: string; status: string }> {
    return await $fetch(`${base}/api/v1/dispatch/runs`, {
      method: 'POST',
      headers: auth.authHeaders(),
      body: {
        plan_date: payload.plan_date,
        planning_horizon_hours: payload.planning_horizon_hours,
        solver: {
          maximum_runtime_seconds: payload.maximum_runtime_seconds,
          peak_penalty_enabled: payload.peak_penalty_enabled,
        },
        allow_noncritical_dropped_deliveries: true,
      },
    })
  }

  async function fetchDispatchRuns(): Promise<{ meta: ResponseMeta; items: DispatchRunListItem[] }> {
    return await $fetch(`${base}/api/v1/dispatch/runs`)
  }

  async function fetchDispatchRun(runId: string): Promise<DispatchRunDetailResponse> {
    return await $fetch<DispatchRunDetailResponse>(`${base}/api/v1/dispatch/runs/${encodeURIComponent(runId)}`)
  }

  async function postWhatIf(payload: WhatIfRequestPayload): Promise<WhatIfResponse | null> {
    if (whatIfAbort) whatIfAbort.abort()
    whatIfAbort = new AbortController()
    try {
      return await $fetch<WhatIfResponse>(`${base}/api/v1/simulations/what-if`, {
        method: 'POST',
        headers: auth.authHeaders(),
        body: payload,
        signal: whatIfAbort.signal,
      })
    } catch (err: unknown) {
      if (isAbortError(err)) return null
      throw err
    }
  }

  async function saveWhatIfScenario(scenarioName: string, req: WhatIfRequestPayload) {
    return await $fetch<{ id: string; scenario_name: string; current_zoning_status: string }>(`${base}/api/v1/simulations/scenarios`, {
      method: 'POST',
      headers: auth.authHeaders(),
      body: { scenario_name: scenarioName, request: req },
    })
  }

  async function fetchSavedScenarios(): Promise<{ meta: ResponseMeta; items: SavedScenarioListItem[] }> {
    return await $fetch(`${base}/api/v1/simulations/scenarios`)
  }

  async function fetchScenarioDetail(scenarioId: string): Promise<Record<string, unknown>> {
    return await $fetch(`${base}/api/v1/simulations/scenarios/${encodeURIComponent(scenarioId)}`)
  }

  async function compareSavedScenarios(ids: string[]): Promise<ScenarioCompareResponse> {
    return await $fetch<ScenarioCompareResponse>(`${base}/api/v1/simulations/compare`, {
      query: { ids: ids.join(',') },
    })
  }

  async function reviewScenarioZoning(scenarioId: string, body: {
    status: string
    parcel_reference?: string
    reviewer_reference?: string
    official_reference_url?: string
    notes?: string
  }): Promise<{ current_zoning_status: string; zoning_review_history: ZoningReviewItem[] }> {
    return await $fetch(`${base}/api/v1/simulations/scenarios/${encodeURIComponent(scenarioId)}/zoning`, {
      method: 'PATCH',
      headers: auth.authHeaders(),
      body,
    })
  }

  async function queueScenarioExactDispatch(scenarioId: string) {
    return await $fetch<{ comparison_id: string; status: string }>(`${base}/api/v1/simulations/scenarios/${encodeURIComponent(scenarioId)}/exact-dispatch`, {
      method: 'POST',
      headers: auth.authHeaders(),
    })
  }

  async function fetchScenarioExactDispatch(scenarioId: string) {
    return await $fetch<{
      status: string
      solver_status: string | null
      runtime_ms: number | null
      baseline_summary: Record<string, unknown> | null
      post_intervention_summary: Record<string, unknown> | null
      delta_summary: Record<string, unknown> | null
    }>(`${base}/api/v1/simulations/scenarios/${encodeURIComponent(scenarioId)}/exact-dispatch`)
  }

  async function fetchLandSignals(params?: { signalType?: string; zoningStatus?: string; area?: string }): Promise<LandSignalsResponse> {
    const query: Record<string, string> = {}
    if (params?.signalType && params.signalType !== 'ALL') query.signal_type = params.signalType
    if (params?.zoningStatus && params.zoningStatus !== 'ALL') query.zoning_status = params.zoningStatus
    if (params?.area) query.area = params.area
    return await $fetch<LandSignalsResponse>(`${base}/api/v1/land-signals`, { query })
  }

  async function triggerLandWatchIngest(): Promise<{ result: Record<string, unknown> }> {
    return await $fetch(`${base}/api/v1/land-signals/ingest`, {
      method: 'POST',
      headers: auth.authHeaders(),
      body: { run_async: false },
    })
  }

  async function reviewSignalZoning(signalId: string, body: {
    status: string
    parcel_reference?: string
    reviewer_reference?: string
    official_reference_url?: string
    notes?: string
  }): Promise<{ current_zoning_status: string; zoning_review_history: ZoningReviewItem[] }> {
    return await $fetch(`${base}/api/v1/land-signals/${encodeURIComponent(signalId)}/zoning`, {
      method: 'PATCH',
      headers: auth.authHeaders(),
      body,
    })
  }

  return {
    base,
    fetchMetadata,
    fetchGovernorates,
    fetchRoads,
    fetchNetworkLoad,
    fetchStationDetail,
    fetchStationProfile,
    fetchStationInventory,
    fetchCoverage,
    fetchAdvisorAlternatives,
    postAdvisorCompare,
    fetchInventoryAlerts,
    submitDispatchRun,
    fetchDispatchRuns,
    fetchDispatchRun,
    postWhatIf,
    saveWhatIfScenario,
    fetchSavedScenarios,
    fetchScenarioDetail,
    compareSavedScenarios,
    reviewScenarioZoning,
    queueScenarioExactDispatch,
    fetchScenarioExactDispatch,
    fetchLandSignals,
    triggerLandWatchIngest,
    reviewSignalZoning,
  }
}
