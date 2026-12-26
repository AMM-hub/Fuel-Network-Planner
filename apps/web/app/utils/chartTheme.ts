import type { ECharts } from 'echarts'

export const CHART_COLORS = {
  brand: '#0f4c81',
  brandSoft: 'rgba(15, 76, 129, 0.12)',
  blue: '#2563eb',
  teal: '#0d9488',
  green: '#059669',
  amber: '#d97706',
  red: '#dc2626',
  unstable: '#e11d48',
  grid: '#e2e8f0',
  axis: '#cbd5e1',
  label: '#475569',
  ink: '#0f172a',
  grade91: '#2563eb',
  grade95: '#0d9488',
  gradeDiesel: '#d97706',
}

export const CHART_TOOLTIP = {
  backgroundColor: '#0f172a',
  borderColor: '#334155',
  borderWidth: 1,
  padding: [8, 10],
  textStyle: {
    color: '#f8fafc',
    fontSize: 12,
    fontFamily: 'Inter, ui-sans-serif, system-ui, sans-serif',
  },
}

export const CHART_AXIS_LABEL = {
  color: '#475569',
  fontSize: 11,
  fontFamily: 'Inter, ui-sans-serif, system-ui, sans-serif',
}

export const CHART_SPLIT_LINE = {
  lineStyle: {
    color: '#e2e8f0',
    type: 'solid' as const,
  },
}

/** Attach a ResizeObserver so ECharts reflows seamlessly across viewports and sidebar toggles. */
export function attachChartResize(el: HTMLElement | null, chart: ECharts | null): ResizeObserver | null {
  if (!el || !chart || typeof ResizeObserver === 'undefined') return null
  const ro = new ResizeObserver(() => {
    chart.resize()
  })
  ro.observe(el)
  return ro
}
