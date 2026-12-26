<template>
  <div class="view-container">
    <UiPageHeader
      eyebrow="Strategy · Interactive Scenario Lab"
      title="What-If New Station Simulator"
      description="Drop a pin on Bahrain's arterial network (or enter coordinates) to inspect road snapping, Huff demand redistribution (AD-002), Phase 1 M/M/c queue relief (AD-006), fast marginal tanker impact, and synthetic NPV (AD-003)."
    >
      <template #actions>
        <UiStatusBadge variant="estimate" dot>ESTIMATE — Synthetic Baseline</UiStatusBadge>
      </template>
    </UiPageHeader>

    <!-- 4-step workflow orientation -->
    <ol class="workflow-steps" aria-label="Simulation workflow">
      <li><span>1</span> Place Pin</li>
      <li><span>2</span> Configure Bays &amp; Hours</li>
      <li><span>3</span> Inspect Impact</li>
      <li><span>4</span> Save &amp; Verify Zoning</li>
    </ol>

    <UiStateBanner
      v-if="error"
      variant="error"
      title="Simulator notice"
      :message="error"
    />

    <!-- Primary Split: MapLibre Workspace + Station Config -->
    <div class="sim-split">
      <div class="map-col panel-flush">
        <div class="map-bar">
          <span>Click map to place candidate pin · Dashed line shows arterial snap · Amber lines show cannibalized flow</span>
          <UiStatusBadge v-if="simulating" variant="amber">Simulating…</UiStatusBadge>
          <span v-else-if="lastLatencyMs" class="mono num lat-pill">{{ lastLatencyMs }} ms</span>
        </div>
        <ClientOnly>
          <div ref="mapEl" class="sim-map" role="region" aria-label="Interactive Bahrain site-selection map"></div>
        </ClientOnly>
        <div v-if="sim && !sim.candidate_site.snapped" class="snap-bar rejected" role="alert">
          <strong>Pin Rejected:</strong> {{ sim.candidate_site.rejection_reason }}
        </div>
        <div v-else-if="sim && sim.candidate_site.snapped" class="snap-bar ok">
          <UiStatusBadge variant="green" dot>Snapped: {{ sim.candidate_site.road_class }}</UiStatusBadge>
          <span class="mono num">{{ sim.candidate_site.snap_offset_m?.toFixed(1) }} m offset</span>
          <span class="mono num">conf {{ sim.candidate_site.confidence?.toFixed(2) }}</span>
          <span v-if="sim.candidate_site.road_name" class="road-name">{{ sim.candidate_site.road_name }}</span>
          <button type="button" class="btn sm fit-btn" @click="fitBahrain">Reset View</button>
        </div>
      </div>

      <aside class="controls-col panel">
        <div class="cfg-head">
          <h3>Candidate Station Design</h3>
          <span v-if="simulating" class="pill amber">Calculating…</span>
        </div>

        <div class="two-mini">
          <label class="ctrl">
            <span>Longitude</span>
            <input v-model.number="pin.longitude" data-testid="sim-lon" class="input" type="number" step="0.001" min="50.2" max="50.9" />
          </label>
          <label class="ctrl">
            <span>Latitude</span>
            <input v-model.number="pin.latitude" data-testid="sim-lat" class="input" type="number" step="0.001" min="25.7" max="26.4" />
          </label>
        </div>
        <button class="btn" type="button" :disabled="simulating" @click="runSimulation">
          {{ simulating ? 'Calculating…' : 'Run at Coordinates' }}
        </button>

        <div class="cfg-group">
          <span class="ctrl-label">Fuel Grades Offered</span>
          <div class="grade-checks">
            <label v-for="g in ['91', '95', 'DIESEL']" :key="g" class="chk" :class="{ checked: design.fuel_grades.includes(g) }">
              <input type="checkbox" :checked="design.fuel_grades.includes(g)" @change="toggleGrade(g)" />
              <span>{{ g }}</span>
            </label>
          </div>
        </div>

        <label class="ctrl">
          <span>Shared Gasoline Bays (91/95): <b class="num">{{ design.gasoline_servers }}</b></span>
          <input
            v-model.number="design.gasoline_servers"
            type="range"
            :min="hasGasGrade ? 1 : 0"
            :max="hasGasGrade ? 12 : 0"
            :disabled="!hasGasGrade"
            @input="scheduleRun"
          />
        </label>

        <label class="ctrl">
          <span>Dedicated Diesel Bays: <b class="num">{{ design.diesel_servers }}</b></span>
          <input
            v-model.number="design.diesel_servers"
            type="range"
            :min="hasDieselGrade ? 1 : 0"
            :max="hasDieselGrade ? 6 : 0"
            :disabled="!hasDieselGrade"
            @input="scheduleRun"
          />
        </label>

        <div class="two-mini">
          <label class="ctrl">
            <span>Open (HH:MM)</span>
            <input v-model="design.open" class="input" type="time" @change="scheduleRun" />
          </label>
          <label class="ctrl">
            <span>Close (HH:MM)</span>
            <input v-model="design.close" class="input" type="time" @change="scheduleRun" />
          </label>
        </div>

        <label class="ctrl">
          <span>Tank 91 Capacity: <b class="num">{{ design.tank91.toLocaleString() }} L</b></span>
          <input v-model.number="design.tank91" type="range" min="20000" max="120000" step="5000" @input="scheduleRun" />
        </label>

        <details class="sens-details">
          <summary>Huff Gravity Sensitivity</summary>
          <div class="sens-inner">
            <label class="ctrl">
              <span>Outside Option (AD-002): <b class="num">{{ options.outside_option_attractiveness.toFixed(2) }}</b></span>
              <input v-model.number="options.outside_option_attractiveness" type="range" min="0" max="2.5" step="0.05" @input="scheduleRun" />
            </label>
            <label class="ctrl">
              <span>Half-Decay: <b class="num">{{ options.travel_time_half_decay_minutes.toFixed(1) }} min</b></span>
              <input v-model.number="options.travel_time_half_decay_minutes" type="range" min="2" max="15" step="0.5" @input="scheduleRun" />
            </label>
          </div>
        </details>

        <div class="save-box">
          <input v-model="scenarioName" class="input" type="text" placeholder="Scenario name (e.g. Tubli 6+2)" aria-label="Scenario name" />
          <button v-if="auth.canPlan.value" class="btn primary" type="button" :disabled="saving || !sim || sim.status !== 'COMPLETED'" @click="saveScenario">
            {{ saving ? 'Saving…' : 'Save Scenario' }}
          </button>
          <button v-else class="btn" type="button" @click="auth.openLoginModal()">
            Sign In to Save
          </button>
        </div>
        <div v-if="statusMsg" class="msg">{{ statusMsg }}</div>
      </aside>
    </div>

    <!-- Live Simulated Results -->
    <template v-if="sim && sim.status === 'COMPLETED' && sim.demand_shift && sim.queue_relief && sim.tanker_impact">
      <div class="sim-banner">
        <strong>Simulated Impact Preview</strong> — deterministic model outputs on the synthetic baseline (not observed sales).
      </div>

      <section class="results-grid">
        <div class="panel">
          <div class="card-head">
            <h3>Huff Demand Shift</h3>
            <UiStatusBadge :variant="sim.demand_shift.conservation_check === 'PASS' ? 'green' : 'red'">
              {{ sim.demand_shift.conservation_check }}
            </UiStatusBadge>
          </div>
          <dl class="kv">
            <dt>Candidate Vol.</dt><dd class="mono num"><b>{{ Math.round(sim.demand_shift.weekly_candidate_volume_l).toLocaleString() }} L/wk</b></dd>
            <dt>Cannibalized</dt><dd class="mono num">{{ Math.round(sim.demand_shift.cannibalized_weekly_volume_l).toLocaleString() }} L/wk</dd>
            <dt>Net-New Captured</dt><dd class="mono num"><b>{{ Math.round(sim.demand_shift.net_new_weekly_volume_l).toLocaleString() }} L/wk</b></dd>
            <dt>Open Hours/Day</dt><dd class="mono num">{{ sim.demand_shift.open_hours_per_day }} h</dd>
          </dl>
          <ClientOnly>
            <div ref="shiftChartEl" class="mini-chart"></div>
          </ClientOnly>
        </div>

        <div class="panel">
          <div class="card-head">
            <h3>Fast Marginal Tanker Impact</h3>
            <UiStatusBadge variant="amber">FAST_MARGINAL_ROUTE_ESTIMATE</UiStatusBadge>
          </div>
          <dl class="kv">
            <dt>New Gross Delivery</dt><dd class="mono num">{{ Math.round(sim.tanker_impact.new_station_gross_weekly_delivery_l).toLocaleString() }} L/wk</dd>
            <dt>Incumbent Saved</dt><dd class="mono num">-{{ Math.round(sim.tanker_impact.incumbent_delivery_reduction_l).toLocaleString() }} L/wk</dd>
            <dt>Net Depot Δ</dt><dd class="mono num"><b>+{{ Math.round(sim.tanker_impact.net_depot_throughput_delta_l).toLocaleString() }} L/wk</b></dd>
            <dt>Extra Weekly Trips</dt><dd class="mono num"><b>+{{ sim.tanker_impact.extra_weekly_trips_estimate }}</b></dd>
            <dt>Fleet Util Δ</dt><dd class="mono num">+{{ sim.tanker_impact.fleet_utilization_delta_pct }}%</dd>
          </dl>
          <div v-if="activeSavedId" class="exact-wrap">
            <button v-if="auth.canPlan.value" class="btn" type="button" :disabled="runningExact" @click="triggerExactDispatch">
              {{ runningExact ? `Solving OR-Tools… (${exactElapsedSec}s)` : 'Run Exact OR-Tools Comparison' }}
            </button>
            <button v-else class="btn" type="button" @click="auth.openLoginModal()">
              Sign in (Planner) for Exact OR-Tools
            </button>
            <div v-if="exactComp" class="exact-box mono" :class="{ failed: exactComp.status === 'FAILED' }">
              Status: {{ exactComp.status }} ({{ exactComp.solver_status || 'pending' }})
              <span v-if="exactComp.delta_summary"> · Trips Δ: {{ exactComp.delta_summary.trips_delta }} · Dist Δ: {{ exactComp.delta_summary.distance_km_delta }} km</span>
            </div>
          </div>
          <p v-else class="hint-text">Save a scenario snapshot to unlock async exact OR-Tools VRP comparison (keeps base 24 stations untouched).</p>
        </div>

        <div class="panel">
          <div class="card-head">
            <h3>New Station &amp; Economics</h3>
            <UiStatusBadge variant="estimate">ESTIMATE (BHD)</UiStatusBadge>
          </div>
          <dl class="kv">
            <dt>New Peak Util</dt><dd class="mono num"><b>{{ sim.queue_relief.new_station.peak_utilization_pct }}%</b> ({{ sim.queue_relief.new_station.queue_state }})</dd>
            <dt>New Peak Wait</dt><dd class="mono num">{{ sim.queue_relief.new_station.estimated_wait_min ?? 'null' }} min</dd>
            <dt>NPV (Net-New)</dt><dd class="mono num"><b>{{ sim.economics?.npv_bhd.toLocaleString() ?? '—' }} BHD</b></dd>
            <dt>Break-Even (Net-New)</dt><dd class="mono num">{{ sim.economics?.break_even_weekly_liters != null ? `${Math.round(sim.economics.break_even_weekly_liters).toLocaleString()} L/wk` : '—' }}</dd>
            <dt>Blended Margin</dt><dd class="mono num">{{ sim.economics ? `${sim.economics.contribution_margin_bhd_per_l.toFixed(3)} BHD/L` : '—' }}</dd>
            <dt>Payback</dt><dd class="mono num">{{ sim.economics?.payback_years != null ? `${sim.economics.payback_years} yrs` : 'N/A' }}</dd>
            <dt>Zoning Status</dt><dd><UiStatusBadge variant="neutral">Unverified</UiStatusBadge></dd>
          </dl>
          <a :href="sim.zoning.upda_portal_url" target="_blank" rel="noopener noreferrer" class="btn sm upda-link">
            Verify Parcel on UPDA Portal ↗
          </a>
        </div>
      </section>

      <section class="panel">
        <div class="card-head">
          <h3>Affected Incumbent Queue Relief</h3>
          <UiStatusBadge variant="neutral">Before → After Peak Utilization</UiStatusBadge>
        </div>
        <div v-if="sim.queue_relief.affected_stations.length" class="relief-grid">
          <div v-for="q in sim.queue_relief.affected_stations" :key="q.station_code" class="relief-card" :class="{ stabilized: q.stabilized_from_unstable }">
            <div class="rc-top">
              <b class="mono">{{ q.station_code }}</b>
              <UiStatusBadge v-if="q.stabilized_from_unstable" variant="green">UNSTABLE → FINITE</UiStatusBadge>
            </div>
            <div class="mono num rc-val">{{ q.before_peak_utilization_pct }}% → <b>{{ q.after_peak_utilization_pct }}%</b></div>
            <div class="rc-bars">
              <div class="rc-track"><div class="rc-fill before" :style="{ width: `${Math.min(100, q.before_peak_utilization_pct)}%` }"></div></div>
              <div class="rc-track"><div class="rc-fill after" :style="{ width: `${Math.min(100, q.after_peak_utilization_pct)}%` }"></div></div>
            </div>
            <div class="rc-wait">
              Wait: {{ formatWait(q.before_wait_min) }} → {{ formatWait(q.after_wait_min) }}
            </div>
          </div>
        </div>
        <UiStateBanner
          v-else
          variant="empty"
          title="Minimal incumbent shift"
          message="No existing stations shifted by 0.5% or more at this candidate site."
        />
      </section>
    </template>

    <!-- Saved Scenarios & Append-Only Human Zoning Gate -->
    <section class="two-col">
      <div class="panel">
        <div class="card-head">
          <h3>Saved Scenarios ({{ savedList.length }})</h3>
          <button class="btn primary sm" type="button" :disabled="selectedIds.length < 2" @click="runCompare">
            Compare Selected ({{ selectedIds.length }})
          </button>
        </div>
        <div v-if="savedList.length" class="table-scroll">
          <table class="data-table">
            <thead><tr><th></th><th>Name</th><th>Net-New</th><th>Zoning</th><th>Action</th></tr></thead>
            <tbody>
              <tr v-for="sc in savedList" :key="sc.id">
                <td><input v-model="selectedIds" type="checkbox" :value="sc.id" :aria-label="`Select ${sc.scenario_name}`" /></td>
                <td><b>{{ sc.scenario_name }}</b></td>
                <td class="mono num">{{ sc.net_new_weekly_volume_l ? Math.round(sc.net_new_weekly_volume_l).toLocaleString() : '—' }} L</td>
                <td><UiStatusBadge :variant="zoningVariant(sc.current_zoning_status)">{{ sc.current_zoning_status }}</UiStatusBadge></td>
                <td><button class="btn sm" type="button" @click="selectSavedScenario(sc.id)">Review</button></td>
              </tr>
            </tbody>
          </table>
        </div>
        <UiStateBanner
          v-else
          variant="empty"
          title="No saved scenarios yet"
          message="Save a simulation snapshot above to unlock side-by-side comparison, exact OR-Tools VRP, and human zoning review."
        />
      </div>

      <div v-if="activeSavedId" class="panel">
        <div class="card-head">
          <h3>Human Zoning Gate (Append-Only Audit)</h3>
          <UiStatusBadge :variant="zoningVariant(activeZoningStatus)">{{ activeZoningStatus }}</UiStatusBadge>
        </div>
        <div v-if="auth.canReviewZoning.value" class="zoning-form">
          <div class="small-note">Recording as <b>{{ auth.user.value?.display_name }}</b> (<span class="mono">{{ auth.user.value?.role }}</span>) — server-verified identity.</div>
          <select v-model="zoningForm.status" class="select" aria-label="Zoning status">
            <option>Unverified</option>
            <option>Zoning Compatible</option>
            <option>Restricted</option>
            <option>Shortlisted</option>
          </select>
          <input v-model="zoningForm.parcel_reference" class="input" type="text" placeholder="Parcel / Block ref" />
          <input v-model="zoningForm.notes" class="input z-notes" type="text" placeholder="Reviewer notes" />
          <button class="btn primary" type="button" @click="submitZoning">Record Review</button>
        </div>
        <UiStateBanner
          v-else
          variant="info"
          title="Zoning Reviewer Role Required"
          message="Sign in as reviewer or admin to append a verified human zoning decision."
          action-label="Sign In"
          @action="auth.openLoginModal()"
        />
        <ul class="audit-list">
          <li v-for="rv in activeZoningHistory" :key="rv.id">
            <UiStatusBadge :variant="zoningVariant(rv.status)">{{ rv.status }}</UiStatusBadge>
            <span class="mono audit-ts">{{ rv.created_at?.slice(0, 16).replace('T', ' ') }}</span>
            <span class="audit-note">{{ rv.parcel_reference || '' }} {{ rv.notes || '' }}</span>
          </li>
        </ul>
      </div>
    </section>

    <section v-if="comparison" class="panel">
      <div class="card-head">
        <h3>Side-by-Side Scenario Comparison (Immutable Snapshots)</h3>
        <UiStatusBadge variant="neutral">{{ comparison.scenarios.length }} Snapshots</UiStatusBadge>
      </div>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr><th>Scenario</th><th>Bays (G/D)</th><th>Open h/d</th><th>Candidate L</th><th>Net-New L</th><th>Extra Trips</th><th>NPV (BHD)</th><th>Zoning</th></tr>
          </thead>
          <tbody>
            <tr v-for="c in comparison.scenarios" :key="c.id">
              <td><b>{{ c.scenario_name }}</b></td>
              <td class="mono num">{{ c.gasoline_servers }}/{{ c.diesel_servers }}</td>
              <td class="mono num">{{ c.open_hours_per_day }}</td>
              <td class="mono num">{{ c.weekly_candidate_volume_l ? Math.round(c.weekly_candidate_volume_l).toLocaleString() : '—' }}</td>
              <td class="mono num">{{ c.net_new_weekly_volume_l ? Math.round(c.net_new_weekly_volume_l).toLocaleString() : '—' }}</td>
              <td class="mono num">+{{ c.extra_weekly_trips_estimate }}</td>
              <td class="mono num">{{ c.npv_bhd?.toLocaleString() ?? '—' }}</td>
              <td><UiStatusBadge :variant="zoningVariant(c.current_zoning_status)">{{ c.current_zoning_status }}</UiStatusBadge></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import * as echarts from 'echarts'
