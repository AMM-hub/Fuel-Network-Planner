<template>
  <div class="overview-workspace">
    <!-- Compact Operations Summary & Controls Strip -->
    <div class="ops-bar">
      <div class="ops-kpis" aria-label="Network load summary">
        <div class="mini-kpi">
          <span class="mk-label">Stations</span>
          <strong class="num">{{ loadResp?.summary.station_count ?? '—' }}</strong>
        </div>
        <div class="mini-kpi green">
          <span class="mk-label">Green</span>
          <strong class="num">{{ loadResp?.summary.green_count ?? '—' }}</strong>
        </div>
        <div class="mini-kpi amber">
          <span class="mk-label">Amber</span>
          <strong class="num">{{ loadResp?.summary.amber_count ?? '—' }}</strong>
        </div>
        <div class="mini-kpi red">
          <span class="mk-label">Red</span>
          <strong class="num">{{ loadResp?.summary.red_count ?? '—' }}</strong>
        </div>
        <div class="mini-kpi unstable" :class="{ hot: (loadResp?.summary.unstable_count ?? 0) > 0 }">
          <span class="mk-label">Unstable</span>
          <strong class="num">{{ loadResp?.summary.unstable_count ?? '—' }}</strong>
        </div>
        <div class="mini-kpi">
          <span class="mk-label">Avg Util</span>
          <strong class="num">{{ avgUtilPct }}</strong>
        </div>
      </div>

      <div class="ops-controls">
        <div class="seg" role="group" aria-label="Day type cohort">
          <button
            type="button"
            class="seg-btn"
            :class="{ active: dayType === 'weekday' }"
            @click="dayType = 'weekday'"
          >
            Weekday
          </button>
          <button
            type="button"
            class="seg-btn"
            :class="{ active: dayType === 'weekend' }"
            @click="dayType = 'weekend'"
          >
            Weekend
          </button>
        </div>

        <select v-model="fuelGrade" class="select ops-select" aria-label="Fuel grade filter">
          <option value="ALL">All Grades (Limiting Pool)</option>
          <option value="91">Gasoline 91 (Shared)</option>
          <option value="95">Gasoline 95 (Shared)</option>
          <option value="DIESEL">Diesel (Dedicated)</option>
        </select>

        <button
          type="button"
          class="btn sm"
          :class="{ active: showCoverage }"
          @click="toggleCoverage"
        >
          {{ showCoverage ? 'Hide Coverage Gap' : 'Coverage Gap Layer' }}
        </button>
      </div>
    </div>

    <div v-if="error" class="error-strip">
      <UiStateBanner
        variant="error"
        title="Network data unavailable"
        :message="error"
        action-label="Retry"
        @action="initAll"
      />
    </div>

    <!-- Main Geographic Workspace + Contextual Right Panel -->
    <div class="workspace-split">
      <div class="map-pane">
        <ClientOnly>
          <MapNetworkMap
            :governorates="governorates"
            :roads="roads"
            :coverage="coverage"
            :show-coverage="showCoverage"
            :features="features"
            :selected-station-code="selectedCode"
            @select="onSelectFromMap"
          >
            <template #bottom>
              <MapTimeScrubber
                v-model:hour="hour"
                :day-type="dayType"
              />
            </template>
          </MapNetworkMap>
        </ClientOnly>
      </div>

      <aside class="right-panel" aria-label="Station inspector and directory">
        <div class="panel-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            class="tab-btn"
            :class="{ active: activeTab === 'inspector' }"
            :aria-selected="activeTab === 'inspector'"
            @click="activeTab = 'inspector'"
          >
            Inspector
            <span v-if="selectedCode" class="mono tab-code">{{ selectedCode }}</span>
          </button>
          <button
            type="button"
            role="tab"
            class="tab-btn"
            :class="{ active: activeTab === 'stations' }"
            :aria-selected="activeTab === 'stations'"
            @click="activeTab = 'stations'"
          >
            Stations ({{ features.length }})
          </button>
        </div>

        <div class="tab-content">
          <template v-if="activeTab === 'inspector'">
            <div v-if="features.length" class="quick-switch">
              <label for="station-quick-select" class="sr-only">Quick switch station</label>
              <select
                id="station-quick-select"
                class="select"
                :value="selectedCode || ''"
                @change="onQuickSelect"
              >
                <option v-for="f in sortedFeatures" :key="f.properties.station_code" :value="f.properties.station_code">
                  {{ f.properties.station_code }} — {{ f.properties.name }} ({{ f.properties.utilization_pct?.toFixed(0) ?? '—' }}%)
                </option>
              </select>
            </div>
            <StationsStationInspector
              :feature="selectedFeature"
              :hour="hour"
              :day-type="dayType"
              :fuel-grade="fuelGrade"
            />
          </template>

          <template v-else>
            <div class="list-toolbar">
              <input
                v-model="stationSearch"
                type="search"
                class="input"
                placeholder="Search code, name, or zone…"
                aria-label="Search stations"
              />
              <select v-model="statusFilter" class="select" aria-label="Filter by status">
                <option value="ALL">All Statuses</option>
                <option value="UNSTABLE">Unstable (≥100%)</option>
                <option value="RED">Red (&gt;85%)</option>
                <option value="AMBER">Amber (70–85%)</option>
                <option value="GREEN">Green (&lt;70%)</option>
              </select>
            </div>
            <div class="station-list">
              <button
                v-for="f in filteredStations"
                :key="f.properties.station_code"
                type="button"
                class="station-row"
                :class="{ selected: f.properties.station_code === selectedCode }"
                @click="selectStation(f.properties.station_code)"
              >
                <div class="sr-top">
                  <span class="mono sr-code">{{ f.properties.station_code }}</span>
                  <UiStatusBadge :variant="rowBadgeVariant(f.properties.queue_state, f.properties.status)">
                    {{ f.properties.queue_state === 'UNSTABLE' ? 'UNSTABLE' : f.properties.status }}
                  </UiStatusBadge>
                </div>
                <div class="sr-name">{{ f.properties.name }}</div>
                <div class="sr-meta">
                  <span>{{ f.properties.cluster.replaceAll('_', ' ') }}</span>
                  <span class="mono num"><b>{{ f.properties.utilization_pct != null ? `${f.properties.utilization_pct.toFixed(1)}%` : '—' }}</b></span>
                </div>
                <div class="sr-bar">
                  <div
                    class="sr-bar-fill"
                    :class="rowBadgeVariant(f.properties.queue_state, f.properties.status)"
                    :style="{ width: `${Math.min(100, f.properties.utilization_pct ?? 0)}%` }"
                  ></div>
                </div>
              </button>
              <div v-if="!filteredStations.length" class="list-empty">
                No stations match your search filter.
              </div>
            </div>
          </template>
        </div>
      </aside>
    </div>
  </div>
