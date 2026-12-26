<template>
  <div class="shell" :class="{ 'sidebar-collapsed': sidebarCollapsed, 'is-home': isHome }">
    <!-- Mobile/tablet drawer backdrop -->
    <div
      v-if="mobileNavOpen"
      class="nav-backdrop"
      aria-hidden="true"
      @click="mobileNavOpen = false"
    ></div>

    <!-- Collapsible Left Navigation Rail -->
    <aside
      id="primary-sidebar"
      class="sidebar"
      :class="{ open: mobileNavOpen }"
      aria-label="Primary navigation"
    >
      <div class="sidebar-brand">
        <NuxtLink to="/" class="brand-link" @click="mobileNavOpen = false">
          <svg class="brand-mark" width="28" height="28" viewBox="0 0 28 28" fill="none" aria-hidden="true">
            <rect width="28" height="28" rx="7" fill="#0f4c81" />
            <path d="M7 19L12.2 12.5L16.4 16L21 9" stroke="#38bdf8" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
            <circle cx="7" cy="19" r="2" fill="#ffffff" />
            <circle cx="12.2" cy="12.5" r="2" fill="#ffffff" />
            <circle cx="16.4" cy="16" r="2" fill="#fbbf24" />
            <circle cx="21" cy="9" r="2" fill="#34d399" />
          </svg>
          <div v-if="!sidebarCollapsed" class="brand-text">
            <div class="brand-title">Fuel Network Planner</div>
            <div class="brand-sub">Bahrain · Geospatial Ops</div>
          </div>
        </NuxtLink>
        <button
          type="button"
          class="icon-btn mobile-only"
          aria-label="Close navigation"
          @click="mobileNavOpen = false"
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
            <path d="M18 6L6 18M6 6l12 12" />
          </svg>
        </button>
      </div>

      <nav class="nav-groups">
        <div v-for="group in navGroups" :key="group.label" class="nav-group">
          <div v-if="!sidebarCollapsed" class="nav-group-label">{{ group.label }}</div>
          <NuxtLink
            v-for="item in group.items"
            :key="item.to"
            :to="item.to"
            class="nav-link"
            :class="{ active: isActive(item.to) }"
            :title="sidebarCollapsed ? item.label : undefined"
            @click="mobileNavOpen = false"
          >
            <svg class="nav-icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" v-html="item.icon"></svg>
            <span v-if="!sidebarCollapsed" class="nav-text">{{ item.label }}</span>
          </NuxtLink>
        </div>
      </nav>

      <div class="sidebar-footer">
        <div v-if="!sidebarCollapsed" class="sidebar-note">
          <div>All stations &amp; fleet records are synthetic.</div>
          <div>Roads: © OpenStreetMap contributors (ODbL 1.0)</div>
        </div>
        <button
          type="button"
          class="collapse-btn desktop-only"
          :aria-label="sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'"
          @click="sidebarCollapsed = !sidebarCollapsed"
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path v-if="sidebarCollapsed" d="M9 18l6-6-6-6" />
            <path v-else d="M15 18l-6-6 6-6" />
          </svg>
          <span v-if="!sidebarCollapsed">Collapse</span>
        </button>
      </div>
    </aside>

    <!-- Main Workspace Column -->
    <div class="shell-main">
      <header class="topbar">
        <div class="topbar-left">
          <button
            type="button"
            class="icon-btn mobile-only"
            aria-label="Open navigation"
            aria-controls="primary-sidebar"
            :aria-expanded="mobileNavOpen"
            @click="mobileNavOpen = true"
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
              <path d="M4 6h16M4 12h16M4 18h16" />
            </svg>
          </button>
          <div class="breadcrumb">
            <span class="crumb-root">Workspace</span>
            <span class="crumb-sep" aria-hidden="true">/</span>
            <span class="crumb-cur">{{ currentSectionTitle }}</span>
          </div>
        </div>

        <div class="topbar-right">
          <span
            class="estimate-badge"
            title="All station identities, sales, stock, and fleet records are 100% synthetic"
          >
            <span class="estimate-dot" aria-hidden="true"></span>
            <span class="estimate-label">ESTIMATE · SYNTHETIC BASELINE</span>
          </span>
          <button class="btn sm" type="button" @click="showAssumptions = true">
            Model Assumptions
          </button>
          <template v-if="auth.user.value">
            <span class="user-pill" :title="`Signed in as ${auth.user.value.display_name}`">
              <b class="mono">{{ auth.user.value.username }}</b>
              <span class="role-tag">{{ auth.user.value.role }}</span>
            </span>
            <button class="btn sm" type="button" @click="auth.logout()">Sign Out</button>
          </template>
          <button v-else class="btn sm primary" type="button" @click="auth.openLoginModal()">
            Sign In
          </button>
        </div>
      </header>

      <main class="content-area">
        <slot />
      </main>

      <footer v-if="!isHome" class="footer">
        <span>Fuel Network Planner · Decision-support estimates only · Not observed operational data</span>
        <span>Map roads: © OpenStreetMap contributors (ODbL 1.0) · Fuel-station POIs excluded</span>
      </footer>
    </div>

    <SharedAssumptionsDrawer :open="showAssumptions" @close="showAssumptions = false" />
    <SharedAuthLoginModal />
  </div>