import maplibregl, { type GeoJSONSource, type LngLatBoundsLike, type Map as MlMap } from 'maplibre-gl'
import UiPageHeader from '~/components/ui/UiPageHeader.vue'
import UiStateBanner from '~/components/ui/UiStateBanner.vue'
import UiStatusBadge from '~/components/ui/UiStatusBadge.vue'
import type {
  SavedScenarioListItem,
  ScenarioCompareResponse,
  WhatIfRequestPayload,
  WhatIfResponse,
  ZoningReviewItem,
} from '~/types/api'
import { attachChartResize, CHART_AXIS_LABEL, CHART_COLORS, CHART_SPLIT_LINE, CHART_TOOLTIP } from '~/utils/chartTheme'

const BAHRAIN_BOUNDS: LngLatBoundsLike = [
  [50.365, 25.785],
  [50.725, 26.335],
]

const api = useFuelApi()
const auth = useAuth()
const mapEl = ref<HTMLElement | null>(null)
const shiftChartEl = ref<HTMLElement | null>(null)
let map: MlMap | null = null
let mapReady = false
let mapRo: ResizeObserver | null = null
let shiftChart: echarts.ECharts | null = null
let shiftRo: ResizeObserver | null = null
let debounceTimer: ReturnType<typeof setTimeout> | null = null
let exactPoll: ReturnType<typeof setInterval> | null = null

