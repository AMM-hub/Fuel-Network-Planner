<template>
  <div class="state-banner" :class="variant" :role="variant === 'error' ? 'alert' : 'status'">
    <div class="state-content">
      <div class="state-title">{{ title }}</div>
      <div v-if="message" class="state-msg">{{ message }}</div>
    </div>
    <button
      v-if="actionLabel"
      type="button"
      class="btn sm"
      @click="$emit('action')"
    >
      {{ actionLabel }}
    </button>
  </div>
</template>

<script setup lang="ts">
withDefaults(
  defineProps<{
    variant?: 'error' | 'warning' | 'info' | 'success' | 'empty'
    title: string
    message?: string
    actionLabel?: string
  }>(),
  {
    variant: 'info',
    message: '',
    actionLabel: '',
  },
)

defineEmits<{ action: [] }>()
</script>

<style scoped>
.state-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 12px 14px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  font-size: 12px;
}

.state-content {
  min-width: 0;
  flex: 1 1 200px;
}

.state-title {
  font-weight: 700;
  color: var(--ink);
  font-size: 12px;
}

.state-msg {
  color: var(--ink-secondary);
  font-size: 12px;
  margin-top: 2px;
  line-height: 1.45;
}

.state-banner.error {
  background: var(--red-soft);
  border-color: var(--red-border);
}
.state-banner.error .state-title { color: var(--red); }

.state-banner.warning {
  background: var(--amber-soft);
  border-color: var(--amber-border);
}
.state-banner.warning .state-title { color: var(--amber); }

.state-banner.success {
  background: var(--green-soft);
  border-color: var(--green-border);
}
.state-banner.success .state-title { color: var(--green); }

.state-banner.info {
  background: var(--brand-soft);
  border-color: var(--brand-border);
}
.state-banner.info .state-title { color: var(--brand); }

.state-banner.empty {
  background: var(--surface);
  border-style: dashed;
  border-color: var(--border-strong);
  padding: 24px 20px;
  text-align: center;
  justify-content: center;
}
.state-banner.empty .state-content {
  flex: 0 1 460px;
}
</style>
