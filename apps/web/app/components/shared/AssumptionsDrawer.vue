<template>
  <Teleport to="body">
    <div v-if="open" class="backdrop" @click.self="$emit('close')">
      <aside class="drawer" role="dialog" aria-modal="true" aria-label="Model assumptions and provenance">
        <div class="drawer-head">
          <div>
            <div class="section-label">Transparency &amp; Provenance</div>
            <h2>Model Assumptions</h2>
          </div>
          <button ref="closeBtn" class="btn sm" type="button" @click="$emit('close')">Close</button>
        </div>

        <div class="drawer-body">
          <div v-if="loading" class="skeleton-stack" aria-busy="true">
            <div class="skeleton" style="height: 92px"></div>
            <div class="skeleton" style="height: 140px"></div>
            <div class="skeleton" style="height: 110px"></div>
          </div>

          <UiStateBanner
            v-else-if="error"
            variant="error"
            title="Unable to load provenance metadata"
            :message="error"
            action-label="Retry"
            @action="loadMetadata"
          />

          <template v-else-if="metadata">
            <section class="drawer-section">
              <h3>Estimate Classification</h3>
              <p>
                Every station name, coordinate, arrival rate, sales volume, tank stock, and tanker record
                in this application is <strong>100% synthetic</strong>. Real fuel-station POIs are excluded.
              </p>
              <dl class="kv">
                <dt>Model Version</dt>
                <dd class="mono">{{ metadata.meta.model_version }}</dd>
                <dt>Scenario ID</dt>
                <dd class="mono">{{ metadata.meta.scenario_id || '—' }}</dd>
                <dt>Timezone</dt>
                <dd class="mono">{{ metadata.meta.timezone }}</dd>
                <dt>Baseline Flag</dt>
                <dd><UiStatusBadge variant="estimate">{{ metadata.meta.baseline }}</UiStatusBadge></dd>
              </dl>
            </section>

            <section class="drawer-section">
              <h3>Queueing Model (M/M/c Erlang-C · AD-006)</h3>
              <ul class="list">
                <li><strong>Shared Gasoline Pool:</strong> Grades 91 and 95 share one physical pump-bay server pool (FCFS). Bay counts are never duplicated across grades.</li>
                <li><strong>Dedicated Diesel Pool:</strong> Diesel bays are evaluated as an independent M/M/c server pool.</li>
                <li><strong>Hourly Cohort Arrivals:</strong> Arrival rate λ is averaged across 90 synthetic days for the selected local hour and Bahrain weekday/weekend cohort (Fri/Sat weekend).</li>
                <li><strong>Unstable Queues (ρ ≥ 1.0):</strong> Steady-state wait diverges; the API returns <code class="mono">queue_state: "UNSTABLE"</code> and <code class="mono">wait_time_minutes: null</code>.</li>
                <li><strong>Utilization Bands:</strong> Green &lt; 70% · Amber 70%–85% · Red &gt; 85%.</li>
              </ul>
            </section>

            <section v-if="metadata.meta.provenance.scenario" class="drawer-section">
              <h3>Generator Reproducibility</h3>
              <dl class="kv">
                <dt>Seed</dt>
                <dd class="mono num">{{ metadata.meta.provenance.scenario.seed }}</dd>
                <dt>Generator</dt>
                <dd class="mono">{{ metadata.meta.provenance.scenario.generator_version }}</dd>
                <dt>Stations</dt>
                <dd class="mono num">{{ metadata.meta.provenance.scenario.station_count }}</dd>
                <dt>Hourly Rows</dt>
                <dd class="mono num">{{ metadata.meta.provenance.scenario.hourly_grade_rows.toLocaleString() }}</dd>
                <dt>Config Hash</dt>
                <dd class="mono hash">{{ metadata.meta.provenance.scenario.config_hash }}</dd>
                <dt>Dataset Hash</dt>
                <dd class="mono hash">{{ metadata.meta.provenance.scenario.dataset_hash }}</dd>
              </dl>
            </section>

            <section class="drawer-section">
              <h3>In-Memory Road Graph (AD-005)</h3>
              <dl class="kv">
                <dt>Engine</dt>
                <dd class="mono">{{ metadata.data.road_graph.engine || 'scipy.sparse.csgraph.dijkstra' }}</dd>
                <dt>Status</dt>
                <dd>{{ metadata.data.road_graph.loaded ? 'Loaded in API memory' : 'Not loaded' }}</dd>
                <dt>Nodes / Edges</dt>
                <dd class="mono num">
                  {{ metadata.data.road_graph.node_count?.toLocaleString() || 0 }} /
                  {{ metadata.data.road_graph.directed_edge_count?.toLocaleString() || 0 }}
                </dd>
                <dt>Load Time</dt>
                <dd class="mono num">{{ metadata.data.road_graph.load_time_ms ?? '—' }} ms</dd>
              </dl>
            </section>

            <section class="drawer-section">
              <h3>Data Sources &amp; Attribution</h3>
              <div v-for="src in metadata.meta.provenance.sources || []" :key="src.source_key" class="source">
                <div class="source-head">
                  <strong>{{ src.source_key }}</strong>
                  <UiStatusBadge variant="neutral">{{ src.source_type }}</UiStatusBadge>
                </div>
                <div class="source-meta">{{ src.attribution_text || '—' }}</div>
                <div class="source-meta subtle">
                  License: {{ src.license_label || '—' }} · Resolution: {{ src.spatial_resolution || '—' }}
                </div>
              </div>
            </section>
          </template>
        </div>
      </aside>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import UiStateBanner from '~/components/ui/UiStateBanner.vue'