const pin = reactive({ longitude: 50.556, latitude: 26.191 })
const design = reactive({
  fuel_grades: ['91', '95', 'DIESEL'],
  gasoline_servers: 6,
  diesel_servers: 2,
  tank91: 60000,
  tank95: 45000,
  tankDiesel: 40000,
  open: '05:00',
  close: '01:00',
})
const options = reactive({
  outside_option_attractiveness: 0.65,
  travel_time_half_decay_minutes: 5.0,
})

const sim = ref<WhatIfResponse | null>(null)
const simulating = ref(false)
const lastLatencyMs = ref(0)
const scenarioName = ref('')
const saving = ref(false)
const statusMsg = ref('')
const error = ref('')

const savedList = ref<SavedScenarioListItem[]>([])
const selectedIds = ref<string[]>([])
const comparison = ref<ScenarioCompareResponse | null>(null)
const activeSavedId = ref<string | null>(null)
const activeZoningStatus = ref('Unverified')
const activeZoningHistory = ref<ZoningReviewItem[]>([])
const zoningForm = reactive({ status: 'Shortlisted', parcel_reference: '', notes: '' })
const runningExact = ref(false)
const exactElapsedSec = ref(0)
const exactComp = ref<{ status: string; solver_status: string | null; delta_summary: Record<string, unknown> | null } | null>(null)

