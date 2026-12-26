<template>
  <div class="metric-tile" :class="[tone, { compact }]">
    <div class="metric-label">{{ label }}</div>
    <div class="metric-value num">{{ value }}</div>
    <div v-if="sublabel" class="metric-sub">{{ sublabel }}</div>
  </div>
</template>

<script setup lang="ts">
withDefaults(
  defineProps<{
    label: string
    value: string | number
    sublabel?: string
    tone?: 'default' | 'green' | 'amber' | 'red' | 'unstable' | 'brand'
    compact?: boolean
  }>(),
  {
    sublabel: '',
    tone: 'default',
    compact: false,
  },
)
</script>

<style scoped>
.metric-tile {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 13px 16px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  border-top: 2px solid var(--border);
}

.metric-tile.compact {
  padding: 8px 12px;
  border-top-width: 1px;
}

.metric-tile.green { border-top-color: var(--green-dot); }
.metric-tile.amber { border-top-color: var(--amber-dot); }
.metric-tile.red { border-top-color: var(--red-dot); }
.metric-tile.unstable { border-top-color: var(--unstable-dot); background: var(--unstable-soft); border-color: var(--unstable-border); }
.metric-tile.brand { border-top-color: var(--brand); }

.metric-label {
  font-size: 11px;
  font-weight: 600;
  color: var(--ink-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.metric-value {
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--ink);
  line-height: 1.2;
}

.metric-tile.compact .metric-value {
  font-size: 16px;
}

.metric-tile.green .metric-value { color: var(--green); }
.metric-tile.amber .metric-value { color: var(--amber); }
.metric-tile.red .metric-value { color: var(--red); }
.metric-tile.unstable .metric-value { color: var(--unstable); }
.metric-tile.brand .metric-value { color: var(--brand); }

.metric-sub {
  font-size: 11px;
  color: var(--ink-muted);
  line-height: 1.3;
}
</style>
