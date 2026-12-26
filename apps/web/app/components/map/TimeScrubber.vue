<template>
  <div class="timeline-card">
    <button
      class="btn primary sm play-btn"
      type="button"
      :aria-label="playing ? 'Pause 24-hour playback' : 'Play 24-hour playback'"
      @click="togglePlay"
    >
      {{ playing ? 'Pause' : 'Play' }}
    </button>

    <div class="slider-col">
      <div class="slider-top">
        <span class="time-readout mono num">{{ formattedHour }} <small>Asia/Bahrain</small></span>
        <span class="cohort-note">90-day synthetic {{ dayType }} cohort</span>
      </div>
      <input
        type="range"
        min="0"
        max="23"
        step="1"
        :value="hour"
        aria-label="Local hour of day"
        @input="onHourInput"
      />
      <div class="ticks mono">
        <span>00</span><span>04</span><span>08</span><span>12</span><span>16</span><span>20</span><span>23</span>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
const props = defineProps<{
  hour: number
  dayType: 'weekday' | 'weekend'
}>()

const emit = defineEmits<{
  'update:hour': [number]
}>()

const playing = ref(false)
let timer: ReturnType<typeof setInterval> | null = null

const formattedHour = computed(() => `${String(props.hour).padStart(2, '0')}:00`)

function onHourInput(e: Event) {
  emit('update:hour', Number((e.target as HTMLInputElement).value))
}

function togglePlay() {
  if (playing.value) {
    stopPlay()
  } else {
    playing.value = true
    timer = setInterval(() => {
      emit('update:hour', (props.hour + 1) % 24)
    }, 1100)
  }
}

function stopPlay() {
  playing.value = false
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

onBeforeUnmount(stopPlay)
</script>

<style scoped>
.timeline-card {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 9px 14px;
  border-radius: var(--radius-lg);
  background: rgba(255, 255, 255, 0.96);
  border: 1px solid var(--border-strong);
  box-shadow: var(--shadow-md);
}

.play-btn {
  min-width: 64px;
  flex-shrink: 0;
}

.slider-col {
  flex: 1;
  min-width: 0;
}

.slider-top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 2px;
}

.time-readout {
  font-size: 13px;
  font-weight: 700;
  color: var(--ink);
  white-space: nowrap;
}

.time-readout small {
  font-size: 10.5px;
  font-weight: 500;
  color: var(--ink-muted);
}

.cohort-note {
  font-size: 11px;
  color: var(--ink-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

input[type='range'] {
  width: 100%;
  margin: 0;
}

.ticks {
  display: flex;
  justify-content: space-between;
  font-size: 10px;
  color: var(--ink-muted);
  margin-top: 1px;
}

@media (max-width: 640px) {
  .cohort-note {
    display: none;
  }
  .timeline-card {
    padding: 8px 10px;
    gap: 8px;
  }
}
</style>
