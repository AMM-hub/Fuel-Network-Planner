<template>
  <div class="view-container">
    <UiPageHeader
      eyebrow="Intelligence · Source-Grounded Signals"
      title="Land &amp; Growth Watch"
      description="Public development announcements validated against exact canonical RSS URLs, verbatim evidence excerpts, and strict numeric grounding (AD-008). Nearest stations are computed deterministically via PostGIS/SCC."
    >
      <template #actions>
        <a :href="updaUrl" target="_blank" rel="noopener noreferrer" class="btn">
          Open UPDA Portal ↗
        </a>
        <button v-if="auth.canPlan.value" class="btn primary" type="button" :disabled="ingesting" @click="runIngest">
          {{ ingesting ? 'Ingesting…' : 'Ingest Public Feed' }}
        </button>
        <button v-else class="btn" type="button" @click="auth.openLoginModal()">
          Sign in (Planner) to Ingest
        </button>
      </template>
    </UiPageHeader>

    <UiStateBanner
      variant="info"
      title="Human Verification Gate Required"
      message="Automated summaries are evidence triage only — never legal zoning approvals or site permits. Verify every parcel directly on Bahrain's UPDA portal before shortlisting."
    />

    <UiStateBanner v-if="ingestMsg" variant="success" title="Feed ingestion completed" :message="ingestMsg" />
    <UiStateBanner v-if="error" variant="error" title="Land Watch error" :message="error" action-label="Retry" @action="loadSignals" />

    <!-- KPI summary strip -->
    <section v-if="!loading && allSignalsCount > 0" class="kpi-grid-4">
      <UiMetricTile label="Validated Signals" :value="signals.length" sublabel="Passing AD-008 checks" tone="brand" />
      <UiMetricTile label="Unverified" :value="statusCounts.Unverified" sublabel="Pending human review" />
      <UiMetricTile label="Shortlisted" :value="statusCounts.Shortlisted" sublabel="Under active screening" tone="amber" />
      <UiMetricTile label="Compatible / Restricted" :value="`${statusCounts['Zoning Compatible']} / ${statusCounts.Restricted}`" sublabel="UPDA human decisions" tone="green" />
    </section>

    <!-- Filters -->
    <section class="panel-tight filter-bar">
      <select v-model="filters.signalType" class="select" aria-label="Filter by signal type" @change="loadSignals">
        <option value="ALL">All Signal Types</option>
        <option value="NEW_HOUSING">New Housing</option>
        <option value="ROAD_CORRIDOR">Road Corridor</option>
        <option value="COMMERCIAL_HUB">Commercial Hub</option>
        <option value="INDUSTRIAL_LOGISTICS">Industrial Logistics</option>
        <option value="MIXED_USE_DEVELOPMENT">Mixed-Use Development</option>
      </select>
      <select v-model="filters.zoningStatus" class="select" aria-label="Filter by zoning status" @change="loadSignals">
        <option value="ALL">All Zoning Statuses</option>
        <option value="Unverified">Unverified</option>
        <option value="Shortlisted">Shortlisted</option>
        <option value="Zoning Compatible">Zoning Compatible</option>
        <option value="Restricted">Restricted</option>
      </select>
      <input
        v-model="filters.area"
        class="input filter-input"
        type="search"
        placeholder="Filter by Bahrain area…"
        aria-label="Filter by Bahrain area"
        @input="loadSignals"
      />
      <button v-if="hasActiveFilters" type="button" class="btn sm" @click="resetFilters">Reset Filters</button>
    </section>

    <!-- Loading skeleton -->
    <div v-if="loading" class="signals-list" aria-busy="true">
      <div class="skeleton" style="height: 160px"></div>
      <div class="skeleton" style="height: 160px"></div>
    </div>

    <!-- Signal Cards -->
    <section v-else-if="signals.length" class="signals-list">
      <article v-for="sig in signals" :key="sig.id" class="panel sig-card">
        <div class="sig-top">
          <div class="badges">
            <UiStatusBadge variant="brand">{{ sig.signal_type.replaceAll('_', ' ') }}</UiStatusBadge>
            <UiStatusBadge variant="neutral">{{ formatHorizon(sig.impact_horizon) }}</UiStatusBadge>
            <UiStatusBadge :variant="zoningVariant(sig.current_zoning_status)" dot>
              {{ sig.current_zoning_status }}
            </UiStatusBadge>
          </div>
          <span class="mode-tag">{{ formatMode(sig.summarizer_mode) }}</span>
        </div>

        <h2>{{ sig.headline }}</h2>
        <div class="meta-line">
          <span>Area: <b>{{ sig.area || 'Unspecified' }}</b></span>
          <span v-if="sig.published_at">Published: <b>{{ sig.published_at.slice(0, 10) }}</b></span>
          <span v-if="sig.nearest_overloaded_station_code">
            Nearest overloaded:
            <NuxtLink :to="`/stations/${sig.nearest_overloaded_station_code}`" class="link mono">
              {{ sig.nearest_overloaded_station_code }}
            </NuxtLink>
            ({{ sig.distance_to_station_km?.toFixed(1) }} km)
          </span>
          <span v-else-if="sig.nearest_station_code">
            Nearest station: <span class="mono">{{ sig.nearest_station_code }}</span> ({{ sig.distance_to_station_km?.toFixed(1) }} km)
          </span>
          <span v-else class="muted">Area outside gazetteer — not matched</span>
        </div>

        <!-- Avoid duplicating identical text when offline extractive fallback returns verbatim sentence -->
        <p v-if="!isDuplicateSummary(sig)" class="summary">{{ sig.ai_summary }}</p>

        <blockquote class="excerpt">
          <span class="excerpt-label">Verbatim Source Evidence</span>
          “{{ sig.evidence_excerpt }}”
        </blockquote>

        <div class="source-row">
          <a :href="sig.source_url" target="_blank" rel="noopener noreferrer" class="link source-url">
            {{ sig.source_url }} ↗
          </a>
          <button class="btn sm" type="button" @click="toggleReview(sig.id)">
            {{ openReviewId === sig.id ? 'Close Review' : 'Human Zoning Review' }}
          </button>
        </div>

        <div v-if="openReviewId === sig.id" class="review-panel">
          <div class="review-head">
            <strong>Human Zoning Verification Gate (Append-Only Audit)</strong>
            <a :href="updaUrl" target="_blank" rel="noopener noreferrer" class="link">Check parcel on planning.bh ↗</a>
          </div>
          <div v-if="auth.canReviewZoning.value" class="review-form">
            <div class="reviewer-id">Recording as <b>{{ auth.user.value?.display_name }}</b> (<span class="mono">{{ auth.user.value?.role }}</span>)</div>
            <select v-model="reviewForm.status" class="select" aria-label="Zoning status decision">
              <option>Unverified</option>
              <option>Shortlisted</option>
              <option>Zoning Compatible</option>
              <option>Restricted</option>
            </select>
            <input v-model="reviewForm.parcel_reference" class="input" type="text" placeholder="Parcel / Block reference" />
            <input v-model="reviewForm.notes" class="input" type="text" placeholder="Verification notes" />
            <button class="btn primary" type="button" @click="saveReview(sig.id)">Append Review</button>
          </div>
          <UiStateBanner
            v-else
            variant="info"
            title="Zoning Reviewer Role Required"
            message="Only authenticated zoning_reviewer or admin accounts can append human zoning decisions."
            action-label="Sign In"
            @action="auth.openLoginModal()"
          />
          <ul v-if="sig.zoning_review_history.length" class="audit">
            <li v-for="rv in sig.zoning_review_history" :key="rv.id">
              <UiStatusBadge :variant="zoningVariant(rv.status)">{{ rv.status }}</UiStatusBadge>
              <span class="mono audit-ts">{{ rv.created_at?.slice(0, 16).replace('T', ' ') }}</span>
              <span>{{ rv.parcel_reference || '' }} {{ rv.notes || '' }}</span>
            </li>
          </ul>
        </div>
      </article>
    </section>

    <UiStateBanner
      v-else
      variant="empty"
      :title="hasActiveFilters ? 'No matching signals' : 'No Land Watch signals loaded yet'"
      :message="hasActiveFilters ? 'Adjust or reset your filters to view validated public announcements.' : 'Click Ingest Public Feed above to run RSS ingestion and AD-008 validation.'"
      :action-label="hasActiveFilters ? 'Reset Filters' : 'Ingest Public Feed'"
      @action="hasActiveFilters ? resetFilters() : runIngest()"
    />
  </div>
