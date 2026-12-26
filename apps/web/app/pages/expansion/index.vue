<template>
  <div class="view-container">
    <UiPageHeader
      eyebrow="Strategy · Investment Workbench"
      title="Expand vs. Build Advisor"
      description="Compare Operational Fix, Existing Site Expansion, and New Station using the shared M/M/c queue engine, Bahrain urban Coverage Gap Index, Huff Gravity with outside option (AD-002), and synthetic economics (AD-003)."
    >
      <template #actions>
        <UiStatusBadge variant="estimate" dot>ESTIMATE · SYNTHETIC ECONOMICS (BHD)</UiStatusBadge>
      </template>
    </UiPageHeader>

    <UiStateBanner
      v-if="error"
      variant="error"
      title="Advisor calculation unavailable"
      :message="error"
      action-label="Retry"
      @action="loadInitial"
    />

    <!-- Opportunity KPI Strip -->
    <section v-if="alts" class="kpi-grid-4">
      <UiMetricTile
        label="High-Demand Underserved"
        :value="alts.data.coverage_counts.HIGH_DEMAND_UNDERSERVED || 0"
        sublabel="Hex cells needing investigation"
        tone="amber"
      />
      <UiMetricTile
        label="Investigate Cells"
        :value="alts.data.coverage_counts.INVESTIGATE || 0"
        sublabel="Medium demand, low access"
        tone="brand"
      />
      <UiMetricTile
        label="Well-Served Cells"
        :value="alts.data.coverage_counts.WELL_SERVED || 0"
        sublabel="Adequate road accessibility"
        tone="green"
      />
      <UiMetricTile
        label="Low-Demand Cells"
        :value="alts.data.coverage_counts.LOW_DEMAND || 0"
        sublabel="Do not over-invest"
      />
    </section>

    <!-- Scenario Controls with Progressive Disclosure -->
    <section class="panel controls-panel">
      <div class="primary-controls">
        <label class="field field-wide">
          <span>Target Station</span>
          <select v-model="form.station_code" class="select">
            <option v-for="s in alts?.data.reality_checks || []" :key="s.station_code" :value="s.station_code">
              {{ s.station_code }} — {{ s.name }} ({{ s.diagnosis.replaceAll('_', ' ') }})
            </option>
          </select>
        </label>

        <label class="field field-wide">
          <span>Option C Candidate Cell</span>
          <select v-model="form.candidate_cell_code" class="select">
            <option value="">Top Coverage Gap Cell (auto)</option>
            <option v-for="c in alts?.data.top_underserved_cells || []" :key="c.cell_code" :value="c.cell_code">
              {{ c.cell_code }} ({{ c.governorate_code }}) · CGI {{ c.coverage_gap_index }}
            </option>
          </select>
        </label>

        <div class="control-btns">
          <button class="btn" type="button" :aria-expanded="showSensitivity" @click="showSensitivity = !showSensitivity">
            {{ showSensitivity ? 'Hide Sensitivity' : 'Model Sensitivity' }}
          </button>
          <button class="btn primary" type="button" :disabled="comparing" @click="runCompare">
            {{ comparing ? 'Calculating…' : 'Compare 3 Options' }}
          </button>
        </div>
      </div>

      <div v-if="showSensitivity" class="sensitivity-grid">
        <label class="slider-field">
          <span>Option A Service-Time Cut: <b class="num">{{ form.service_time_reduction_pct }}%</b></span>
          <input v-model.number="form.service_time_reduction_pct" type="range" min="5" max="30" step="1" />
        </label>
        <label class="slider-field">
          <span>Option B Extra Gasoline Bays: <b class="num">+{{ form.extra_gasoline_servers }}</b></span>
          <input v-model.number="form.extra_gasoline_servers" type="range" min="0" max="6" step="1" />
        </label>
        <label class="slider-field">
          <span>Outside Option (AD-002): <b class="num">{{ form.outside_option_attractiveness.toFixed(2) }}</b></span>
          <input v-model.number="form.outside_option_attractiveness" type="range" min="0" max="2.5" step="0.05" />
        </label>
        <label class="slider-field">
          <span>Half-Decay (min): <b class="num">{{ form.travel_time_half_decay_minutes.toFixed(1) }}</b></span>
          <input v-model.number="form.travel_time_half_decay_minutes" type="range" min="2" max="15" step="0.5" />
        </label>
        <label class="slider-field">
          <span>Urban Congestion ×: <b class="num">{{ form.urban_congestion_multiplier.toFixed(1) }}</b></span>
          <input v-model.number="form.urban_congestion_multiplier" type="range" min="1.0" max="2.5" step="0.1" />
        </label>
        <label class="slider-field">
          <span>Huff α Exponent: <b class="num">{{ form.huff_alpha.toFixed(1) }}</b></span>
          <input v-model.number="form.huff_alpha" type="range" min="0.5" max="2.0" step="0.1" />
        </label>
      </div>
    </section>

    <!-- Loading skeleton -->
    <div v-if="comparing && !cmp" class="skeleton" style="height: 240px"></div>

    <template v-if="cmp">
      <!-- Recommendation Callout -->
      <section class="rec-banner">
        <div class="rec-copy">
          <div class="section-label" style="color: var(--brand)">Recommended Intervention · {{ cmp.data.target_station.station_code }}</div>
          <h2>{{ cmp.data.recommended_option.replaceAll('_', ' ') }}</h2>
          <p>{{ cmp.data.recommendation_reason }}</p>
        </div>
        <div class="rec-badges">
          <UiStatusBadge :variant="cmp.data.options.new_station.demand_shift.conservation_check === 'PASS' ? 'green' : 'red'">
            Conservation: {{ cmp.data.options.new_station.demand_shift.conservation_check }}
          </UiStatusBadge>
          <UiStatusBadge variant="estimate">
            Sensitivity: {{ cmp.data.options.new_station.sensitivity.decision_confidence }}
          </UiStatusBadge>
        </div>
      </section>

      <!-- 3-Option Side-by-Side Comparison -->
      <section class="option-grid">
        <article class="panel opt-card" :class="{ winner: isWinner('OPERATIONAL_FIX') }">
          <div class="opt-head">
            <h3>{{ cmp.data.options.operational_fix.label }}</h3>
            <UiStatusBadge :variant="isWinner('OPERATIONAL_FIX') ? 'brand' : 'neutral'">
              {{ isWinner('OPERATIONAL_FIX') ? 'Recommended' : 'No New Bays' }}
            </UiStatusBadge>
          </div>
          <dl class="kv">
            <dt>Peak Utilization</dt>
            <dd class="mono num">{{ cmp.data.target_station.baseline_queue.peak_utilization_pct }}% → <b>{{ cmp.data.options.operational_fix.post_queue.peak_utilization_pct }}%</b></dd>
            <dt>Peak Wait</dt>
            <dd class="mono num">{{ cmp.data.options.operational_fix.post_queue.peak_wait_min != null ? `${cmp.data.options.operational_fix.post_queue.peak_wait_min.toFixed(1)} min` : 'unstable' }}</dd>
            <dt>Service Target</dt>
            <dd>
              <UiStatusBadge :variant="cmp.data.options.operational_fix.meets_service_target ? 'green' : 'red'">
                {{ cmp.data.options.operational_fix.meets_service_target ? 'PASS (≤85% · ≤10m)' : 'FAIL (≤85% · ≤10m)' }}
              </UiStatusBadge>
            </dd>
            <dt>Unstable Hours Cut</dt>
            <dd class="mono num">{{ cmp.data.options.operational_fix.queue_relief_efficiency.unstable_hours_eliminated }}</dd>
            <dt>Relief / 100k BHD</dt>
            <dd class="mono num">{{ cmp.data.options.operational_fix.queue_relief_efficiency.util_drop_pct_per_100k_bhd ?? '—' }}% drop</dd>
            <dt>Est. CAPEX</dt>
            <dd class="mono num">{{ cmp.data.options.operational_fix.economics.capex_bhd.toLocaleString() }} BHD</dd>
            <dt>Net-New Volume</dt>
            <dd class="mono num">0 L/wk (relief only)</dd>
          </dl>
        </article>

        <article class="panel opt-card" :class="{ winner: isWinner('SITE_EXPANSION') }">
          <div class="opt-head">
            <h3>{{ cmp.data.options.site_expansion.label }}</h3>
            <UiStatusBadge :variant="isWinner('SITE_EXPANSION') ? 'brand' : 'amber'">
              {{ isWinner('SITE_EXPANSION') ? 'Recommended' : `+${cmp.data.options.site_expansion.extra_gasoline_servers} Bays · +${cmp.data.options.site_expansion.autonomy_gain_hours}h Tank` }}
            </UiStatusBadge>
          </div>
          <dl class="kv">
            <dt>Peak Utilization</dt>
            <dd class="mono num">{{ cmp.data.target_station.baseline_queue.peak_utilization_pct }}% → <b>{{ cmp.data.options.site_expansion.post_queue.peak_utilization_pct }}%</b></dd>
            <dt>Peak Wait</dt>
            <dd class="mono num">{{ cmp.data.options.site_expansion.post_queue.peak_wait_min != null ? `${cmp.data.options.site_expansion.post_queue.peak_wait_min.toFixed(1)} min` : 'unstable' }}</dd>
            <dt>Service Target</dt>
            <dd>
              <UiStatusBadge :variant="cmp.data.options.site_expansion.meets_service_target ? 'green' : 'red'">
                {{ cmp.data.options.site_expansion.meets_service_target ? 'PASS (≤85% · ≤10m)' : 'FAIL (≤85% · ≤10m)' }}
              </UiStatusBadge>
            </dd>
            <dt>Unstable Hours Cut</dt>
            <dd class="mono num">{{ cmp.data.options.site_expansion.queue_relief_efficiency.unstable_hours_eliminated }}</dd>
            <dt>Relief / 100k BHD</dt>
            <dd class="mono num">{{ cmp.data.options.site_expansion.queue_relief_efficiency.util_drop_pct_per_100k_bhd ?? '—' }}% drop</dd>
            <dt>Est. CAPEX</dt>
            <dd class="mono num">{{ cmp.data.options.site_expansion.economics.capex_bhd.toLocaleString() }} BHD</dd>
            <dt>Est. NPV</dt>
            <dd class="mono num">{{ cmp.data.options.site_expansion.economics.npv_bhd.toLocaleString() }} BHD</dd>
          </dl>
        </article>

        <article class="panel opt-card" :class="{ winner: isWinner('NEW_STATION') }">
          <div class="opt-head">
            <h3>{{ cmp.data.options.new_station.label }}</h3>
            <UiStatusBadge :variant="isWinner('NEW_STATION') ? 'brand' : 'green'">
              Snapped {{ cmp.data.options.new_station.candidate_site.road_class }}
            </UiStatusBadge>
          </div>
          <dl class="kv">
            <dt>Candidate Volume</dt>
            <dd class="mono num">{{ Math.round(cmp.data.options.new_station.demand_shift.weekly_candidate_volume_l).toLocaleString() }} L/wk</dd>
            <dt>Cannibalized</dt>
            <dd class="mono num">{{ Math.round(cmp.data.options.new_station.demand_shift.cannibalized_weekly_volume_l).toLocaleString() }} L/wk</dd>
            <dt>Net-New Captured</dt>
            <dd class="mono num"><b>{{ Math.round(cmp.data.options.new_station.demand_shift.net_new_weekly_volume_l).toLocaleString() }} L/wk</b></dd>
            <dt>NPV (Net-New)</dt>
            <dd class="mono num"><b>{{ cmp.data.options.new_station.economics.npv_bhd.toLocaleString() }} BHD</b></dd>
            <dt>Break-Even (Net-New)</dt>
            <dd class="mono num">{{ cmp.data.options.new_station.economics.break_even_weekly_liters != null ? `${Math.round(cmp.data.options.new_station.economics.break_even_weekly_liters).toLocaleString()} L/wk` : '—' }}</dd>
            <dt>Blended Margin</dt>
            <dd class="mono num">{{ cmp.data.options.new_station.economics.contribution_margin_bhd_per_l.toFixed(3) }} BHD/L</dd>
            <dt>Payback (Est.)</dt>
            <dd class="mono num">{{ cmp.data.options.new_station.economics.payback_years != null ? `${cmp.data.options.new_station.economics.payback_years} yrs` : 'N/A' }}</dd>
            <dt>Depot Δ / wk</dt>
            <dd class="mono num">+{{ Math.round(cmp.data.options.new_station.tanker_impact_estimate.net_depot_throughput_delta_l).toLocaleString() }} L</dd>
          </dl>
        </article>
      </section>

      <!-- Visual Analytics Row -->
      <section class="two-col">
        <div class="panel">
          <div class="panel-head">
            <h3>Huff Volume Reconciliation (Weekly Litres)</h3>
            <UiStatusBadge variant="neutral">AD-002</UiStatusBadge>
          </div>
          <ClientOnly>
            <div ref="huffChartEl" class="chart-box"></div>
          </ClientOnly>
          <p class="chart-note">
            Sensitivity sweep range — Net-new captured:
            <b class="mono num">{{ Math.round(cmp.data.options.new_station.sensitivity.net_new_weekly_min_l).toLocaleString() }}</b>
            to
            <b class="mono num">{{ Math.round(cmp.data.options.new_station.sensitivity.net_new_weekly_max_l).toLocaleString() }} L/wk</b>
            (Confidence: <b>{{ cmp.data.options.new_station.sensitivity.decision_confidence }}</b>).
          </p>
        </div>

        <div class="panel">
          <div class="panel-head">
            <h3>Most Affected Incumbent Stations</h3>
            <UiStatusBadge variant="amber">Cannibalization</UiStatusBadge>
          </div>
          <div class="table-scroll">
            <table class="data-table">
              <thead>
                <tr><th>Station</th><th>Weekly Δ (L)</th><th>% Shift</th></tr>
              </thead>
              <tbody>
                <tr v-for="imp in cmp.data.options.new_station.demand_shift.station_impacts" :key="imp.station_code">
                  <td><b class="mono">{{ imp.station_code }}</b> · {{ imp.name }}</td>
                  <td class="mono num" style="color: var(--amber); font-weight: 600">{{ Math.round(imp.volume_change_weekly_l).toLocaleString() }} L</td>
                  <td class="mono num">{{ imp.volume_change_pct.toFixed(1) }}%</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>
    </template>

    <!-- Low-Sales Reality Check Table -->
    <section v-if="alts" class="panel">
      <div class="panel-head wrap">
        <div>
          <h3>Low-Sales Reality Check (24 Fictional Stations)</h3>
          <p class="sub-copy">
            Low sales with low demand potential (<code class="mono">D &lt; {{ alts.meta.assumptions.station_low_demand_threshold ?? 0.4 }}</code>) are flagged <b>Do Not Invest</b> to prevent unnecessary capital spend.
          </p>
        </div>
        <div class="filter-group">
          <input v-model="searchQuery" type="search" class="input" placeholder="Search station…" aria-label="Search stations" />
          <select v-model="diagFilter" class="select" aria-label="Filter by diagnosis">
            <option value="ALL">All Diagnoses</option>
            <option value="CAPACITY_PRESSURE">Capacity Pressure</option>
            <option value="LOW_DEMAND">Low Demand</option>
            <option value="UNDER_CAPTURED">Under-Captured</option>
            <option value="INCONCLUSIVE">Inconclusive</option>
            <option value="BALANCED">Balanced</option>
          </select>
        </div>
      </div>

      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>Station</th><th>Cluster</th><th>Weekly L</th><th>D<sub>g</sub></th><th>C<sub>g</sub></th>
              <th>Peak ρ</th><th>Diagnosis</th><th>Recommended Action</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="r in filteredChecks"
              :key="r.station_code"
              class="clickable"
              :class="{ 'row-selected': r.station_code === form.station_code }"
              @click="selectTarget(r.station_code)"
            >
              <td class="mono"><b>{{ r.station_code }}</b></td>
              <td>{{ r.cluster.replaceAll('_', ' ') }}</td>
              <td class="mono num">{{ Math.round(r.weekly_liters_sold).toLocaleString() }}</td>
              <td class="mono num">{{ r.demand_index.toFixed(2) }}</td>
              <td class="mono num">{{ r.coverage_index.toFixed(2) }}</td>
              <td class="mono num">
                <span class="inline-rho">
                  <span class="rho-bar"><span class="rho-fill" :class="rhoTone(r.peak_utilization_pct)" :style="{ width: `${Math.min(100, r.peak_utilization_pct)}%` }"></span></span>
                  {{ r.peak_utilization_pct.toFixed(1) }}%
                </span>
              </td>
              <td><UiStatusBadge :variant="diagVariant(r.diagnosis)">{{ r.diagnosis.replaceAll('_', ' ') }}</UiStatusBadge></td>
              <td>{{ r.recommended_action }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import * as echarts from 'echarts'
import UiMetricTile from '~/components/ui/UiMetricTile.vue'
import UiPageHeader from '~/components/ui/UiPageHeader.vue'
import UiStateBanner from '~/components/ui/UiStateBanner.vue'
import UiStatusBadge from '~/components/ui/UiStatusBadge.vue'
import type { AdvisorAlternativesResponse, AdvisorCompareResponse } from '~/types/api'
import { attachChartResize, CHART_AXIS_LABEL, CHART_COLORS, CHART_SPLIT_LINE, CHART_TOOLTIP } from '~/utils/chartTheme'

const api = useFuelApi()
const alts = ref<AdvisorAlternativesResponse | null>(null)
const cmp = ref<AdvisorCompareResponse | null>(null)
const diagFilter = ref('ALL')
const searchQuery = ref('')
const showSensitivity = ref(false)
const comparing = ref(false)
const error = ref('')
const huffChartEl = ref<HTMLElement | null>(null)
let huffChart: echarts.ECharts | null = null
let huffRo: ResizeObserver | null = null

const form = reactive({
  station_code: 'SYN-001',
  candidate_cell_code: '',
  service_time_reduction_pct: 15,
  extra_gasoline_servers: 2,
  extra_diesel_servers: 0,
  candidate_gasoline_servers: 6,
  candidate_diesel_servers: 2,
  huff_alpha: 1.0,
  travel_time_half_decay_minutes: 5.0,
  urban_congestion_multiplier: 1.6,
  outside_option_attractiveness: 0.65,
  margin_bhd_per_l: 0.045,
  discount_rate: 0.08,
  horizon_years: 10,
})

const filteredChecks = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()
  return (alts.value?.data.reality_checks || []).filter((x) => {
    if (diagFilter.value !== 'ALL' && x.diagnosis !== diagFilter.value) return false
    if (!q) return true
    return (
      x.station_code.toLowerCase().includes(q)
      || x.name.toLowerCase().includes(q)
      || x.cluster.toLowerCase().includes(q)
    )
  })
})

