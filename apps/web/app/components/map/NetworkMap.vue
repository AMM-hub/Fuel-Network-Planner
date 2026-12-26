<template>
  <div class="map-shell">
    <div ref="containerEl" class="map-canvas" role="region" aria-label="Bahrain fuel network map"></div>

    <!-- Top-left zone presets -->
    <div class="map-presets">
      <button
        v-for="preset in presets"
        :key="preset.id"
        type="button"
        class="preset-btn"
        :class="{ active: activePreset === preset.id }"
        @click="focusPreset(preset)"
      >
        {{ preset.label }}
      </button>
    </div>

    <!-- Top-right legend (collapsible on mobile/narrow viewports to prevent overlap) -->
    <div class="legend-wrap">
      <button
        type="button"
        class="legend-toggle"
        :aria-expanded="legendOpen"
        @click="legendOpen = !legendOpen"
      >
        Legend
      </button>
      <div v-show="legendOpen" class="map-legend">
        <div class="legend-title">M/M/c Pool Utilization</div>
        <div class="legend-row"><span class="sw green"></span> Green &lt; 70%</div>
        <div class="legend-row"><span class="sw amber"></span> Amber 70%–85%</div>
        <div class="legend-row"><span class="sw red"></span> Red &gt; 85%</div>
        <div class="legend-row"><span class="sw unstable"></span> Unstable ≥ 100%</div>
        <template v-if="showCoverage">
          <div class="legend-sep"></div>
          <div class="legend-title">Coverage Gap (CGI)</div>
          <div class="legend-row"><span class="sw cgi-high"></span> Underserved</div>
          <div class="legend-row"><span class="sw cgi-inv"></span> Investigate</div>
          <div class="legend-row"><span class="sw cgi-well"></span> Well-Served</div>
          <div class="legend-row"><span class="sw cgi-low"></span> Low Demand</div>
        </template>
      </div>
    </div>

    <!-- Docked bottom slot for timeline scrubber -->
    <div v-if="$slots.bottom" class="map-bottom-slot">
      <slot name="bottom" />
    </div>

    <div v-if="mapError" class="map-error" role="alert">{{ mapError }}</div>
  </div>
</template>

<script setup lang="ts">
import maplibregl, { type GeoJSONSource, type LngLatBoundsLike, type Map as MlMap, type StyleSpecification } from 'maplibre-gl'
import type { CoverageResponse, GeoJSONFeatureCollection, StationLoadFeature } from '~/types/api'

const BAHRAIN_BOUNDS: LngLatBoundsLike = [
  [50.365, 25.785],
  [50.725, 26.335],
]

const props = defineProps<{
  governorates: GeoJSONFeatureCollection | null
  roads: GeoJSONFeatureCollection | null
  coverage: CoverageResponse | null
  showCoverage: boolean
  features: StationLoadFeature[]
  selectedStationCode: string | null
}>()

const emit = defineEmits<{
  select: [stationCode: string]
}>()

const config = useRuntimeConfig()
const containerEl = ref<HTMLElement | null>(null)
const mapError = ref('')
const activePreset = ref('ALL')
const legendOpen = ref(true)

let map: MlMap | null = null
let mapReady = false
let resizeObserver: ResizeObserver | null = null
let legendMq: MediaQueryList | null = null
let handleLegendMq: ((e: MediaQueryListEvent) => void) | null = null
let popup: maplibregl.Popup | null = null

const presets = [
  { id: 'ALL', label: 'All Bahrain', center: [50.56, 26.14] as [number, number], zoom: 10.6 },
  { id: 'OVERLOADED_HIGHWAY_HUB', label: 'Highway Hub', center: [50.562, 26.200] as [number, number], zoom: 12.6 },
  { id: 'UNDERSERVED_NEW_GROWTH_ZONE', label: 'Growth Zone', center: [50.640, 26.256] as [number, number], zoom: 12.2 },
  { id: 'LOW_DEMAND_QUIET_AREA', label: 'Quiet Area', center: [50.525, 26.062] as [number, number], zoom: 11.7 },
]

function emptyFC() {
  return { type: 'FeatureCollection' as const, features: [] }
}

function stationsFC() {
  return {
    type: 'FeatureCollection' as const,
    features: props.features.map((f) => ({
      ...f,
      properties: {
        ...f.properties,
        is_selected: f.properties.station_code === props.selectedStationCode,
        is_unstable: f.properties.queue_state === 'UNSTABLE',
      },
    })),
  }
}

function buildOfflineStyle(): StyleSpecification {
  return {
    version: 8,
    sources: {},
    layers: [
      {
        id: 'bg',
        type: 'background',
        paint: { 'background-color': '#0d1b2a' },
      },
    ],
  }
}

