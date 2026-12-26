<template>
  <ClientOnly>
    <div v-if="!series.length" class="chart-empty">
      No hourly profile records available for this station.
    </div>
    <div v-else class="charts-stack">
      <div class="chart-block">
        <div class="chart-title">Limiting Pool Utilization (%) · 24h Profile</div>
        <div ref="utilEl" class="chart-box"></div>
      </div>

      <div class="chart-block">
        <div class="chart-title">Expected Queue Wait (min) · Undefined on Unstable Hours</div>
        <div ref="waitEl" class="chart-box"></div>
      </div>
    </div>
  </ClientOnly>
</template>

<script setup lang="ts">
import * as echarts from 'echarts'
import type { HourlyProfilePoint } from '~/types/api'
import { attachChartResize, CHART_AXIS_LABEL, CHART_COLORS, CHART_SPLIT_LINE, CHART_TOOLTIP } from '~/utils/chartTheme'

const props = defineProps<{
  series: HourlyProfilePoint[]
  activeHour: number
}>()

const utilEl = ref<HTMLElement | null>(null)
const waitEl = ref<HTMLElement | null>(null)
let utilChart: echarts.ECharts | null = null
let waitChart: echarts.ECharts | null = null
let utilRo: ResizeObserver | null = null
let waitRo: ResizeObserver | null = null

function renderCharts() {
  if (!utilEl.value || !waitEl.value || !props.series.length) return
  if (!utilChart) {
    utilChart = echarts.init(utilEl.value)
    utilRo = attachChartResize(utilEl.value, utilChart)
  }
  if (!waitChart) {
    waitChart = echarts.init(waitEl.value)
    waitRo = attachChartResize(waitEl.value, waitChart)
  }

  const labels = props.series.map((p) => p.label)
  const utils = props.series.map((p) => p.utilization_pct)
  const waits = props.series.map((p) => (p.queue_state === 'UNSTABLE' ? null : p.wait_time_minutes))
  const unstablePoints = props.series
    .map((p, idx) => (p.queue_state === 'UNSTABLE' ? idx : null))
    .filter((v): v is number => v !== null)

  const activeLabel = labels[props.activeHour]
  const yMax = Math.max(120, ...utils.map((u) => Math.ceil(((u ?? 0) + 15) / 10) * 10))

  utilChart.setOption({
    animation: false,
    grid: { top: 18, right: 64, bottom: 26, left: 42 },
    tooltip: {
      trigger: 'axis',
      ...CHART_TOOLTIP,
      formatter: (params: unknown) => {
        const arr = Array.isArray(params) ? params : [params]
        const first = arr[0] as { dataIndex?: number } | undefined
        const pt = props.series[first?.dataIndex ?? 0]
        if (!pt) return ''
        const uStr = pt.utilization_pct != null ? `${pt.utilization_pct.toFixed(1)}%` : '—'
        const stColor = pt.queue_state === 'UNSTABLE' ? '#fb7185' : pt.status === 'RED' ? '#f87171' : pt.status === 'AMBER' ? '#fbbf24' : '#34d399'
        return `<b>${pt.label}</b><br/>Utilization: <b>${uStr}</b><br/><span style="color:${stColor}">${pt.queue_state === 'UNSTABLE' ? 'UNSTABLE (ρ ≥ 100%)' : pt.status}</span>`
      },
    },
    xAxis: {
      type: 'category',
      data: labels,
      axisLabel: { ...CHART_AXIS_LABEL, interval: 3 },
      axisLine: { lineStyle: { color: CHART_COLORS.axis } },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value',
      max: yMax,
      axisLabel: { ...CHART_AXIS_LABEL, formatter: '{value}%' },
      splitLine: CHART_SPLIT_LINE,
    },
    series: [
      {
        name: 'Utilization %',
        type: 'line',
        smooth: true,
        showSymbol: false,
        data: utils,
        lineStyle: { color: CHART_COLORS.brand, width: 2.2 },
        itemStyle: { color: CHART_COLORS.brand },
        areaStyle: { color: CHART_COLORS.brandSoft },
        markLine: {
          silent: true,
          symbol: 'none',
          label: {
            position: 'end',
            fontSize: 10,
            fontWeight: 600,
            distance: 5,
          },
          data: [
            { yAxis: 70, lineStyle: { color: CHART_COLORS.amber, type: 'dashed', width: 1 }, label: { formatter: '70%', color: '#b45309' } },
            { yAxis: 85, lineStyle: { color: CHART_COLORS.red, type: 'dashed', width: 1 }, label: { formatter: '85%', color: '#b91c1c' } },
            { yAxis: 100, lineStyle: { color: CHART_COLORS.unstable, type: 'solid', width: 1.3 }, label: { formatter: '100% Max', color: '#9f1239' } },
            ...(activeLabel
              ? [{ xAxis: activeLabel, lineStyle: { color: '#0f172a', type: 'solid', width: 1.5 }, label: { show: false } }]
              : []),
          ],
        },
      },
    ],
  })

  waitChart.setOption({
    animation: false,
    grid: { top: 18, right: 64, bottom: 26, left: 42 },
    tooltip: {
      trigger: 'axis',
      ...CHART_TOOLTIP,
      formatter: (params: unknown) => {
        const arr = Array.isArray(params) ? params : [params]
        const first = arr[0] as { dataIndex?: number } | undefined
        const pt = props.series[first?.dataIndex ?? 0]
        if (!pt) return ''
        if (pt.queue_state === 'UNSTABLE') {
          return `<b>${pt.label}</b><br/><span style="color:#fb7185;font-weight:700">UNSTABLE (ρ ≥ 1.0)</span><br/>No finite steady-state wait`
        }
        return `<b>${pt.label}</b><br/>Expected wait: <b>${pt.wait_time_minutes?.toFixed(2) ?? '—'} min</b>`
      },
    },
    xAxis: {
      type: 'category',
      data: labels,
      axisLabel: { ...CHART_AXIS_LABEL, interval: 3 },
      axisLine: { lineStyle: { color: CHART_COLORS.axis } },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value',
      axisLabel: { ...CHART_AXIS_LABEL, formatter: '{value}m' },
      splitLine: CHART_SPLIT_LINE,
    },
    series: [
      {
        name: 'Wait (min)',
        type: 'bar',
        data: waits,
        barMaxWidth: 14,
        itemStyle: { color: CHART_COLORS.teal, borderRadius: [3, 3, 0, 0] },
      },
      ...(unstablePoints.length
        ? [
            {
              name: 'Unstable',
              type: 'scatter',
              data: unstablePoints.map((i) => [labels[i], 0]),
              symbol: 'diamond',
              symbolSize: 9,
              itemStyle: { color: CHART_COLORS.unstable },
            },
          ]
        : []),
    ],
  })
}

watch(
  [() => props.series, () => props.activeHour],
  () => nextTick(renderCharts),
  { deep: true },
)

onMounted(() => nextTick(renderCharts))

onBeforeUnmount(() => {
  utilRo?.disconnect()
  waitRo?.disconnect()
  utilChart?.dispose()
  waitChart?.dispose()
})
</script>

<style scoped>
.charts-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.chart-block {
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 10px 10px 6px;
}

.chart-title {
  font-size: 11px;
  font-weight: 600;
  color: var(--ink-secondary);
  margin-bottom: 4px;
}

.chart-box {
  width: 100%;
  height: 158px;
}

.chart-empty {
  font-size: 12px;
  color: var(--ink-muted);
  padding: 16px;
  text-align: center;
  background: var(--surface-subtle);
  border: 1px dashed var(--border-strong);
  border-radius: var(--radius-md);
}
</style>