const hasGasGrade = computed(() => design.fuel_grades.includes('91') || design.fuel_grades.includes('95'))
const hasDieselGrade = computed(() => design.fuel_grades.includes('DIESEL'))

function zoningVariant(st: string): 'green' | 'amber' | 'red' | 'brand' | 'neutral' {
  if (st === 'Zoning Compatible') return 'green'
  if (st === 'Shortlisted') return 'brand'
  if (st === 'Restricted') return 'red'
  return 'neutral'
}

function toggleGrade(grade: string) {
  const idx = design.fuel_grades.indexOf(grade)
  if (idx >= 0) {
    if (design.fuel_grades.length === 1) return
    design.fuel_grades.splice(idx, 1)
  } else {
    design.fuel_grades.push(grade)
  }
  if (!hasGasGrade.value) design.gasoline_servers = 0
  else if (design.gasoline_servers < 1) design.gasoline_servers = 4
  if (!hasDieselGrade.value) design.diesel_servers = 0
  else if (design.diesel_servers < 1) design.diesel_servers = 2
  scheduleRun()
}

function buildPayload(): WhatIfRequestPayload {
  const tanks: Record<string, number> = {}
  if (design.fuel_grades.includes('91')) tanks['91'] = design.tank91
  if (design.fuel_grades.includes('95')) tanks['95'] = design.tank95
  if (design.fuel_grades.includes('DIESEL')) tanks['DIESEL'] = design.tankDiesel
  return {
    scenario_id: 'demo-42017',
    candidate_site: { longitude: pin.longitude, latitude: pin.latitude, snap_max_distance_m: 150 },
    design: {
      gasoline_servers: design.gasoline_servers,
      diesel_servers: design.diesel_servers,
      fuel_grades: [...design.fuel_grades],
      tank_capacity_l_by_grade: tanks,
      operating_hours: { days: [0, 1, 2, 3, 4, 5, 6], open: design.open, close: design.close },
    },
    model_options: {
      huff_alpha: 1.0,
      travel_time_half_decay_minutes: options.travel_time_half_decay_minutes,
      urban_congestion_multiplier: 1.6,
      outside_option_attractiveness: options.outside_option_attractiveness,
      include_economics: true,
      save_scenario: false,
    },
  }
}

