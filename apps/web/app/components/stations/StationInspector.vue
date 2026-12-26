<template>
  <div class="inspector-body">
    <UiStateBanner
      v-if="!feature"
      variant="empty"
      title="Select a station"
      message="Click any station marker on the Bahrain map or switch to the Stations tab to inspect M/M/c queue estimates."
    />

    <div v-else class="content">
      <!-- Header -->
      <div class="head">
        <div class="head-copy">
          <div class="code-line">
            <span class="mono code">{{ feature.properties.station_code }}</span>
            <UiStatusBadge variant="neutral">{{ feature.properties.cluster.replaceAll('_', ' ') }}</UiStatusBadge>
          </div>
          <h2>{{ feature.properties.name }}</h2>
          <div class="sub">
            {{ feature.properties.governorate_code || 'BAHRAIN' }} ·
            Snapped to {{ feature.properties.snapped_road_class || 'road' }}
            <span v-if="feature.properties.snapped_road_name">({{ feature.properties.snapped_road_name }})</span>
            <span v-if="feature.properties.snap_offset_m != null"> · {{ feature.properties.snap_offset_m.toFixed(1) }} m offset</span>
          </div>
        </div>
        <NuxtLink :to="`/stations/${feature.properties.station_code}`" class="btn sm">Full view</NuxtLink>
      </div>

      <!-- Unstable alert -->
      <UiStateBanner
        v-if="feature.properties.queue_state === 'UNSTABLE'"
        variant="error"
        title="UNSTABLE QUEUE (ρ ≥ 100%)"
        :message="`Arrival rate exceeds effective capacity on ${feature.properties.limiting_pool_code}. Steady-state M/M/c wait is undefined (null), not zero.`"
      />

      <!-- Service Pools -->
      <div class="pool-list">
        <div v-for="pool in feature.properties.pool_metrics" :key="pool.pool_code" class="pool-card">
          <div class="pool-head">
            <div>
              <strong>{{ pool.pool_code }}</strong>
              <small>{{ pool.fuel_grades.join(' + ') }} · {{ pool.pool_type === 'SHARED_MULTI_GRADE' ? 'Shared pool (AD-006)' : 'Dedicated pool' }}</small>
            </div>
            <UiStatusBadge :variant="poolBadgeVariant(pool.queue_state, pool.status)">
              {{ pool.queue_state === 'UNSTABLE' ? 'UNSTABLE' : pool.status }}
            </UiStatusBadge>
          </div>

          <div class="util-bar-wrap">
            <div class="util-track">
              <div
                class="util-fill"
                :class="poolBadgeVariant(pool.queue_state, pool.status)"
                :style="{ width: `${Math.min(100, pool.utilization_pct ?? 0)}%` }"
              ></div>
            </div>
            <span class="mono num util-pct">{{ pool.utilization_pct != null ? `${pool.utilization_pct.toFixed(1)}%` : '—' }}</span>
          </div>

          <div class="pool-stats mono num">
            <div><span>Wait Wq</span><b>{{ pool.queue_state === 'UNSTABLE' ? 'null' : pool.wait_time_minutes != null ? `${pool.wait_time_minutes.toFixed(2)}m` : '—' }}</b></div>
            <div><span>λ / hr</span><b>{{ pool.arrival_rate_vehicles_per_hour.toFixed(1) }}</b></div>
            <div><span>c × μ</span><b>{{ pool.service_capacity_vehicles_per_hour.toFixed(1) }}</b></div>
          </div>

          <div class="pool-foot">
            c={{ pool.effective_servers }} bays · mean svc {{ pool.mean_service_minutes.toFixed(1) }}m ·
            P(wait)={{ pool.probability_wait != null ? `${(pool.probability_wait * 100).toFixed(1)}%` : 'N/A' }}
          </div>
        </div>
      </div>

      <!-- 24h Curve -->
      <div class="section">
        <div class="section-head">
          <span>24h {{ dayType }} curve</span>
          <UiStatusBadge variant="estimate">ESTIMATE</UiStatusBadge>
        </div>
        <div v-if="loadingDetail" class="skeleton" style="height: 158px"></div>
        <UiStateBanner
          v-else-if="detailError"
          variant="warning"
          title="Detail load failed"
          :message="detailError"
          action-label="Retry"
          @action="reload"
        />
        <ChartsHourlyProfileChart v-else-if="profileSeries.length" :series="profileSeries" :active-hour="hour" />
      </div>

      <!-- Tank levels -->
      <div v-if="inventory && inventory.data.grades.length" class="section">
        <div class="section-head">
          <span>Latest synthetic tank levels</span>
          <span class="sub-time">{{ inventory.data.as_of?.slice(0, 16).replace('T', ' ') }}</span>
        </div>
        <div class="tanks">
          <div v-for="g in inventory.data.grades" :key="g.grade" class="tank-row">
            <div class="tank-meta">
              <strong>{{ g.grade }}</strong>
              <span class="mono num">{{ Math.round(g.stock_close_l).toLocaleString() }} / {{ Math.round(g.tank_capacity_l).toLocaleString() }} L ({{ g.fill_pct.toFixed(0) }}%)</span>
            </div>
            <div class="bar-bg">
              <div class="bar-fill" :class="g.fill_pct < 25 ? 'low' : 'ok'" :style="{ width: `${Math.min(100, g.fill_pct)}%` }"></div>
            </div>
          </div>
        </div>
      </div>

      <!-- Calculation trace -->
      <details class="trace">
        <summary>How this estimate was calculated</summary>
        <ul>
          <li>Model: <code class="mono">M/M/c (Erlang-C) · queue-1.0.0</code></li>
          <li>Arrival rate λ uses the 90-day synthetic {{ dayType }} cohort mean at {{ String(hour).padStart(2, '0') }}:00 Asia/Bahrain.</li>
          <li>91 and 95 share the physical <code class="mono">GASOLINE_SHARED</code> server pool; Diesel uses <code class="mono">DIESEL_DEDICATED</code>.</li>
          <li>Fictional station snapped to real OSM road geometry (confidence {{ feature.properties.snap_confidence?.toFixed(2) ?? '—' }}).</li>
        </ul>
      </details>
    </div>
  </div>