</template>

<script setup lang="ts">
const route = useRoute()
const auth = useAuth()
const showAssumptions = ref(false)
const sidebarCollapsed = ref(false)
const mobileNavOpen = ref(false)

onMounted(() => {
  auth.refreshMe()
})

const navGroups = [
  {
    label: 'Operations',
    items: [
      {
        to: '/',
        label: 'Network Overview',
        icon: '<polygon points="1 6 1 22 8 18 16 22 23 18 23 2 16 6 8 2 1 6"/><line x1="8" y1="2" x2="8" y2="18"/><line x1="16" y1="6" x2="16" y2="22"/>',
      },
      {
        to: '/tanker-planner',
        label: 'Tanker Planner',
        icon: '<rect x="1" y="5" width="14" height="11" rx="2"/><polygon points="15 8 19 8 23 12 23 16 15 16 15 8"/><circle cx="6" cy="18" r="2"/><circle cx="18" cy="18" r="2"/>',
      },
    ],
  },
  {
    label: 'Strategy',
    items: [
      {
        to: '/expansion',
        label: 'Expansion Advisor',
        icon: '<line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/>',
      },
      {
        to: '/simulator',
        label: 'What-If Simulator',
        icon: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.93 4.93l2.12 2.12M16.95 16.95l2.12 2.12M2 12h3M19 12h3M4.93 19.07l2.12-2.12M16.95 7.05l2.12-2.12"/>',
      },
    ],
  },
  {
    label: 'Intelligence',
    items: [
      {
        to: '/land-watch',
        label: 'Land Watch',
        icon: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="8" y1="13" x2="16" y2="13"/><line x1="8" y1="17" x2="13" y2="17"/>',
      },
    ],
  },
]

const isHome = computed(() => route.path === '/')

function isActive(to: string): boolean {
  if (to === '/') return route.path === '/' || route.path.startsWith('/stations')
  return route.path.startsWith(to)
}

const currentSectionTitle = computed(() => {
  if (route.path === '/') return 'Network Overview'
  if (route.path.startsWith('/stations')) return 'Station Diagnostics'
  if (route.path.startsWith('/expansion')) return 'Expansion Advisor'
  if (route.path.startsWith('/tanker-planner')) return 'Tanker Planner'
  if (route.path.startsWith('/simulator')) return 'What-If Simulator'
  if (route.path.startsWith('/land-watch')) return 'Land Watch'
  return 'Fuel Network Planner'
})

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && mobileNavOpen.value) {
    mobileNavOpen.value = false
  }
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))
</script>

<style scoped>
.shell {
  display: flex;
  min-height: 100vh;
  width: 100%;
  background: var(--bg);
}

.sidebar {
  width: var(--sidebar-w);
  flex-shrink: 0;
  background: var(--surface);
  border-right: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  position: sticky;
  top: 0;
  height: 100vh;
  z-index: var(--z-sidebar);
  transition: width 0.16s ease;
}

.sidebar-collapsed .sidebar {
  width: var(--sidebar-collapsed-w);
}

.sidebar-brand {
  height: var(--topbar-h);
  padding: 0 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  border-bottom: 1px solid var(--border);
}