function scheduleRun() {
  if (debounceTimer) clearTimeout(debounceTimer)
  debounceTimer = setTimeout(runSimulation, 250)
}

function formatWait(v: number | null | undefined): string {
  return v == null ? 'unstable' : `${v.toFixed(1)}m`
}

function fitBahrain() {
  if (!map || !mapReady) return
  map.fitBounds(BAHRAIN_BOUNDS, { padding: 36, maxZoom: 12.2, duration: 400 })
}

async function runSimulation() {
  error.value = ''
  simulating.value = true
  const t0 = performance.now()
  try {
    const res = await api.postWhatIf(buildPayload())
    if (!res) return
    lastLatencyMs.value = Math.round(performance.now() - t0)
    sim.value = res
    updateMapOverlay()
    await nextTick()
    renderShiftChart()
  } catch {
    error.value = 'Simulation request failed. Verify coordinates (Bahrain bounds) and API health.'
  } finally {
    simulating.value = false
  }
}

function renderShiftChart() {
  if (!shiftChartEl.value || !sim.value?.demand_shift) return
  if (!shiftChart) {
    shiftChart = echarts.init(shiftChartEl.value)
    shiftRo = attachChartResize(shiftChartEl.value, shiftChart)
  }
  const ds = sim.value.demand_shift
  shiftChart.setOption({
    animation: false,
    grid: { top: 14, right: 12, bottom: 26, left: 48 },
    tooltip: { trigger: 'axis', ...CHART_TOOLTIP },
    xAxis: {
      type: 'category',
      data: ['Total', 'Cannib.', 'Net-New'],
      axisLabel: CHART_AXIS_LABEL,
      axisLine: { lineStyle: { color: CHART_COLORS.axis } },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value',
      axisLabel: { ...CHART_AXIS_LABEL, formatter: (v: number) => `${Math.round(v / 1000)}k` },
      splitLine: CHART_SPLIT_LINE,
    },
    series: [{
      type: 'bar',
      barWidth: 34,
      data: [
        { value: Math.round(ds.weekly_candidate_volume_l), itemStyle: { color: CHART_COLORS.brand, borderRadius: [4, 4, 0, 0] } },
        { value: Math.round(ds.cannibalized_weekly_volume_l), itemStyle: { color: CHART_COLORS.amber, borderRadius: [4, 4, 0, 0] } },
        { value: Math.round(ds.net_new_weekly_volume_l), itemStyle: { color: CHART_COLORS.green, borderRadius: [4, 4, 0, 0] } },
      ],
    }],
  })
}

