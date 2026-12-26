<template>
  <div class="view-container">
    <UiPageHeader
      eyebrow="Operations · Inventory & Dispatch"
      title="Tanker Replenishment Planner"
      description="Grade-level P90 safety-stock alerts and asynchronous OR-Tools multi-trip, multi-compartment CVRPTW dispatch optimization with coarse AM/PM peak-avoidance bands (AD-004, AD-007)."
    >
      <template #actions>
        <UiStatusBadge variant="estimate" dot>ESTIMATE · SYNTHETIC FLEET</UiStatusBadge>
      </template>
    </UiPageHeader>

    <UiStateBanner
      v-if="error"
      variant="error"
      title="Dispatch planner error"
      :message="error"
      action-label="Reload"
      @action="initPage"
    />

    <!-- Safety-Stock KPI Strip -->
    <section v-if="alerts" class="kpi-grid-4">
      <UiMetricTile label="Critical (<12h TTS)" :value="alerts.summary.critical_count" sublabel="Immediate replenishment priority" tone="red" />
      <UiMetricTile label="Schedule Soon (12–24h)" :value="alerts.summary.schedule_soon_count" sublabel="Include in today's dispatch" tone="amber" />
      <UiMetricTile label="Healthy (>24h)" :value="alerts.summary.healthy_count" sublabel="Above safety-stock runway" tone="green" />
      <UiMetricTile label="Urgent Demand" :value="`${Math.round(alerts.summary.total_recommended_delivery_l).toLocaleString()} L`" sublabel="Recommended drop total" tone="brand" />
    </section>

    <!-- Dispatch Execution Bar -->
    <section class="panel dispatch-bar">
      <div class="dispatch-fields">
        <label class="field">
          <span>Plan Date</span>
          <input v-model="dispatchForm.plan_date" class="input" type="date" />
        </label>
        <label class="field">
          <span>Horizon (h)</span>
          <input v-model.number="dispatchForm.planning_horizon_hours" class="input" type="number" min="12" max="72" />
        </label>
        <label class="field">
          <span>Solver Limit (s)</span>
          <input v-model.number="dispatchForm.maximum_runtime_seconds" class="input" type="number" min="1" max="10" />
        </label>
        <label class="check-field">
          <input v-model="dispatchForm.peak_penalty_enabled" type="checkbox" />
          <span>Avoid AM/PM peaks (3 coarse bands)</span>
        </label>
      </div>
      <div class="dispatch-cta">
        <span class="solver-note">Status <b>FEASIBLE</b> ≠ globally optimal.</span>
        <button
          v-if="auth.canPlan.value"
          class="btn primary"
          type="button"
          :disabled="runningDispatch"
          @click="launchDispatch"
        >
          {{ runningDispatch ? `Optimizing via worker… (${dispatchElapsedSec}s)` : 'Run Tanker Optimization' }}
        </button>
        <button v-else class="btn" type="button" @click="auth.openLoginModal()">
          Sign in (Planner) to Run Dispatch
        </button>
      </div>
    </section>

    <!-- Active Dispatch Run Workspace -->
    <section v-if="activeRun" class="panel">
      <div class="run-head">
        <div>
          <div class="section-label">Dispatch Run · {{ activeRun.plan_date }}</div>
          <h2>Run <span class="mono">{{ activeRun.run_id.slice(0, 8) }}</span></h2>
        </div>
        <div class="run-badges">
          <UiStatusBadge :variant="activeRun.status === 'COMPLETED' ? 'green' : activeRun.status === 'FAILED' ? 'red' : 'amber'" dot>
            {{ activeRun.status }}
          </UiStatusBadge>
          <UiStatusBadge v-if="activeRun.solver_status" variant="estimate">
            Solver: {{ activeRun.solver_status }}
          </UiStatusBadge>
          <UiStatusBadge v-if="activeRun.runtime_ms != null" variant="neutral">
            <span class="mono num">{{ activeRun.runtime_ms }} ms</span>
          </UiStatusBadge>
          <UiStatusBadge
            v-if="activeRun.summary?.validation_status"
            :variant="activeRun.summary.validation_status === 'PASS' ? 'green' : 'red'"
          >
            Audit: {{ activeRun.summary.validation_status }}
          </UiStatusBadge>
        </div>
      </div>

      <div v-if="activeRun.summary" class="summary-grid">
        <UiMetricTile compact label="Vehicles" :value="activeRun.summary.total_vehicles_used ?? 0" />
        <UiMetricTile compact label="Reload Trips" :value="activeRun.summary.total_trips_used ?? 0" />
        <UiMetricTile compact label="Stations Served" :value="activeRun.summary.total_stations_served ?? 0" />
        <UiMetricTile compact label="Distance" :value="`${activeRun.summary.total_distance_km ?? 0} km`" />
        <UiMetricTile compact label="Delivered" :value="`${Number(activeRun.summary.total_fuel_delivered_l || 0).toLocaleString()} L`" tone="brand" />
        <UiMetricTile compact label="Peak Stops" :value="activeRun.summary.peak_stops_count ?? 0" />
        <UiMetricTile compact label="Unserved" :value="activeRun.summary.unserved_orders_count ?? 0" :tone="(activeRun.summary.unserved_orders_count ?? 0) > 0 ? 'amber' : 'green'" />
      </div>

      <div v-if="activeRun.routes.length" class="dispatch-split">
        <div class="route-map-shell">
          <ClientOnly>
            <div ref="routeMapEl" class="route-map" role="region" aria-label="Optimized tanker delivery routes map"></div>
          </ClientOnly>
        </div>

        <div class="routes-list">
          <article v-for="rt in activeRun.routes" :key="rt.route_id" class="route-card">
            <div class="rt-head">
              <div>
                <strong class="mono">{{ rt.vehicle_code }} · Trip #{{ rt.trip_number }}</strong>
                <div class="rt-sub">Shift {{ rt.shift_start }}–{{ rt.shift_end }} · {{ rt.total_distance_km }} km · {{ Math.round(rt.total_duration_minutes) }} min</div>
              </div>
              <UiStatusBadge variant="neutral">{{ rt.stops.length }} stops</UiStatusBadge>
            </div>

            <div class="comp-grid">
              <div v-for="c in rt.compartment_loads" :key="c.compartment_number" class="comp-box">
                <div class="comp-top">
                  <span class="mono"><b>C{{ c.compartment_number }}</b></span>
                  <span class="grade-chip" :class="gradeClass(c.fuel_grade)">{{ c.fuel_grade }}</span>
                </div>
                <div class="bar-bg">
                  <div class="bar-fill" :class="gradeClass(c.fuel_grade)" :style="{ width: `${Math.min(100, c.utilization_pct)}%` }"></div>
                </div>
                <div class="mono num tiny">{{ c.loaded_liters.toLocaleString() }} / {{ c.capacity_l.toLocaleString() }} L</div>
              </div>
            </div>

            <div class="stops">
              <div v-for="st in rt.stops" :key="`${rt.route_id}-${st.sequence_number}`" class="stop-row">
                <span class="mono"><b>#{{ st.sequence_number }} {{ st.station_code }}</b></span>
                <span class="mono num">{{ st.arrival_time?.slice(11, 16) }}</span>
                <UiStatusBadge variant="neutral">{{ st.congestion_band }}</UiStatusBadge>
                <span class="mono num stop-del">{{ Object.entries(st.deliveries).map(([g, l]) => `${g}: ${Math.round(l).toLocaleString()}L`).join(' · ') }}</span>
              </div>
            </div>
          </article>
        </div>
      </div>

      <div v-if="activeRun.unserved_orders.length" class="unserved-wrap">
        <UiStateBanner
          variant="warning"
          :title="`Unserved Orders (${activeRun.unserved_orders.length}) — Explicitly Reported`"
          message="These orders could not fit within the configured fleet compartment capacities or shift windows."
        />
        <ul class="unserved-list">
          <li v-for="u in activeRun.unserved_orders" :key="u.station_code">
            <b class="mono">{{ u.station_code }}</b> ({{ u.urgency }}) — {{ u.reason }}
          </li>
        </ul>
      </div>
    </section>

    <!-- Inventory Alerts Table + Burn-Down Chart & History -->
    <section class="two-col">
      <div class="panel">
        <div class="panel-head wrap">
          <h3>Safety-Stock Alerts &amp; Recommended Drops</h3>
          <select v-model="alertFilter" class="select" aria-label="Filter alerts">
            <option value="ALL">All Statuses</option>
            <option value="CRITICAL">Critical</option>
            <option value="SCHEDULE_SOON">Schedule Soon</option>
            <option value="HEALTHY">Healthy</option>
          </select>
        </div>
        <div class="table-scroll alerts-scroll">
          <table class="data-table">
            <thead>
              <tr><th>Station</th><th>Grade</th><th>Stock</th><th>P90 SS</th><th>TTS (h)</th><th>Status</th><th>Rec. Drop</th></tr>
            </thead>
            <tbody>
              <tr
                v-for="item in filteredAlerts"
                :key="`${item.station_code}-${item.grade}`"
                class="clickable"
                :class="{ 'row-selected': selectedAlert?.station_code === item.station_code && selectedAlert?.grade === item.grade }"
                @click="selectAlert(item)"
              >
                <td class="mono"><b>{{ item.station_code }}</b></td>
                <td class="mono">{{ item.grade }}</td>
                <td class="mono num">{{ Math.round(item.current_stock_l).toLocaleString() }}</td>
                <td class="mono num">{{ Math.round(item.effective_safety_stock_l).toLocaleString() }}</td>
                <td class="mono num">{{ item.time_to_safety_stock_hours ?? 'N/A' }}</td>
                <td><UiStatusBadge :variant="alertVariant(item.alert_status)">{{ item.alert_status.replaceAll('_', ' ') }}</UiStatusBadge></td>
                <td class="mono num">{{ Math.round(item.recommended_delivery_l).toLocaleString() }} L</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="right-stack">
        <div class="panel">
          <div class="panel-head">
            <h3>
              36h Burn-Down Forecast
              <span v-if="selectedAlert" class="mono muted-inline">· {{ selectedAlert.station_code }} {{ selectedAlert.grade }}</span>
            </h3>
          </div>
          <ClientOnly>
            <div ref="burnChartEl" class="burn-box"></div>
          </ClientOnly>
        </div>

        <div class="panel">
          <h3>Dispatch Run History</h3>
          <div v-if="runsHistory.length" class="table-scroll">
            <table class="data-table">
              <thead><tr><th>Date</th><th>Status</th><th>Solver</th><th>Trips</th><th>Delivered</th></tr></thead>
              <tbody>
                <tr v-for="hr in runsHistory" :key="hr.run_id" class="clickable" @click="loadRunDetail(hr.run_id)">
                  <td class="mono">{{ hr.plan_date }}</td>
                  <td><UiStatusBadge :variant="hr.status === 'COMPLETED' ? 'green' : hr.status === 'FAILED' ? 'red' : 'amber'">{{ hr.status }}</UiStatusBadge></td>
                  <td class="mono">{{ hr.solver_status || '—' }}</td>
                  <td class="mono num">{{ hr.summary?.total_trips_used ?? '—' }}</td>
                  <td class="mono num">{{ hr.summary?.total_fuel_delivered_l ? `${hr.summary.total_fuel_delivered_l.toLocaleString()} L` : '—' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <UiStateBanner
            v-else
            variant="empty"
            title="No dispatch runs yet"
            message='Click "Run Tanker Optimization" above to queue a multi-compartment CVRPTW solve.'
          />
        </div>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import * as echarts from 'echarts'
import maplibregl, { type GeoJSONSource, type Map as MlMap } from 'maplibre-gl'
import UiMetricTile from '~/components/ui/UiMetricTile.vue'
import UiPageHeader from '~/components/ui/UiPageHeader.vue'
import UiStateBanner from '~/components/ui/UiStateBanner.vue'
import UiStatusBadge from '~/components/ui/UiStatusBadge.vue'
import type {
  DispatchRunDetailResponse,
  DispatchRunListItem,
  GeoJSONFeatureCollection,
  InventoryAlertItem,
  InventoryAlertsResponse,
} from '~/types/api'
import { attachChartResize, CHART_AXIS_LABEL, CHART_COLORS, CHART_SPLIT_LINE, CHART_TOOLTIP } from '~/utils/chartTheme'

const api = useFuelApi()
const auth = useAuth()
const alerts = ref<InventoryAlertsResponse | null>(null)
const selectedAlert = ref<InventoryAlertItem | null>(null)
const alertFilter = ref('ALL')
const runsHistory = ref<DispatchRunListItem[]>([])
const activeRun = ref<DispatchRunDetailResponse | null>(null)
const runningDispatch = ref(false)
const dispatchElapsedSec = ref(0)
const error = ref('')
const governorates = ref<GeoJSONFeatureCollection | null>(null)
const roads = ref<GeoJSONFeatureCollection | null>(null)

const dispatchForm = reactive({
  plan_date: '2026-04-05',
  planning_horizon_hours: 36,
  maximum_runtime_seconds: 3,
  peak_penalty_enabled: true,
})

const burnChartEl = ref<HTMLElement | null>(null)
const routeMapEl = ref<HTMLElement | null>(null)
let burnChart: echarts.ECharts | null = null
let burnRo: ResizeObserver | null = null
let routeMap: MlMap | null = null
let routeMapReady = false
let routeMapRo: ResizeObserver | null = null
let pollTimer: ReturnType<typeof setInterval> | null = null

const ROUTE_COLORS = ['#38bdf8', '#34d399', '#fbbf24', '#fb7185', '#a78bfa', '#22d3ee']

const filteredAlerts = computed(() => {
  const list = alerts.value?.items || []
  const filtered = alertFilter.value === 'ALL' ? list : list.filter((i) => i.alert_status === alertFilter.value)
  return filtered.slice(0, 30)
})

function alertVariant(st: string): 'red' | 'amber' | 'green' | 'neutral' {
  if (st === 'CRITICAL') return 'red'
  if (st === 'SCHEDULE_SOON') return 'amber'
  if (st === 'HEALTHY') return 'green'
  return 'neutral'
}

function gradeClass(g: string): string {
  if (g === '91') return 'g91'
  if (g === '95') return 'g95'
  return 'gdiesel'
}

function renderBurnChart() {
  if (!burnChartEl.value || !selectedAlert.value) return
  if (!burnChart) {
    burnChart = echarts.init(burnChartEl.value)
    burnRo = attachChartResize(burnChartEl.value, burnChart)
  }
  const s = selectedAlert.value.forecast_series
  burnChart.setOption({
    animation: false,
    grid: { top: 20, right: 16, bottom: 28, left: 56 },
    tooltip: { trigger: 'axis', ...CHART_TOOLTIP },
    xAxis: {
      type: 'category',
      data: s.map((p) => `+${p.hour_offset}h`),
      axisLabel: { ...CHART_AXIS_LABEL, interval: 5 },
      axisLine: { lineStyle: { color: CHART_COLORS.axis } },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value',
      axisLabel: { ...CHART_AXIS_LABEL, formatter: (v: number) => `${Math.round(v / 1000)}k` },
      splitLine: CHART_SPLIT_LINE,
    },
    series: [
      {
        name: 'Projected Stock (L)',
        type: 'line',
        showSymbol: false,
        data: s.map((p) => p.projected_stock_l),
        lineStyle: { color: CHART_COLORS.brand, width: 2.2 },
        areaStyle: { color: CHART_COLORS.brandSoft },
      },
      {
        name: 'P90 Safety Stock (L)',
        type: 'line',
        data: s.map((p) => p.safety_stock_l),
        lineStyle: { color: CHART_COLORS.red, type: 'dashed', width: 1.5 },
        symbol: 'none',
      },
    ],
  })
}

function buildRouteGeoJSON() {
  if (!activeRun.value?.depot) return { lines: { type: 'FeatureCollection', features: [] }, pts: { type: 'FeatureCollection', features: [] } }
  const depot = activeRun.value.depot
  const lineFeatures = activeRun.value.routes.map((rt, idx) => ({
    type: 'Feature' as const,
    properties: { color: ROUTE_COLORS[idx % ROUTE_COLORS.length], label: `${rt.vehicle_code} #${rt.trip_number}` },
    geometry: {
      type: 'LineString' as const,
      coordinates: [
        [depot.longitude, depot.latitude],
        ...rt.stops.map((s) => [s.longitude, s.latitude]),
        [depot.longitude, depot.latitude],
      ],
    },
  }))
  const pointFeatures = [
    {
      type: 'Feature' as const,
      properties: { label: depot.depot_code, color: '#ffffff', radius: 9 },
      geometry: { type: 'Point' as const, coordinates: [depot.longitude, depot.latitude] },
    },
    ...activeRun.value.routes.flatMap((rt, idx) =>
      rt.stops.map((s) => ({
        type: 'Feature' as const,
        properties: { label: s.station_code, color: ROUTE_COLORS[idx % ROUTE_COLORS.length], radius: 6.5 },
        geometry: { type: 'Point' as const, coordinates: [s.longitude, s.latitude] },
      })),
    ),
  ]
  return {
    lines: { type: 'FeatureCollection', features: lineFeatures },
    pts: { type: 'FeatureCollection', features: pointFeatures },
  }
}

function syncRouteMapData() {
  if (!routeMap || !routeMapReady || !activeRun.value?.depot) return
  const { lines, pts } = buildRouteGeoJSON()
  const gs = routeMap.getSource('r-gov') as GeoJSONSource | undefined
  if (gs && governorates.value) gs.setData(governorates.value as never)
  const rs = routeMap.getSource('r-rds') as GeoJSONSource | undefined
  if (rs && roads.value) rs.setData(roads.value as never)
  const ls = routeMap.getSource('r-lines') as GeoJSONSource | undefined
  const ps = routeMap.getSource('r-pts') as GeoJSONSource | undefined
  ls?.setData(lines as never)
  ps?.setData(pts as never)

  const coords: [number, number][] = pts.features.map((f) => f.geometry.coordinates as [number, number])
  if (coords.length >= 2) {
    const bounds = new maplibregl.LngLatBounds(coords[0], coords[0])
    coords.forEach((c) => bounds.extend(c))
    routeMap.fitBounds(bounds, { padding: 48, maxZoom: 12.2, duration: 0 })
  }
}

async function renderRouteMap() {
  await nextTick()
  if (!routeMapEl.value || !activeRun.value?.depot) return
  // The map container is inside `v-if="activeRun.routes.length"`, so a new dispatch run
  // (QUEUED detail has no routes) destroys and recreates the DOM node while the MapLibre
  // instance stays bound to the detached canvas — the panel then renders blank. Rebuild
  // the map whenever the live instance is no longer mounted in the current container.
  if (routeMap) {
    const mountedCanvas = routeMap.getCanvas()
    if (!mountedCanvas || !routeMapEl.value.contains(mountedCanvas)) {
      routeMapRo?.disconnect()
      routeMapRo = null
      routeMap.remove()
      routeMap = null
      routeMapReady = false
    }
  }
  if (!routeMap) {
    const depot = activeRun.value.depot
    routeMap = new maplibregl.Map({
      container: routeMapEl.value,
      style: { version: 8, sources: {}, layers: [{ id: 'bg', type: 'background', paint: { 'background-color': '#0d1b2a' } }] },
      center: [depot.longitude, depot.latitude],
      zoom: 10.6,
      attributionControl: false,
    })
    routeMap.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'bottom-right')
    routeMap.on('load', () => {
      if (!routeMap) return
      routeMapReady = true
      routeMap.addSource('r-gov', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } as never })
      routeMap.addLayer({ id: 'r-gov-fill', type: 'fill', source: 'r-gov', paint: { 'fill-color': '#1e334d', 'fill-opacity': 0.95 } })
      routeMap.addLayer({ id: 'r-gov-line', type: 'line', source: 'r-gov', paint: { 'line-color': '#638cb8', 'line-width': 1.25 } })
      routeMap.addSource('r-rds', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } as never })
      routeMap.addLayer({ id: 'r-rds-line', type: 'line', source: 'r-rds', paint: { 'line-color': '#35547a', 'line-width': 0.9 } })
      routeMap.addSource('r-lines', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } as never })
      routeMap.addLayer({ id: 'r-lines-layer', type: 'line', source: 'r-lines', paint: { 'line-color': ['get', 'color'], 'line-width': 2.8, 'line-opacity': 0.9 } })
      routeMap.addSource('r-pts', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } as never })
      routeMap.addLayer({
        id: 'r-pts-layer',
        type: 'circle',
        source: 'r-pts',
        paint: { 'circle-color': ['get', 'color'], 'circle-radius': ['get', 'radius'], 'circle-stroke-width': 2, 'circle-stroke-color': '#0f172a' },
      })
      syncRouteMapData()
    })
    if (typeof ResizeObserver !== 'undefined') {
      routeMapRo = new ResizeObserver(() => routeMap?.resize())
      routeMapRo.observe(routeMapEl.value)
    }
  } else {
    syncRouteMapData()
  }
}

