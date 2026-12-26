<template>
  <div class="view-container">
    <div class="top-row">
      <NuxtLink to="/" class="btn sm">← Back to Network Overview</NuxtLink>
      <div class="seg" role="group" aria-label="Day type cohort">
        <button type="button" class="seg-btn" :class="{ active: dayType === 'weekday' }" @click="dayType = 'weekday'">Weekday</button>
        <button type="button" class="seg-btn" :class="{ active: dayType === 'weekend' }" @click="dayType = 'weekend'">Weekend</button>
      </div>
    </div>

    <UiStateBanner
      v-if="error"
      variant="error"
      title="Station diagnostics unavailable"
      :message="error"
      action-label="Retry"
      @action="loadStation"
    />

    <div v-else-if="!detail" class="skeleton-stack" aria-busy="true">
      <div class="skeleton" style="height: 110px"></div>
      <div class="skeleton" style="height: 240px"></div>
    </div>

    <template v-else>
      <UiPageHeader
        :eyebrow="`${detail.data.station_code} · ${detail.data.cluster.replaceAll('_', ' ')}`"
        :title="detail.data.name"
        :description="`Governorate: ${detail.data.governorate_code || '—'} · Snapped OSM road: ${detail.data.snapped_road_class || '—'}${detail.data.snapped_road_name ? ` (${detail.data.snapped_road_name})` : ''} · Offset: ${detail.data.snap_offset_m?.toFixed(1) ?? '—'} m · Confidence: ${detail.data.snap_confidence?.toFixed(2) ?? '—'}`"
      >
        <template #actions>
          <UiStatusBadge variant="estimate" dot>ESTIMATE · SYNTHETIC STATION</UiStatusBadge>
        </template>
      </UiPageHeader>

      <div class="two-col">
        <section class="panel">
          <h3>Service Pools (AD-006)</h3>
          <div v-for="p in detail.data.service_pools" :key="p.pool_code" class="pool-row">
            <div>
              <div class="pool-title">
                <strong>{{ p.pool_code }}</strong>
                <UiStatusBadge variant="neutral">{{ p.pool_type }}</UiStatusBadge>
              </div>
              <p class="pool-desc">{{ p.allocation_assumption }}</p>
            </div>
            <div class="mono num pool-meta">
              <div><b>{{ p.effective_servers }}</b> bays</div>
              <div>{{ p.mean_service_minutes }} min mean</div>
              <div>{{ p.fuel_grades.join(', ') }}</div>
            </div>
          </div>
        </section>

        <section class="panel">
          <h3>Tank Assets</h3>
          <div class="table-scroll">
            <table class="data-table">
              <thead>
                <tr><th>Grade</th><th>Pool</th><th>Capacity</th><th>Safe Fill</th><th>Safety Stock</th></tr>
              </thead>
              <tbody>
                <tr v-for="a in detail.data.grade_assets" :key="a.grade">
                  <td class="mono"><b>{{ a.grade }}</b></td>
                  <td>{{ a.pool_code }}</td>
                  <td class="mono num">{{ a.tank_capacity_l.toLocaleString() }} L</td>
                  <td class="mono num">{{ a.safe_fill_capacity_l.toLocaleString() }} L</td>
                  <td class="mono num">{{ a.safety_stock_l.toLocaleString() }} L</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <section v-if="profileSeries.length" class="panel">
        <h3>24-Hour {{ dayType }} Queue Profile</h3>
        <ChartsHourlyProfileChart :series="profileSeries" :active-hour="8" />
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import UiPageHeader from '~/components/ui/UiPageHeader.vue'
import UiStateBanner from '~/components/ui/UiStateBanner.vue'
import UiStatusBadge from '~/components/ui/UiStatusBadge.vue'
import type { StationDetailResponse, StationProfileResponse } from '~/types/api'

const route = useRoute()
const api = useFuelApi()
const dayType = ref<'weekday' | 'weekend'>('weekday')
const detail = ref<StationDetailResponse | null>(null)
const profile = ref<StationProfileResponse | null>(null)
const error = ref('')

const profileSeries = computed(() => {
  if (!profile.value) return []
  return dayType.value === 'weekend' ? profile.value.data.weekend : profile.value.data.weekday
})

async function loadStation() {
  const id = String(route.params.id)
  error.value = ''
  try {
    const [d, p] = await Promise.all([
      api.fetchStationDetail(id),
      api.fetchStationProfile(id),
    ])
    detail.value = d
    profile.value = p
  } catch {
    error.value = `Could not load station '${id}'. Confirm the station code and API service.`
  }
}

onMounted(loadStation)
</script>

<style scoped>
.top-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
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
  padding: 5px 12px;
  cursor: pointer;
}

.seg-btn.active {
  background: var(--brand-soft);
  color: var(--brand);
}

.skeleton-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

h3 {
  margin: 0 0 12px;
  font-size: 14px;
  font-weight: 700;
  color: var(--ink);
}

.pool-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 0;
  border-top: 1px solid var(--border);
}

.pool-row:first-of-type {
  border-top: 0;
  padding-top: 0;
}

.pool-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  color: var(--ink);
}

.pool-desc {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--ink-muted);
}

.pool-meta {
  text-align: right;
  font-size: 12px;
  color: var(--ink-secondary);
  white-space: nowrap;
}

@media (max-width: 900px) {
  .two-col { grid-template-columns: 1fr; }
}
</style>