.brand-link {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.brand-mark {
  flex-shrink: 0;
}

.brand-text {
  min-width: 0;
}

.brand-title {
  font-size: 13px;
  font-weight: 700;
  letter-spacing: -0.015em;
  color: var(--ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.brand-sub {
  font-size: 11px;
  color: var(--ink-muted);
  white-space: nowrap;
}

.nav-groups {
  flex: 1;
  padding: 12px 10px;
  display: flex;
  flex-direction: column;
  gap: 16px;
  overflow-y: auto;
}

.nav-group {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.nav-group-label {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  color: var(--ink-muted);
  padding: 0 8px 4px;
}

.nav-link {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  border-radius: var(--radius-md);
  color: var(--ink-subtle);
  font-size: 13px;
  font-weight: 500;
  transition: background-color 0.14s ease, color 0.14s ease;
  white-space: nowrap;
}

.sidebar-collapsed .nav-link {
  justify-content: center;
  padding: 9px 0;
}

.nav-link:hover {
  background: var(--surface-hover);
  color: var(--ink);
}

.nav-link.active {
  background: var(--brand-soft);
  color: var(--brand);
  font-weight: 600;
}

.nav-icon {
  flex-shrink: 0;
}

.sidebar-footer {
  padding: 10px;
  border-top: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sidebar-note {
  font-size: 11px;
  line-height: 1.4;
  color: var(--ink-muted);
  padding: 0 4px;
}

.collapse-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  width: 100%;
  min-height: 32px;
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  border-radius: var(--radius-md);
  color: var(--ink-subtle);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.collapse-btn:hover {
  background: var(--surface-hover);
  color: var(--ink);
}

.shell-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  min-height: 100vh;
}

.topbar {
  height: var(--topbar-h);
  position: sticky;
  top: 0;
  z-index: var(--z-topbar);
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  padding: 0 18px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.topbar-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.breadcrumb {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  min-width: 0;
}

.crumb-root {
  color: var(--ink-muted);
}

.crumb-sep {
  color: var(--border-strong);
}

.crumb-cur {
  color: var(--ink);
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.topbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.estimate-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: var(--radius-pill);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.02em;
  color: var(--brand);
  background: var(--brand-soft);
  border: 1px solid var(--brand-border);
  white-space: nowrap;
}

.estimate-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--brand);
  flex-shrink: 0;
}

.icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-strong);
  background: var(--surface);
  color: var(--ink-secondary);
  cursor: pointer;
  flex-shrink: 0;
}

.icon-btn:hover {
  background: var(--surface-hover);
}

.content-area {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.footer {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 16px;
  padding: 12px 24px;
  font-size: 11px;
  color: var(--ink-muted);
  border-top: 1px solid var(--border);
  background: var(--surface);
}

.mobile-only {
  display: none;
}

.nav-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.48);
  z-index: calc(var(--z-drawer) - 1);
}

.user-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 8px;
  border-radius: 99px;
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  font-size: 11px;
  color: var(--ink);
  white-space: nowrap;
}

.role-tag {
  font-size: 10px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--brand);
  background: var(--brand-soft);
  padding: 1px 5px;
  border-radius: 4px;
}

@media (max-width: 1023px) {
  .desktop-only {
    display: none;
  }
  .mobile-only {
    display: inline-flex;
  }
  .sidebar {
    position: fixed;
    top: 0;
    left: 0;
    height: 100vh;
    width: 264px !important;
    transform: translateX(-100%);
    transition: transform 0.2s ease;
    box-shadow: var(--shadow-md);
    z-index: var(--z-drawer);
  }
  .sidebar.open {
    transform: translateX(0);
  }
  .crumb-root,
  .crumb-sep {
    display: none;
  }
}

@media (max-width: 640px) {
  .topbar {
    height: auto;
    min-height: var(--topbar-h);
    padding: 8px 12px;
    flex-wrap: wrap;
    row-gap: 6px;
  }
  .topbar-right {
    width: 100%;
    flex-wrap: wrap;
    gap: 6px;
    justify-content: space-between;
  }
  .estimate-badge {
    font-size: 10.5px;
    padding: 3px 8px;
  }
}
</style>