</template>

<script setup lang="ts">
import UiStateBanner from '~/components/ui/UiStateBanner.vue'
import UiStatusBadge from '~/components/ui/UiStatusBadge.vue'
import type { CoverageResponse, GeoJSONFeatureCollection, NetworkLoadResponse } from '~/types/api'

const api = useFuelApi()
const hour = ref(8)
const dayType = ref<'weekday' | 'weekend'>('weekday')
const fuelGrade = ref('ALL')
const selectedCode = ref<string | null>('SYN-001')
const activeTab = ref<'inspector' | 'stations'>('inspector')
const stationSearch = ref('')
const statusFilter = ref('ALL')

const governorates = ref<GeoJSONFeatureCollection | null>(null)
const roads = ref<GeoJSONFeatureCollection | null>(null)
const coverage = ref<CoverageResponse | null>(null)
const showCoverage = ref(false)
const loadResp = ref<NetworkLoadResponse | null>(null)
const error = ref('')

const features = computed(() => loadResp.value?.features || [])

const sortedFeatures = computed(() =>
  [...features.value].sort((a, b) => (b.properties.utilization_pct ?? -1) - (a.properties.utilization_pct ?? -1)),
)

const filteredStations = computed(() => {
  const q = stationSearch.value.trim().toLowerCase()
  return sortedFeatures.value.filter((f) => {
    const p = f.properties
    if (statusFilter.value === 'UNSTABLE' && p.queue_state !== 'UNSTABLE') return false
    if (statusFilter.value !== 'ALL' && statusFilter.value !== 'UNSTABLE' && p.status !== statusFilter.value) return false
    if (!q) return true
    return (
      p.station_code.toLowerCase().includes(q)
      || p.name.toLowerCase().includes(q)
      || p.cluster.toLowerCase().includes(q)
    )
  })
})