function selectAlert(item: InventoryAlertItem) {
  selectedAlert.value = item
  nextTick(renderBurnChart)
}

async function loadRunDetail(runId: string) {
  try {
    activeRun.value = await api.fetchDispatchRun(runId)
    await renderRouteMap()
  } catch {
    error.value = 'Could not load dispatch run details.'
  }
}

async function refreshHistory() {
  const res = await api.fetchDispatchRuns()
  runsHistory.value = res.items
}

async function launchDispatch() {
  runningDispatch.value = true
  dispatchElapsedSec.value = 0
  error.value = ''
  if (pollTimer) clearInterval(pollTimer)
  const startedAt = Date.now()
  try {
    const queued = await api.submitDispatchRun(dispatchForm)
    pollTimer = setInterval(async () => {
      dispatchElapsedSec.value = Math.max(1, Math.round((Date.now() - startedAt) / 1000))
      if (Date.now() - startedAt > 60_000) {
        if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
        runningDispatch.value = false
        error.value = 'Dispatch optimization timed out after 60s. Check worker logs.'
        return
      }
      try {
        const detail = await api.fetchDispatchRun(queued.run_id)
        activeRun.value = detail
        if (detail.status === 'COMPLETED' || detail.status === 'FAILED') {
          if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
          runningDispatch.value = false
          if (detail.status === 'FAILED') {
            const errText = (detail.summary as Record<string, unknown> | null)?.error
            error.value = errText ? `Dispatch run failed: ${String(errText)}` : 'Dispatch optimization job failed.'
          }
          await refreshHistory()
          await renderRouteMap()
        }
      } catch {
        if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
        runningDispatch.value = false
        error.value = 'Lost connection while polling dispatch optimization status.'
      }
    }, 800)
  } catch {
    runningDispatch.value = false
    error.value = 'Failed to submit dispatch optimization job.'
  }
}