// Explicitly guard with mapReady instead of map.isStyleLoaded() so candidate pin
// and cannibalization flow arrows never get silently dropped during road indexing.
function updateMapOverlay() {
  if (!map || !mapReady) return
  const candSrc = map.getSource('cand') as GeoJSONSource | undefined
  const lineSrc = map.getSource('flows') as GeoJSONSource | undefined
  if (!candSrc || !lineSrc) return

  const pts: Array<Record<string, unknown>> = [
    { type: 'Feature', properties: { kind: 'clicked' }, geometry: { type: 'Point', coordinates: [pin.longitude, pin.latitude] } },
  ]
  const lines: Array<Record<string, unknown>> = []

  if (sim.value?.candidate_site.snapped && sim.value.candidate_site.snapped_location) {
    const sl = sim.value.candidate_site.snapped_location
    pts.push({ type: 'Feature', properties: { kind: 'snapped' }, geometry: { type: 'Point', coordinates: [sl.longitude, sl.latitude] } })
    lines.push({
      type: 'Feature',
      properties: { kind: 'snap', width: 2 },
      geometry: { type: 'LineString', coordinates: [[pin.longitude, pin.latitude], [sl.longitude, sl.latitude]] },
    })
    for (const imp of sim.value.demand_shift?.station_impacts || []) {
      if (imp.volume_change_weekly_l < -500) {
        lines.push({
          type: 'Feature',
          properties: { kind: 'flow', width: Math.min(5.5, Math.max(1.6, Math.abs(imp.volume_change_weekly_l) / 3500)) },
          geometry: { type: 'LineString', coordinates: [[imp.longitude, imp.latitude], [sl.longitude, sl.latitude]] },
        })
      }
    }
  }
  candSrc.setData({ type: 'FeatureCollection', features: pts } as never)
  lineSrc.setData({ type: 'FeatureCollection', features: lines } as never)
}

async function saveScenario() {
  saving.value = true
  statusMsg.value = ''
  error.value = ''
  try {
    const name = scenarioName.value.trim() || `Scenario ${savedList.value.length + 1}`
    const res = await api.saveWhatIfScenario(name, buildPayload())
    statusMsg.value = `Saved immutable scenario '${res.scenario_name}'.`
    scenarioName.value = ''
    await refreshSaved()
    await selectSavedScenario(res.id)
  } catch {
    error.value = 'Could not save scenario snapshot.'
  } finally {
    saving.value = false
  }
}

async function refreshSaved() {
  try {
    const res = await api.fetchSavedScenarios()
    savedList.value = res.items
  } catch {
    error.value = 'Could not load saved scenarios.'
  }
}

async function selectSavedScenario(id: string) {
  error.value = ''
  try {
    activeSavedId.value = id
    const det = await api.fetchScenarioDetail(id)
    activeZoningStatus.value = String(det.current_zoning_status || 'Unverified')
    activeZoningHistory.value = (det.zoning_review_history as ZoningReviewItem[]) || []
    exactComp.value = (det.exact_dispatch_comparison as typeof exactComp.value) || null
  } catch {
    error.value = 'Could not load saved scenario details.'
  }
}

async function runCompare() {
  if (selectedIds.value.length < 2) return
  error.value = ''
  try {
    comparison.value = await api.compareSavedScenarios(selectedIds.value)
  } catch {
    error.value = 'Could not compare selected scenarios.'
  }
}

async function submitZoning() {
  if (!activeSavedId.value) return
  error.value = ''
  try {
    const res = await api.reviewScenarioZoning(activeSavedId.value, zoningForm)
    activeZoningStatus.value = res.current_zoning_status
    activeZoningHistory.value = res.zoning_review_history
    await refreshSaved()
  } catch {
    error.value = 'Could not record zoning review transition.'
  }
}