import UiStatusBadge from '~/components/ui/UiStatusBadge.vue'
import type { NetworkMetadataResponse } from '~/types/api'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: [] }>()

const api = useFuelApi()
const metadata = ref<NetworkMetadataResponse | null>(null)
const loading = ref(false)
const error = ref('')
const closeBtn = ref<HTMLButtonElement | null>(null)

async function loadMetadata() {
  loading.value = true
  error.value = ''
  try {
    metadata.value = await api.fetchMetadata()
  } catch {
    error.value = 'Could not reach /api/v1/network/metadata. Verify the API service is running.'
  } finally {
    loading.value = false
  }
}

watch(
  () => props.open,
  async (isOpen) => {
    if (!isOpen) return
    await nextTick()
    closeBtn.value?.focus()
    if (!metadata.value) await loadMetadata()
  },
)

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && props.open) emit('close')
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))
</script>

<style scoped>
.backdrop {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.45);
  display: flex;
  justify-content: flex-end;
  z-index: var(--z-drawer);
}

.drawer {
  width: min(500px, 100%);
  height: 100%;
  background: var(--surface);
  border-left: 1px solid var(--border);
  box-shadow: -8px 0 32px rgba(15, 23, 42, 0.14);
  display: flex;
  flex-direction: column;
}

.drawer-head {
  padding: 16px 20px;
  border-bottom: 1px solid var(--border);
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

h2 {
  margin: 2px 0 0;
  font-size: 18px;
  font-weight: 700;
  color: var(--ink);
}

.drawer-body {
  padding: 4px 20px 24px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
}

.skeleton-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-top: 16px;
}

.drawer-section {
  padding: 16px 0;
  border-bottom: 1px solid var(--border);
}

.drawer-section:last-child {
  border-bottom: 0;
}

.drawer-section h3 {
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 700;
  color: var(--ink);
}

.drawer-section p {
  margin: 0 0 10px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--ink-secondary);
}

.list {
  margin: 0;
  padding-left: 16px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
  color: var(--ink-secondary);
  line-height: 1.45;
}

.kv {
  display: grid;
  grid-template-columns: 118px minmax(0, 1fr);
  gap: 6px 10px;
  margin: 0;
  font-size: 12px;
}

.kv dt {
  color: var(--ink-muted);
}

.kv dd {
  margin: 0;
  color: var(--ink);
  word-break: break-word;
}

.hash {
  font-size: 11px;
  color: var(--ink-subtle);
}

.source {
  padding: 8px 0;
  border-top: 1px solid var(--border);
}

.source:first-of-type {
  border-top: 0;
  padding-top: 0;
}

.source-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: var(--ink);
}

.source-meta {
  font-size: 12px;
  color: var(--ink-secondary);
  margin-top: 2px;
}

.source-meta.subtle {
  font-size: 11px;
  color: var(--ink-muted);
}
</style>