function fitBahrain(duration = 0) {
  if (!map) return
  const isNarrow = (containerEl.value?.clientWidth || 1000) < 640
  map.fitBounds(BAHRAIN_BOUNDS, {
    padding: isNarrow
      ? { top: 64, bottom: 112, left: 24, right: 24 }
      : { top: 56, bottom: 108, left: 40, right: legendOpen.value ? 170 : 40 },
    maxZoom: 12.2,
    duration,
  })
}

// Explicitly guard with mapReady instead of map.isStyleLoaded() so large GeoJSON
// source indexing never causes station marker updates to be silently dropped.
function syncSources() {
  if (!map || !mapReady) return
  const govSrc = map.getSource('governorates') as GeoJSONSource | undefined
  if (govSrc && props.governorates) govSrc.setData(props.governorates as never)

  const covSrc = map.getSource('coverage') as GeoJSONSource | undefined
  if (covSrc) covSrc.setData((props.showCoverage && props.coverage ? props.coverage : emptyFC()) as never)

  const roadSrc = map.getSource('roads') as GeoJSONSource | undefined
  if (roadSrc && props.roads) roadSrc.setData(props.roads as never)

  const stSrc = map.getSource('stations') as GeoJSONSource | undefined
  if (stSrc) stSrc.setData(stationsFC() as never)
}

function installLayers() {
  if (!map) return
  if (!map.getSource('governorates')) {
    map.addSource('governorates', { type: 'geojson', data: (props.governorates || emptyFC()) as never })
    map.addLayer({
      id: 'gov-fill',
      type: 'fill',
      source: 'governorates',
      paint: {
        'fill-color': [
          'match',
          ['get', 'code'],
          'CAPITAL', '#243d5a',
          'MUHARRAQ', '#274464',
          'NORTHERN', '#1f3652',
          'SOUTHERN', '#1c3048',
          '#1f3652',
        ],
        'fill-opacity': 0.96,
      },
    })
    map.addLayer({
      id: 'gov-outline',
      type: 'line',
      source: 'governorates',
      paint: {
        'line-color': '#638cb8',
        'line-width': 1.35,
      },
    })
  }

  if (!map.getSource('coverage')) {
    map.addSource('coverage', { type: 'geojson', data: emptyFC() as never })
    map.addLayer({
      id: 'coverage-fill',
      type: 'fill',
      source: 'coverage',
      paint: {
        'fill-color': [
          'match',
          ['get', 'classification'],
          'HIGH_DEMAND_UNDERSERVED', '#f97316',
          'INVESTIGATE', '#60a5fa',
          'WELL_SERVED', '#10b981',
          'LOW_DEMAND', '#475569',
          '#475569',
        ],
        'fill-opacity': [
          'match',
          ['get', 'classification'],
          'HIGH_DEMAND_UNDERSERVED', 0.62,
          'INVESTIGATE', 0.34,
          'WELL_SERVED', 0.24,
          0.16,
        ],
      },
    })
    map.addLayer({
      id: 'coverage-outline',
      type: 'line',
      source: 'coverage',
      paint: {
        'line-color': 'rgba(255,255,255,0.14)',
        'line-width': 0.5,
      },
    })
    map.on('click', 'coverage-fill', (e) => {
      if (!map || !e.features?.length) return
      const p = e.features[0]?.properties || {}
      if (popup) popup.remove()
      popup = new maplibregl.Popup({ closeButton: true, closeOnClick: true })
        .setLngLat(e.lngLat)
        .setHTML(
          `<div style="font-size:12px;line-height:1.45">
            <div style="font-weight:700;color:#0f172a">${p.cell_id} · ${p.governorate_code || ''}</div>
            <div>Class: <b>${String(p.classification || '').replaceAll('_', ' ')}</b></div>
            <div>Demand D<sub>g</sub>: <b>${Number(p.demand_index).toFixed(2)}</b> · Coverage C<sub>g</sub>: <b>${Number(p.coverage_index).toFixed(2)}</b></div>
            <div>CGI: <b>${Number(p.coverage_gap_index).toFixed(1)}</b> · Nearest: ${Number(p.nearest_station_minutes).toFixed(1)} min</div>
            <div style="color:#64748b;font-size:11px;margin-top:2px">ESTIMATE · synthetic disaggregation</div>
          </div>`,
        )
        .addTo(map)
    })
  }

  if (!map.getSource('roads')) {
    map.addSource('roads', { type: 'geojson', data: (props.roads || emptyFC()) as never })
    map.addLayer({
      id: 'roads-line',
      type: 'line',
      source: 'roads',
      paint: {
        'line-color': [
          'match',
          ['get', 'road_class'],
          'motorway', '#7ba3cf',
          'trunk', '#5b84b0',
          'primary', '#446891',
          '#2e4a6b',
        ],
        'line-width': [
          'interpolate',
          ['linear'],
          ['zoom'],
          9, ['match', ['get', 'road_class'], 'motorway', 1.8, 'trunk', 1.4, 'primary', 1.1, 0.5],
          13, ['match', ['get', 'road_class'], 'motorway', 3.4, 'trunk', 2.6, 'primary', 2.0, 1.1],
        ],
        'line-opacity': 0.85,
      },
    })
  }

  if (!map.getSource('stations')) {
    map.addSource('stations', { type: 'geojson', data: stationsFC() as never })

    map.addLayer({
      id: 'stations-unstable-halo',
      type: 'circle',
      source: 'stations',
      filter: ['==', ['get', 'is_unstable'], true],
      paint: {
        'circle-radius': ['case', ['get', 'is_selected'], 22, 18],
        'circle-color': 'rgba(225, 29, 72, 0.22)',
        'circle-stroke-width': 2.5,
        'circle-stroke-color': '#fb7185',
      },
    })

    map.addLayer({
      id: 'stations-selected-ring',
      type: 'circle',
      source: 'stations',
      filter: ['==', ['get', 'is_selected'], true],
      paint: {
        'circle-radius': 15,
        'circle-color': 'rgba(255, 255, 255, 0.16)',
        'circle-stroke-width': 2,
        'circle-stroke-color': '#ffffff',
      },
    })

    map.addLayer({
      id: 'stations-circles',
      type: 'circle',
      source: 'stations',
      paint: {
        'circle-radius': ['case', ['get', 'is_selected'], 10, 7.5],
        'circle-color': [
          'match',
          ['get', 'status'],
          'GREEN', '#10b981',
          'AMBER', '#f59e0b',
          'RED', '#ef4444',
          '#94a3b8',
        ],
        'circle-stroke-width': ['case', ['get', 'is_selected'], 2.6, 1.8],
        'circle-stroke-color': '#ffffff',
      },
    })

    map.on('mouseenter', 'stations-circles', (e) => {
      if (!map || !e.features?.length) return
      map.getCanvas().style.cursor = 'pointer'
      const feat = e.features[0]!
      const p = feat.properties || {}
      const coords = (feat.geometry as { coordinates: [number, number] }).coordinates
      const waitTxt = p.queue_state === 'UNSTABLE'
        ? 'UNSTABLE (no finite wait)'
        : p.wait_time_minutes != null
          ? `${Number(p.wait_time_minutes).toFixed(1)} min wait`
          : '—'
      const utilTxt = p.utilization_pct != null ? `${Number(p.utilization_pct).toFixed(1)}%` : '—'

      if (popup) popup.remove()
      popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 14 })
        .setLngLat(coords)
        .setHTML(
          `<div style="font-size:12px;line-height:1.4">
            <div style="font-weight:700;color:#0f172a">${p.name} <span style="color:#64748b;font-weight:500">(${p.station_code})</span></div>
            <div style="color:#475569;font-size:11px;margin:2px 0 4px">${String(p.cluster || '').replaceAll('_', ' ')}</div>
            <div>Utilization: <b>${utilTxt}</b> · ${waitTxt}</div>
            <div style="color:#64748b;font-size:11px;margin-top:3px">Pool: ${p.limiting_pool_code} · ESTIMATE</div>
          </div>`,
        )
        .addTo(map)
    })

    map.on('mouseleave', 'stations-circles', () => {
      if (!map) return
      map.getCanvas().style.cursor = ''
      if (popup) {
        popup.remove()
        popup = null
      }
    })

    map.on('click', 'stations-circles', (e) => {
      const code = e.features?.[0]?.properties?.station_code
      if (code) emit('select', String(code))
    })
  }
}