async function triggerExactDispatch() {
  if (!activeSavedId.value) return
  runningExact.value = true
  exactElapsedSec.value = 0
  error.value = ''
  if (exactPoll) clearInterval(exactPoll)
  const targetId = activeSavedId.value
  const startedAt = Date.now()
  try {
    await api.queueScenarioExactDispatch(targetId)
    exactComp.value = { status: 'QUEUED', solver_status: null, delta_summary: null }
  } catch {
    runningExact.value = false
    error.value = 'Could not queue exact OR-Tools comparison job.'
    return
  }
  exactPoll = setInterval(async () => {
    exactElapsedSec.value = Math.max(1, Math.round((Date.now() - startedAt) / 1000))
    if (Date.now() - startedAt > 60_000) {
      if (exactPoll) { clearInterval(exactPoll); exactPoll = null }
      runningExact.value = false
      error.value = 'Exact OR-Tools comparison timed out after 60s. Check worker logs.'
      return
    }
    try {
      const res = await api.fetchScenarioExactDispatch(targetId)
      exactComp.value = res
      if (res.status === 'COMPLETED' || res.status === 'FAILED') {
        if (exactPoll) { clearInterval(exactPoll); exactPoll = null }
        runningExact.value = false
        if (res.status === 'FAILED') {
          error.value = 'Exact OR-Tools comparison job failed. Check worker logs for structured error_detail.'
        }
      }
    } catch {
      if (exactPoll) { clearInterval(exactPoll); exactPoll = null }
      runningExact.value = false
      error.value = 'Lost connection while polling exact OR-Tools comparison.'
    }
  }, 1000)
}

onMounted(async () => {
  try {
    const [govs, rds, load] = await Promise.all([
      api.fetchGovernorates(),
      api.fetchRoads(),
      api.fetchNetworkLoad({ hour: 7, dayType: 'weekday', fuelGrade: 'ALL' }),
    ])
    if (mapEl.value) {
      map = new maplibregl.Map({
        container: mapEl.value,
        style: { version: 8, sources: {}, layers: [{ id: 'bg', type: 'background', paint: { 'background-color': '#0d1b2a' } }] },
        center: [50.56, 26.14],
        zoom: 10.6,
        attributionControl: false,
      })
      map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'bottom-right')
      map.addControl(
        new maplibregl.AttributionControl({ compact: true, customAttribution: '© OpenStreetMap contributors (ODbL 1.0)' }),
        'bottom-left',
      )
      map.on('load', () => {
        if (!map) return
        mapReady = true
        map.addSource('gov', { type: 'geojson', data: govs as never })
        map.addLayer({
          id: 'gov-fill',
          type: 'fill',
          source: 'gov',
          paint: {
            'fill-color': [
              'match',
              ['get', 'code'],
              'CAPITAL', '#243d5a',
              'MUHARRAQ', '#274464',
              'NORTHERN', '#1f3652',
              'SOUTHERN', '#1c3048',
              '#1f3652',
            ],
            'fill-opacity': 0.96,
          },
        })
        map.addLayer({ id: 'gov-outline', type: 'line', source: 'gov', paint: { 'line-color': '#638cb8', 'line-width': 1.3 } })
        map.addSource('rds', { type: 'geojson', data: rds as never })
        map.addLayer({ id: 'rds-line', type: 'line', source: 'rds', paint: { 'line-color': '#446891', 'line-width': 1.0, 'line-opacity': 0.8 } })
        map.addSource('flows', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } as never })
        map.addLayer({
          id: 'snap-line',
          type: 'line',
          source: 'flows',
          filter: ['==', ['get', 'kind'], 'snap'],
          paint: {
            'line-color': '#e2e8f0',
            'line-width': 2,
            'line-dasharray': [2, 2],
            'line-opacity': 0.92,
          },
        })
        map.addLayer({
          id: 'flows-line',
          type: 'line',
          source: 'flows',
          filter: ['==', ['get', 'kind'], 'flow'],
          paint: {
            'line-color': '#fbbf24',
            'line-width': ['get', 'width'],
            'line-opacity': 0.92,
          },
        })
        if (load) {
          map.addSource('st', { type: 'geojson', data: load as never })
          map.addLayer({
            id: 'st-pts',
            type: 'circle',
            source: 'st',
            paint: { 'circle-radius': 5.5, 'circle-color': '#60a5fa', 'circle-stroke-width': 1.5, 'circle-stroke-color': '#0f172a' },
          })
        }
        map.addSource('cand', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } as never })
        map.addLayer({
          id: 'cand-pts',
          type: 'circle',
          source: 'cand',
          paint: {
            'circle-radius': ['match', ['get', 'kind'], 'snapped', 10, 6],
            'circle-color': ['match', ['get', 'kind'], 'snapped', '#10b981', '#ffffff'],
            'circle-stroke-width': 2.5,
            'circle-stroke-color': '#0f172a',
          },
        })
        map.fitBounds(BAHRAIN_BOUNDS, { padding: 36, maxZoom: 12.2, duration: 0 })
        map.on('click', (e) => {
          pin.longitude = Number(e.lngLat.lng.toFixed(6))
          pin.latitude = Number(e.lngLat.lat.toFixed(6))
          scheduleRun()
        })
        runSimulation()
      })
      if (typeof ResizeObserver !== 'undefined') {
        mapRo = new ResizeObserver(() => map?.resize())
        mapRo.observe(mapEl.value)
      }
    }
  } catch {
    error.value = 'Could not load Bahrain map layers from API.'
  }
  await refreshSaved()
})