const selectedFeature = computed(
  () => features.value.find((f) => f.properties.station_code === selectedCode.value) || null,
)

const avgUtilPct = computed(() => {
  const vals = features.value
    .map((f) => f.properties.utilization_pct)
    .filter((v): v is number => v != null)
  if (!vals.length) return '—'
  const mean = vals.reduce((a, b) => a + b, 0) / vals.length
  return `${mean.toFixed(0)}%`
})

function rowBadgeVariant(queueState: string, status: string): 'unstable' | 'red' | 'amber' | 'green' | 'neutral' {
  if (queueState === 'UNSTABLE') return 'unstable'
  if (status === 'RED') return 'red'
  if (status === 'AMBER') return 'amber'
  if (status === 'GREEN') return 'green'
  return 'neutral'
}

function selectStation(code: string) {
  selectedCode.value = code
  activeTab.value = 'inspector'
}

function onSelectFromMap(code: string) {
  selectedCode.value = code
  activeTab.value = 'inspector'
}

function onQuickSelect(e: Event) {
  const code = (e.target as HTMLSelectElement).value
  if (code) selectedCode.value = code
}

async function toggleCoverage() {
  showCoverage.value = !showCoverage.value
  if (showCoverage.value && !coverage.value) {
    try {
      coverage.value = await api.fetchCoverage()
    } catch {
      error.value = 'Could not load Coverage Gap hex layer from the API.'
      showCoverage.value = false
    }
  }
}

async function refreshLoad() {
  try {
    error.value = ''
    const res = await api.fetchNetworkLoad({
      hour: hour.value,
      dayType: dayType.value,
      fuelGrade: fuelGrade.value,
    })
    if (res) {
      loadResp.value = res
      if (selectedCode.value && !res.features.some((f) => f.properties.station_code === selectedCode.value)) {
        selectedCode.value = res.features[0]?.properties.station_code || null
      }
    }
  } catch {
    error.value = 'Could not reach /api/v1/network/load. Confirm the API service is healthy and seeded.'
  }
}

async function initAll() {
  error.value = ''
  try {
    const [govs, rds] = await Promise.all([api.fetchGovernorates(), api.fetchRoads()])
    governorates.value = govs
    roads.value = rds
  } catch {
    error.value = 'Could not load Bahrain governorates or OSM road layers from the API.'
  }
  await refreshLoad()
}

onMounted(initAll)
watch([hour, dayType, fuelGrade], refreshLoad)
</script>

<style scoped>
.overview-workspace {
  display: flex;
  flex-direction: column;
  height: calc(100vh - var(--topbar-h));
  min-height: 580px;
  min-width: 0;
  overflow: hidden;
}

.ops-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 9px 16px;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  flex-shrink: 0;
}