</template>

<script setup lang="ts">
import UiMetricTile from '~/components/ui/UiMetricTile.vue'
import UiPageHeader from '~/components/ui/UiPageHeader.vue'
import UiStateBanner from '~/components/ui/UiStateBanner.vue'
import UiStatusBadge from '~/components/ui/UiStatusBadge.vue'
import type { LandSignalItem } from '~/types/api'

const api = useFuelApi()
const auth = useAuth()
const signals = ref<LandSignalItem[]>([])
const allSignalsCount = ref(0)
const updaUrl = ref('https://planning.bh/en/')
const loading = ref(true)
const ingesting = ref(false)
const ingestMsg = ref('')
const error = ref('')
const openReviewId = ref<string | null>(null)

const filters = reactive({
  signalType: 'ALL',
  zoningStatus: 'ALL',
  area: '',
})

const reviewForm = reactive({
  status: 'Shortlisted',
  parcel_reference: '',
  notes: '',
})

const hasActiveFilters = computed(
  () => filters.signalType !== 'ALL' || filters.zoningStatus !== 'ALL' || filters.area.trim().length > 0,
)

const statusCounts = computed(() => {
  const c = { Unverified: 0, Shortlisted: 0, 'Zoning Compatible': 0, Restricted: 0 }
  for (const s of signals.value) {
    if (s.current_zoning_status in c) {
      c[s.current_zoning_status as keyof typeof c] += 1
    }
  }
  return c
})