function isWinner(key: string): boolean {
  return (cmp.value?.data.recommended_option || '').toUpperCase().includes(key)
}

function diagVariant(d: string): 'red' | 'amber' | 'green' | 'brand' | 'neutral' {
  if (d === 'CAPACITY_PRESSURE') return 'red'
  if (d === 'UNDER_CAPTURED') return 'amber'
  if (d === 'LOW_DEMAND') return 'brand'
  if (d === 'BALANCED') return 'green'
  return 'neutral'
}

function rhoTone(pct: number): string {
  if (pct >= 100) return 'unstable'
  if (pct > 85) return 'red'
  if (pct >= 70) return 'amber'
  return 'green'
}

function renderHuffChart() {
  if (!huffChartEl.value || !cmp.value) return
  if (!huffChart) {
    huffChart = echarts.init(huffChartEl.value)
    huffRo = attachChartResize(huffChartEl.value, huffChart)
  }
  const ds = cmp.value.data.options.new_station.demand_shift
  huffChart.setOption({
    animation: false,
    grid: { top: 20, right: 20, bottom: 32, left: 68 },
    tooltip: { trigger: 'axis', ...CHART_TOOLTIP },
    xAxis: {
      type: 'category',
      data: ['Candidate Total', 'Cannibalized', 'Net-New Captured'],
      axisLabel: CHART_AXIS_LABEL,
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
        type: 'bar',
        barWidth: 48,
        data: [
          { value: Math.round(ds.weekly_candidate_volume_l), itemStyle: { color: CHART_COLORS.brand, borderRadius: [4, 4, 0, 0] } },
          { value: Math.round(ds.cannibalized_weekly_volume_l), itemStyle: { color: CHART_COLORS.amber, borderRadius: [4, 4, 0, 0] } },
          { value: Math.round(ds.net_new_weekly_volume_l), itemStyle: { color: CHART_COLORS.green, borderRadius: [4, 4, 0, 0] } },
        ],
      },
    ],
  })
}