</template>

<script setup lang="ts">
import UiStateBanner from '~/components/ui/UiStateBanner.vue'
import UiStatusBadge from '~/components/ui/UiStatusBadge.vue'
import type {
  StationInventoryResponse,
  StationLoadFeature,
  StationProfileResponse,
} from '~/types/api'

const props = defineProps<{
  feature: StationLoadFeature | null
  hour: number
  dayType: 'weekday' | 'weekend'
  fuelGrade: string
}>()

const api = useFuelApi()
const profile = ref<StationProfileResponse | null>(null)
const inventory = ref<StationInventoryResponse | null>(null)
const loadingDetail = ref(false)
const detailError = ref('')

const profileSeries = computed(() => {
  if (!profile.value) return []
  return props.dayType === 'weekend' ? profile.value.data.weekend : profile.value.data.weekday
})

function poolBadgeVariant(queueState: string, status: string): 'unstable' | 'red' | 'amber' | 'green' | 'neutral' {
  if (queueState === 'UNSTABLE') return 'unstable'
  if (status === 'RED') return 'red'
  if (status === 'AMBER') return 'amber'
  if (status === 'GREEN') return 'green'
  return 'neutral'
}

async function loadDetails(code: string) {
  loadingDetail.value = true
  detailError.value = ''
  try {
    const [prof, inv] = await Promise.all([
      api.fetchStationProfile(code, props.fuelGrade),
      api.fetchStationInventory(code, 48),
    ])
    profile.value = prof
    inventory.value = inv
  } catch {
    profile.value = null
    inventory.value = null
    detailError.value = `Could not load hourly profile for ${code}.`
  } finally {
    loadingDetail.value = false
  }
}

function reload() {
  const code = props.feature?.properties.station_code
  if (code) loadDetails(code)
}

watch(
  [() => props.feature?.properties.station_code, () => props.fuelGrade],
  async ([code]) => {
    if (!code) {
      profile.value = null
      inventory.value = null
      return
    }
    await loadDetails(code)
  },
  { immediate: true },
)
</script>

<style scoped>
.inspector-body {
  padding: 14px 16px 20px;
}

.content {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 10px;
}

.head-copy {
  min-width: 0;
}

.code-line {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.code {
  font-size: 11px;
  color: var(--brand);
  font-weight: 700;
}

h2 {
  margin: 4px 0 2px;
  font-size: 17px;
  font-weight: 700;
  color: var(--ink);
  line-height: 1.25;
}

.sub {
  font-size: 11.5px;
  color: var(--ink-muted);
  line-height: 1.35;
}

.pool-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.pool-card {
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 10px 12px;
}

.pool-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
}

.pool-head strong {
  display: block;
  font-size: 12px;
  color: var(--ink);
}

.pool-head small {
  color: var(--ink-muted);
  font-size: 11px;
}

.util-bar-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
}

.util-track {
  flex: 1;
  height: 7px;
  background: var(--surface-muted);
  border-radius: 99px;
  overflow: hidden;
}

.util-fill {
  height: 100%;
  border-radius: 99px;
}
.util-fill.green { background: var(--green-dot); }
.util-fill.amber { background: var(--amber-dot); }
.util-fill.red { background: var(--red-dot); }
.util-fill.unstable { background: var(--unstable-dot); }
.util-fill.neutral { background: #94a3b8; }

.util-pct {
  font-size: 12px;
  font-weight: 700;
  color: var(--ink);
  min-width: 48px;
  text-align: right;
}

.pool-stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--border);
}

.pool-stats span {
  display: block;
  font-size: 10.5px;
  color: var(--ink-muted);
}

.pool-stats b {
  font-size: 12px;
  color: var(--ink);
}

.pool-foot {
  margin-top: 6px;
  font-size: 11px;
  color: var(--ink-muted);
}

.section {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11px;
  font-weight: 700;
  color: var(--ink-muted);
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.sub-time {
  font-size: 11px;
  font-weight: 500;
  text-transform: none;
  letter-spacing: 0;
  color: var(--ink-muted);
}

.tanks {
  display: flex;
  flex-direction: column;
  gap: 8px;
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 10px 12px;
}

.tank-meta {
  display: flex;
  justify-content: space-between;
  font-size: 11.5px;
  color: var(--ink-secondary);
  margin-bottom: 4px;
}

.bar-bg {
  height: 7px;
  border-radius: 99px;
  background: var(--surface-muted);
  overflow: hidden;
}

.bar-fill {
  height: 100%;
  border-radius: 99px;
}
.bar-fill.ok { background: var(--brand); }
.bar-fill.low { background: var(--red-dot); }

.trace {
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 10px 12px;
  font-size: 12px;
  color: var(--ink-secondary);
}

.trace summary {
  cursor: pointer;
  font-weight: 600;
  color: var(--ink);
}

.trace ul {
  margin: 8px 0 0;
  padding-left: 16px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  line-height: 1.45;
  font-size: 11.5px;
}
</style>