.ops-kpis {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.mini-kpi {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  padding: 4px 10px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  font-size: 12px;
}

.mk-label {
  font-size: 11px;
  color: var(--ink-muted);
  font-weight: 500;
}

.mini-kpi strong {
  font-size: 13px;
  font-weight: 700;
  color: var(--ink);
}
.mini-kpi.green strong { color: var(--green); }
.mini-kpi.amber strong { color: var(--amber); }
.mini-kpi.red strong { color: var(--red); }
.mini-kpi.unstable.hot {
  background: var(--unstable-soft);
  border-color: var(--unstable-border);
}
.mini-kpi.unstable.hot strong { color: var(--unstable); }

.ops-controls {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.ops-select {
  min-height: 30px;
  padding: 4px 8px;
}

.seg {
  display: inline-flex;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-md);
  overflow: hidden;
  background: var(--surface);
}

.seg-btn {
  border: 0;
  background: transparent;
  color: var(--ink-subtle);
  font-size: 12px;
  font-weight: 600;
  padding: 5px 10px;
  cursor: pointer;
}

.seg-btn.active {
  background: var(--brand-soft);
  color: var(--brand);
}

.error-strip {
  padding: 8px 16px;
  background: var(--bg);
  border-bottom: 1px solid var(--border);
  flex-shrink: 0;
}

.workspace-split {
  flex: 1;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 390px;
  min-height: 0;
  overflow: hidden;
}

.map-pane {
  position: relative;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

.right-panel {
  display: flex;
  flex-direction: column;
  background: var(--surface);
  border-left: 1px solid var(--border);
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

.panel-tabs {
  display: grid;
  grid-template-columns: 1fr 1fr;
  border-bottom: 1px solid var(--border);
  background: var(--surface-subtle);
  flex-shrink: 0;
}

.tab-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 11px 10px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--ink-muted);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.tab-btn.active {
  color: var(--brand);
  border-bottom-color: var(--brand);
  background: var(--surface);
}

.tab-code {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--brand-soft);
  color: var(--brand);
}

.tab-content {
  flex: 1;
  overflow-y: auto;
  min-height: 0;
}

.quick-switch {
  padding: 10px 16px 0;
}

.quick-switch .select {
  width: 100%;
}

.list-toolbar {
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  border-bottom: 1px solid var(--border);
  background: var(--surface);
  position: sticky;
  top: 0;
  z-index: 2;
}

.list-toolbar .input,
.list-toolbar .select {
  width: 100%;
}

.station-list {
  display: flex;
  flex-direction: column;
}

.station-row {
  text-align: left;
  width: 100%;
  border: 0;
  border-bottom: 1px solid var(--border);
  background: var(--surface);
  padding: 11px 14px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.station-row:hover {
  background: var(--surface-hover);
}

.station-row.selected {
  background: var(--brand-soft);
  border-left: 3px solid var(--brand);
  padding-left: 11px;
}

.sr-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.sr-code {
  font-size: 11.5px;
  font-weight: 700;
  color: var(--brand);
}

.sr-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
}

.sr-meta {
  display: flex;
  justify-content: space-between;
  font-size: 11px;
  color: var(--ink-muted);
}

.sr-bar {
  height: 4px;
  background: var(--surface-muted);
  border-radius: 99px;
  overflow: hidden;
  margin-top: 3px;
}

.sr-bar-fill {
  height: 100%;
  border-radius: 99px;
}
.sr-bar-fill.green { background: var(--green-dot); }
.sr-bar-fill.amber { background: var(--amber-dot); }
.sr-bar-fill.red { background: var(--red-dot); }
.sr-bar-fill.unstable { background: var(--unstable-dot); }
.sr-bar-fill.neutral { background: #94a3b8; }

.list-empty {
  padding: 24px 16px;
  text-align: center;
  color: var(--ink-muted);
  font-size: 12px;
}

@media (max-width: 1180px) {
  .overview-workspace {
    height: auto;
    overflow: visible;
  }
  .workspace-split {
    grid-template-columns: 1fr;
    overflow: visible;
  }
  .map-pane {
    height: 500px;
  }
  .right-panel {
    border-left: 0;
    border-top: 1px solid var(--border);
  }
  .tab-content {
    overflow: visible;
  }
}

@media (max-width: 640px) {
  .map-pane {
    height: 440px;
  }
  .ops-bar {
    padding: 8px 12px;
  }
  .ops-controls {
    width: 100%;
  }
  .ops-select {
    flex: 1 1 150px;
  }
}
</style>