async function runCompare() {
  comparing.value = true
  error.value = ''
  try {
    cmp.value = await api.postAdvisorCompare({
      ...form,
      candidate_cell_code: form.candidate_cell_code || null,
    })
    await nextTick()
    renderHuffChart()
  } catch {
    error.value = 'Advisor comparison failed. Check API availability and model parameters.'
  } finally {
    comparing.value = false
  }
}

function selectTarget(code: string) {
  form.station_code = code
  runCompare()
}

async function loadInitial() {
  error.value = ''
  try {
    alts.value = await api.fetchAdvisorAlternatives()
    await runCompare()
  } catch {
    error.value = 'Could not load Expansion Advisor data from the API.'
  }
}

onMounted(loadInitial)
onBeforeUnmount(() => {
  huffRo?.disconnect()
  huffChart?.dispose()
})
</script>

<style scoped>
.kpi-grid-4 {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.controls-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.primary-controls {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) auto;
  gap: 12px;
  align-items: end;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-secondary);
}

.field .select {
  width: 100%;
}

.control-btns {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.sensitivity-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
  padding-top: 14px;
  border-top: 1px solid var(--border);
}

.slider-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 12px;
  color: var(--ink-secondary);
}

.rec-banner {
  background: var(--brand-soft);
  border: 1px solid var(--brand-border);
  border-left: 4px solid var(--brand);
  border-radius: var(--radius-lg);
  padding: 16px 20px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}

