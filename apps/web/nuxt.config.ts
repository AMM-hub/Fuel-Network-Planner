export default defineNuxtConfig({
  srcDir: 'app/',
  devtools: { enabled: false },
  typescript: {
    strict: true,
    tsConfig: {
      exclude: ['../playwright.config.ts', '../tests'],
    },
  },
  css: [
    'maplibre-gl/dist/maplibre-gl.css',
    '~/assets/css/main.css',
  ],
  runtimeConfig: {
    public: {
      apiBase: 'http://localhost:8000',
      mapStyleUrl: '',
    },
  },
  app: {
    head: {
      title: 'Fuel Network Planner',
      meta: [
        { name: 'description', content: 'Deterministic geospatial fuel network decision-support platform (synthetic baseline).' },
      ],
    },
  },
  compatibilityDate: '2025-01-01',
})