function focusPreset(preset: typeof presets[number]) {
  activePreset.value = preset.id
  if (!map) return
  if (preset.id === 'ALL') {
    fitBahrain(550)
  } else {
    map.flyTo({ center: preset.center, zoom: preset.zoom, duration: 550 })
  }
}

onMounted(() => {
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    legendMq = window.matchMedia('(max-width: 900px)')
    legendOpen.value = !legendMq.matches
    handleLegendMq = (e: MediaQueryListEvent) => {
      legendOpen.value = !e.matches
    }
    legendMq.addEventListener('change', handleLegendMq)
  }
  if (!containerEl.value) return
  try {
    const styleUrl = (config.public.mapStyleUrl as string)?.trim()
    map = new maplibregl.Map({
      container: containerEl.value,
      style: styleUrl || buildOfflineStyle(),
      center: [50.56, 26.14],
      zoom: 10.6,
      minZoom: 8.2,
      maxZoom: 16.5,
      attributionControl: false,
    })
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'bottom-right')
    map.addControl(
      new maplibregl.AttributionControl({
        compact: true,
        customAttribution: '© OpenStreetMap contributors (ODbL 1.0) · Synthetic stations only',
      }),
      'bottom-left',
    )
    map.on('load', () => {
      mapReady = true
      installLayers()
      syncSources()
      fitBahrain(0)
    })
    map.on('error', (ev) => {
      if (ev?.error && !mapReady) {
        mapError.value = 'Map style failed to load.'
      }
    })
    if (typeof ResizeObserver !== 'undefined') {
      resizeObserver = new ResizeObserver(() => {
        if (!map) return
        map.resize()
        if (mapReady && activePreset.value === 'ALL') fitBahrain(0)
      })
      resizeObserver.observe(containerEl.value)
    }
  } catch (err) {
    mapError.value = `Could not initialize MapLibre GL: ${String(err)}`
  }
})