onBeforeUnmount(() => {
  if (debounceTimer) clearTimeout(debounceTimer)
  if (exactPoll) clearInterval(exactPoll)
  shiftRo?.disconnect()
  mapRo?.disconnect()
  shiftChart?.dispose()
  if (map) {
    mapReady = false
    map.remove()
  }
})
</script>

<style scoped>
.workflow-steps {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 18px;
  list-style: none;
  margin: 0;
  padding: 0;
  font-size: 12px;
  color: var(--ink-subtle);
  font-weight: 500;
}

.workflow-steps li {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.workflow-steps span {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--brand-soft);
  border: 1px solid var(--brand-border);
  color: var(--brand);
  font-size: 11px;
  font-weight: 700;
}

.sim-split {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) 360px;
  gap: 14px;
  align-items: start;
}

.panel-flush {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  overflow: hidden;
  box-shadow: var(--shadow-sm);
  min-width: 0;
}

.map-bar {
  padding: 8px 12px;
  font-size: 11.5px;
  color: var(--ink-subtle);
  background: var(--surface-subtle);
  border-bottom: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.lat-pill {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: var(--radius-pill);
  background: var(--surface-muted);
  color: var(--ink-secondary);
}

.sim-map {
  width: 100%;
  height: 510px;
  cursor: crosshair;
  background: var(--map-bg);
}

.snap-bar {
  padding: 9px 12px;
  font-size: 12px;
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  border-top: 1px solid var(--border);
  background: var(--surface-subtle);
  color: var(--ink-secondary);
}

.snap-bar.rejected {
  background: var(--red-soft);
  border-top-color: var(--red-border);
  color: var(--red);
}

.road-name { color: var(--ink-muted); }
.fit-btn { margin-left: auto; }

.controls-col {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.cfg-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.cfg-head h3,
.panel h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 700;
  color: var(--ink);
}

.cfg-group {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.ctrl-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-secondary);
}

.grade-checks {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.chk {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 10px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-strong);
  background: var(--surface);
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-secondary);
  cursor: pointer;
}

.chk.checked {
  background: var(--brand-soft);
  border-color: var(--brand-border);
  color: var(--brand);
}

.ctrl {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--ink-secondary);
}

.ctrl .input { width: 100%; }

.two-mini {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.sens-details {
  border-top: 1px solid var(--border);
  padding-top: 8px;
  font-size: 12px;
}

.sens-details summary {
  cursor: pointer;
  font-weight: 600;
  color: var(--ink-secondary);
}

.sens-inner {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 8px;
}

.save-box {
  display: flex;
  gap: 6px;
  padding-top: 8px;
  border-top: 1px solid var(--border);
}

.save-box .input {
  flex: 1;
  min-width: 0;
}

.msg {
  font-size: 12px;
  color: var(--green);
  font-weight: 500;
}

.sim-banner {
  padding: 9px 14px;
  border-radius: var(--radius-md);
  background: var(--brand-soft);
  border: 1px solid var(--brand-border);
  color: var(--brand);
  font-size: 12px;
}

.results-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.kv {
  display: grid;
  grid-template-columns: 128px minmax(0, 1fr);
  gap: 6px 8px;
  margin: 0;
  font-size: 12px;
}

.kv dt { color: var(--ink-muted); }
.kv dd { margin: 0; color: var(--ink); }

.mini-chart {
  width: 100%;
  height: 155px;
  margin-top: 8px;
}

.exact-wrap {
  margin-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.exact-box {
  font-size: 11.5px;
  color: var(--green);
  font-weight: 600;
}
.exact-box.failed { color: var(--red); }

.hint-text {
  margin: 10px 0 0;
  font-size: 11.5px;
  color: var(--ink-muted);
}

.upda-link {
  margin-top: 12px;
}

.relief-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
  gap: 10px;
}

.relief-card {
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 10px 12px;
}

.relief-card.stabilized {
  border-color: var(--green-border);
  background: var(--green-soft);
}

.rc-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
  margin-bottom: 4px;
}

.rc-val { font-size: 13px; color: var(--ink); }

.rc-bars {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin: 6px 0;
}

.rc-track {
  height: 5px;
  border-radius: 99px;
  background: var(--surface-muted);
  overflow: hidden;
}

.rc-fill.before { height: 100%; background: #94a3b8; }
.rc-fill.after { height: 100%; background: var(--green-dot); }

.rc-wait { font-size: 11px; color: var(--ink-muted); }

.two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.zoning-form {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  margin-bottom: 12px;
}

.z-notes { grid-column: 1 / -1; }

.audit-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 180px;
  overflow-y: auto;
  font-size: 12px;
}

.audit-list li {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  border-top: 1px solid var(--border);
  padding-top: 6px;
}

.audit-ts { font-size: 11px; color: var(--ink-muted); }
.audit-note { color: var(--ink-secondary); }

@media (max-width: 1120px) {
  .sim-split, .results-grid, .two-col {
    grid-template-columns: 1fr;
  }
  .sim-map { height: 420px; }
}

@media (max-width: 640px) {
  .zoning-form { grid-template-columns: 1fr; }
  .save-box { flex-direction: column; }
}
</style>
