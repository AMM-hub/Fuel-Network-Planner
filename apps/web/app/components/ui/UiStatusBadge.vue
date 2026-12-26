<template>
  <span class="ui-badge" :class="variant">
    <span v-if="dot" class="ui-badge-dot" aria-hidden="true"></span>
    <slot />
  </span>
</template>

<script setup lang="ts">
withDefaults(
  defineProps<{
    variant?: 'green' | 'amber' | 'red' | 'unstable' | 'brand' | 'neutral' | 'estimate'
    dot?: boolean
  }>(),
  {
    variant: 'neutral',
    dot: false,
  },
)
</script>

<style scoped>
.ui-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 8px;
  border-radius: var(--radius-pill);
  font-size: 11px;
  font-weight: 600;
  line-height: 1.2;
  letter-spacing: 0.01em;
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  color: var(--ink-subtle);
  white-space: nowrap;
}

.ui-badge-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  flex-shrink: 0;
}

.ui-badge.green {
  color: var(--green);
  border-color: var(--green-border);
  background: var(--green-soft);
}

.ui-badge.amber {
  color: var(--amber);
  border-color: var(--amber-border);
  background: var(--amber-soft);
}

.ui-badge.red {
  color: var(--red);
  border-color: var(--red-border);
  background: var(--red-soft);
}

.ui-badge.unstable {
  color: var(--unstable);
  border-color: var(--unstable-border);
  background: var(--unstable-soft);
}

.ui-badge.brand,
.ui-badge.estimate {
  color: var(--brand);
  border-color: var(--brand-border);
  background: var(--brand-soft);
}
</style>