watch(
  [
    () => props.governorates,
    () => props.roads,
    () => props.coverage,
    () => props.showCoverage,
    () => props.features,
    () => props.selectedStationCode,
  ],
  () => syncSources(),
  { deep: true },
)

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  if (legendMq && handleLegendMq) {
    legendMq.removeEventListener('change', handleLegendMq)
  }
  if (popup) popup.remove()
  if (map) {
    mapReady = false
    map.remove()
    map = null
  }
})
</script>

<style scoped>
.map-shell {
  position: relative;
  width: 100%;
  height: 100%;
  min-height: 0;
  background: var(--map-bg);
  overflow: hidden;
}

.map-canvas {
  width: 100%;
  height: 100%;
}

.map-presets {
  position: absolute;
  top: 12px;
  left: 12px;
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  z-index: var(--z-map-ui);
  max-width: calc(100% - 110px);
}

.preset-btn {
  padding: 5px 10px;
  font-size: 11px;
  font-weight: 600;
  border-radius: var(--radius-md);
  border: 1px solid rgba(203, 213, 225, 0.35);
  background: rgba(255, 255, 255, 0.94);
  color: var(--ink-secondary);
  cursor: pointer;
  box-shadow: 0 2px 6px rgba(15, 23, 42, 0.2);
  white-space: nowrap;
}

.preset-btn:hover {
  background: #ffffff;
  color: var(--ink);
}

.preset-btn.active {
  background: var(--brand);
  border-color: var(--brand);
  color: #ffffff;
}

.legend-wrap {
  position: absolute;
  top: 12px;
  right: 12px;
  z-index: var(--z-map-ui);
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 6px;
}

.legend-toggle {
  padding: 5px 10px;
  font-size: 11px;
  font-weight: 600;
  border-radius: var(--radius-md);
  border: 1px solid rgba(203, 213, 225, 0.35);
  background: rgba(255, 255, 255, 0.94);
  color: var(--ink-secondary);
  cursor: pointer;
  box-shadow: 0 2px 6px rgba(15, 23, 42, 0.2);
}

.map-legend {
  background: rgba(255, 255, 255, 0.96);
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-md);
  padding: 10px 12px;
  font-size: 11px;
  color: var(--ink);
  display: flex;
  flex-direction: column;
  gap: 5px;
  box-shadow: var(--shadow-md);
  min-width: 146px;
}

.legend-title {
  font-weight: 700;
  font-size: 10.5px;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--ink-muted);
}

.legend-sep {
  height: 1px;
  background: var(--border);
  margin: 3px 0;
}

.legend-row {
  display: flex;
  align-items: center;
  gap: 7px;
  color: var(--ink-secondary);
}

.sw {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  display: inline-block;
  flex-shrink: 0;
}
.sw.green { background: #10b981; }
.sw.amber { background: #f59e0b; }
.sw.red { background: #ef4444; }
.sw.unstable { background: rgba(225, 29, 72, 0.2); border: 2px solid #e11d48; }
.sw.cgi-high { background: #f97316; border-radius: 2px; }
.sw.cgi-inv { background: #60a5fa; border-radius: 2px; }
.sw.cgi-well { background: #10b981; border-radius: 2px; }
.sw.cgi-low { background: #475569; border-radius: 2px; }

.map-bottom-slot {
  position: absolute;
  left: 50%;
  bottom: 36px;
  transform: translateX(-50%);
  width: min(640px, calc(100% - 96px));
  z-index: var(--z-map-ui);
}

.map-error {
  position: absolute;
  bottom: 100px;
  left: 12px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: var(--red);
  padding: 8px 12px;
  border-radius: var(--radius-md);
  font-size: 12px;
  z-index: var(--z-map-ui);
}

@media (max-width: 640px) {
  .map-presets {
    top: 10px;
    left: 10px;
    right: 76px;
    gap: 4px;
  }
  .legend-wrap {
    top: 10px;
    right: 10px;
  }
  .map-bottom-slot {
    left: 10px;
    right: 52px;
    bottom: 36px;
    transform: none;
    width: auto;
  }
  .preset-btn {
    padding: 4px 8px;
    font-size: 10.5px;
  }
}
</style>