.rec-copy h2 {
  margin: 2px 0 4px;
  font-size: 19px;
  color: var(--ink);
}

.rec-copy p {
  margin: 0;
  font-size: 13px;
  color: var(--ink-secondary);
}

.rec-badges {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.option-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.opt-card.winner {
  border-color: var(--brand);
  box-shadow: 0 0 0 1px var(--brand-border), var(--shadow-sm);
}

.opt-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
  margin-bottom: 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border);
}

.opt-head h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 700;
  color: var(--ink);
}

.kv {
  display: grid;
  grid-template-columns: 132px minmax(0, 1fr);
  gap: 7px 10px;
  margin: 0;
  font-size: 12px;
}

.kv dt { color: var(--ink-muted); }
.kv dd { margin: 0; color: var(--ink); }

.two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.panel-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 12px;
}

.panel-head.wrap { flex-wrap: wrap; }

.panel-head h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 700;
  color: var(--ink);
}

.sub-copy {
  margin: 3px 0 0;
  font-size: 12px;
  color: var(--ink-muted);
}

.filter-group {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.chart-box {
  width: 100%;
  height: 230px;
}

.chart-note {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--ink-muted);
}

.inline-rho {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.rho-bar {
  width: 44px;
  height: 5px;
  border-radius: 99px;
  background: var(--surface-muted);
  overflow: hidden;
  display: inline-block;
}

.rho-fill { display: block; height: 100%; }
.rho-fill.green { background: var(--green-dot); }
.rho-fill.amber { background: var(--amber-dot); }
.rho-fill.red { background: var(--red-dot); }
.rho-fill.unstable { background: var(--unstable-dot); }

.row-selected td {
  background: var(--brand-soft) !important;
}

@media (max-width: 1120px) {
  .primary-controls,
  .option-grid,
  .sensitivity-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 960px) {
  .kpi-grid-4,
  .two-col {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .kpi-grid-4,
  .two-col {
    grid-template-columns: 1fr;
  }
}
</style>