async function initPage() {
  error.value = ''
  try {
    const [al, govs, rds] = await Promise.all([
      api.fetchInventoryAlerts(36),
      api.fetchGovernorates(),
      api.fetchRoads(),
    ])
    alerts.value = al
    governorates.value = govs
    roads.value = rds
    selectedAlert.value = al.items[0] || null
    await nextTick()
    renderBurnChart()
    await refreshHistory()
    if (runsHistory.value.length) {
      await loadRunDetail(runsHistory.value[0]!.run_id)
    }
  } catch {
    error.value = 'Could not load inventory alerts or dispatch history.'
  }
}

onMounted(initPage)

onBeforeUnmount(() => {
  if (pollTimer) clearInterval(pollTimer)
  burnRo?.disconnect()
  routeMapRo?.disconnect()
  burnChart?.dispose()
  routeMap?.remove()
})
</script>

<style scoped>
.kpi-grid-4 {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.dispatch-bar {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.dispatch-fields {
  display: flex;
  align-items: flex-end;
  gap: 12px;
  flex-wrap: wrap;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-secondary);
}

.field .input {
  width: 140px;
}

.check-field {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-height: 34px;
  font-size: 12px;
  color: var(--ink-secondary);
  cursor: pointer;
}

.dispatch-cta {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.solver-note {
  font-size: 11.5px;
  color: var(--ink-muted);
}

.run-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 12px;
}

.run-head h2 {
  margin: 2px 0 0;
  font-size: 18px;
  color: var(--ink);
}

.run-badges {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.summary-grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 8px;
}

.dispatch-split {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.1fr);
  gap: 14px;
  margin-top: 14px;
}