function zoningVariant(st: string): 'green' | 'amber' | 'red' | 'brand' | 'neutral' {
  if (st === 'Zoning Compatible') return 'green'
  if (st === 'Shortlisted') return 'brand'
  if (st === 'Restricted') return 'red'
  return 'neutral'
}

function formatMode(mode: string): string {
  if (mode === 'DETERMINISTIC_EXTRACTIVE') return 'Extractive · Grounded'
  return mode.replace('LLM:', 'LLM · ')
}

function formatHorizon(h: string | null): string {
  if (!h || h === 'UNKNOWN') return 'Horizon Unspecified'
  return h.replaceAll('_', ' ')
}

function isDuplicateSummary(sig: LandSignalItem): boolean {
  const norm = (v: string) => v.replace(/\s+/g, ' ').trim().toLowerCase()
  return norm(sig.ai_summary) === norm(sig.evidence_excerpt)
}

async function loadSignals() {
  loading.value = true
  try {
    error.value = ''
    const res = await api.fetchLandSignals(filters)
    updaUrl.value = res.upda_portal_url
    signals.value = res.items
    if (!hasActiveFilters.value) allSignalsCount.value = res.items.length
  } catch {
    error.value = 'Could not load Land Watch signals from /api/v1/land-signals.'
  } finally {
    loading.value = false
  }
}

function resetFilters() {
  filters.signalType = 'ALL'
  filters.zoningStatus = 'ALL'
  filters.area = ''
  loadSignals()
}

async function runIngest() {
  ingesting.value = true
  ingestMsg.value = ''
  error.value = ''
  try {
    const res = await api.triggerLandWatchIngest()
    const r = res.result as { articles_ingested?: number; signals_validated?: number; signals_rejected?: number }
    ingestMsg.value = `Ingested ${r.articles_ingested ?? 0} articles · Validated ${r.signals_validated ?? 0} · Rejected ${r.signals_rejected ?? 0} (AD-008).`
    await loadSignals()
  } catch {
    error.value = 'Feed ingestion failed. Check API logs.'
  } finally {
    ingesting.value = false
  }
}

function toggleReview(id: string) {
  openReviewId.value = openReviewId.value === id ? null : id
}

async function saveReview(signalId: string) {
  error.value = ''
  try {
    const res = await api.reviewSignalZoning(signalId, reviewForm)
    const target = signals.value.find((s) => s.id === signalId)
    if (target) {
      target.current_zoning_status = res.current_zoning_status
      target.zoning_review_history = res.zoning_review_history
    }
    reviewForm.parcel_reference = ''
    reviewForm.notes = ''
  } catch {
    error.value = 'Failed to save zoning review transition.'
  }
}

onMounted(loadSignals)
</script>

<style scoped>
.kpi-grid-4 {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.filter-bar {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  align-items: center;
}

.filter-input {
  flex: 1 1 200px;
  max-width: 300px;
}

.signals-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.sig-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.badges {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.mode-tag {
  font-size: 11px;
  font-weight: 600;
  color: var(--ink-muted);
}

h2 {
  margin: 10px 0 6px;
  font-size: 17px;
  font-weight: 700;
  color: var(--ink);
}

.meta-line {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--ink-subtle);
  margin-bottom: 10px;
}

.muted { color: var(--ink-muted); }

.summary {
  margin: 0 0 10px;
  font-size: 13px;
  line-height: 1.5;
  color: var(--ink-secondary);
}

.excerpt {
  margin: 0 0 12px;
  padding: 10px 14px;
  border-left: 3px solid var(--brand);
  background: var(--surface-subtle);
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--ink-secondary);
  border-radius: 0 var(--radius-md) var(--radius-md) 0;
}

.excerpt-label {
  display: block;
  font-size: 10.5px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--brand);
  margin-bottom: 3px;
}

.source-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 12px;
}

.source-url {
  word-break: break-all;
}

.link {
  color: var(--brand);
  font-weight: 500;
}
.link:hover { text-decoration: underline; }

.review-panel {
  margin-top: 14px;
  padding-top: 14px;
  border-top: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.review-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  flex-wrap: wrap;
  gap: 8px;
  color: var(--ink);
}

.review-form {
  display: grid;
  grid-template-columns: 170px 1fr 1fr auto;
  gap: 8px;
}

.audit {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
  color: var(--ink-secondary);
}

.audit li {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.audit-ts { font-size: 11px; color: var(--ink-muted); }

@media (max-width: 900px) {
  .kpi-grid-4 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .review-form { grid-template-columns: 1fr; }
}

@media (max-width: 640px) {
  .kpi-grid-4 { grid-template-columns: 1fr; }
  .filter-input { max-width: none; }
}
</style>