.route-map-shell {
  min-height: 380px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  overflow: hidden;
  background: var(--map-bg);
}

.route-map {
  width: 100%;
  height: 100%;
  min-height: 380px;
}

.routes-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 460px;
  overflow-y: auto;
  min-width: 0;
}

.route-card {
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 11px 12px;
}

.rt-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
}

.rt-sub {
  font-size: 11px;
  color: var(--ink-muted);
  margin-top: 2px;
}

.comp-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(110px, 1fr));
  gap: 6px;
  margin-top: 9px;
}

.comp-box {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 6px 7px;
}

.comp-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 11px;
  margin-bottom: 4px;
}

.grade-chip {
  font-size: 10px;
  font-weight: 700;
  padding: 1px 5px;
  border-radius: 4px;
}
.grade-chip.g91 { background: #dbeafe; color: #1d4ed8; }
.grade-chip.g95 { background: #ccfbf1; color: #0f766e; }
.grade-chip.gdiesel { background: #fef3c7; color: #b45309; }

.bar-bg {
  height: 5px;
  border-radius: 99px;
  background: var(--surface-muted);
  overflow: hidden;
  margin-bottom: 3px;
}

.bar-fill { height: 100%; border-radius: 99px; }
.bar-fill.g91 { background: #2563eb; }
.bar-fill.g95 { background: #0d9488; }
.bar-fill.gdiesel { background: #d97706; }

.tiny { font-size: 10.5px; color: var(--ink-muted); }

.stops {
  margin-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.stop-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 11.5px;
  padding-top: 5px;
  border-top: 1px solid var(--border);
  color: var(--ink-secondary);
}

.stop-del { color: var(--ink-muted); }

.unserved-wrap {
  margin-top: 14px;
}

.unserved-list {
  margin: 8px 0 0;
  padding-left: 18px;
  font-size: 12px;
  color: var(--ink-secondary);
}

.two-col {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr);
  gap: 12px;
}

.panel-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}

.panel-head.wrap { flex-wrap: wrap; }

.panel h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 700;
  color: var(--ink);
}

.muted-inline {
  font-weight: 500;
  font-size: 12px;
  color: var(--ink-muted);
}

.right-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.alerts-scroll {
  max-height: 460px;
  overflow-y: auto;
}

.burn-box {
  width: 100%;
  height: 220px;
}

.row-selected td {
  background: var(--brand-soft) !important;
}

@media (max-width: 1120px) {
  .summary-grid { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  .dispatch-split, .two-col { grid-template-columns: 1fr; }
}

@media (max-width: 900px) {
  .kpi-grid-4 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}

@media (max-width: 640px) {
  .kpi-grid-4, .summary-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .field .input { width: 100%; }
  .dispatch-fields { width: 100%; }
  .field { flex: 1 1 130px; }
}
</style>
