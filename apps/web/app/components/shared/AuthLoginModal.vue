<template>
  <Teleport to="body">
    <div v-if="auth.loginModalOpen.value" class="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="login-title" @click.self="auth.closeLoginModal()">
      <div class="modal-card">
        <div class="modal-head">
          <div>
            <div class="modal-eyebrow">Authentication &amp; RBAC</div>
            <h2 id="login-title">Sign In to Fuel Network Planner</h2>
          </div>
          <button type="button" class="close-btn" aria-label="Close sign-in dialog" @click="auth.closeLoginModal()">×</button>
        </div>

        <p class="modal-desc">
          Read-only dashboards and What-If previews are open to guests. Planning actions and human zoning decisions require an authenticated role token.
        </p>

        <form class="login-form" @submit.prevent="onSubmit">
          <label class="field">
            <span>Username</span>
            <input v-model="username" class="input" type="text" autocomplete="username" placeholder="e.g. planner" required />
          </label>
          <label class="field">
            <span>Password</span>
            <input v-model="password" class="input" type="password" autocomplete="current-password" placeholder="Password" required />
          </label>
          <div v-if="error" class="login-error" role="alert">{{ error }}</div>
          <button type="submit" class="btn primary" :disabled="submitting">
            {{ submitting ? 'Signing in…' : 'Sign In' }}
          </button>
        </form>

        <div class="demo-roles">
          <div class="dr-title">Demo Evaluation Accounts (Click to Fill)</div>
          <div class="dr-grid">
            <button v-for="acc in demoAccounts" :key="acc.user" type="button" class="dr-btn" @click="fill(acc.user, acc.pass)">
              <b>{{ acc.label }}</b>
              <span class="mono">{{ acc.user }} / {{ acc.pass }}</span>
              <small>{{ acc.scope }}</small>
            </button>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
const auth = useAuth()
const username = ref('')
const password = ref('')
const submitting = ref(false)
const error = ref('')

const demoAccounts = [
  { user: 'viewer', pass: 'viewer123', label: 'Viewer', scope: 'Read-only preview' },
  { user: 'planner', pass: 'planner123', label: 'Planner', scope: 'Dispatch, scenarios, ingest' },
  { user: 'reviewer', pass: 'reviewer123', label: 'Zoning Reviewer', scope: 'Human zoning audit' },
  { user: 'admin', pass: 'admin123', label: 'Admin', scope: 'All permissions' },
]

function fill(u: string, p: string) {
  username.value = u
  password.value = p
  error.value = ''
}

async function onSubmit() {
  error.value = ''
  submitting.value = true
  try {
    await auth.login(username.value.trim(), password.value)
    password.value = ''
  } catch {
    error.value = 'Invalid username or password.'
  } finally {
    submitting.value = false
  }
}

function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape' && auth.loginModalOpen.value) {
    auth.closeLoginModal()
  }
}

onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<style scoped>
.modal-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.45);
  z-index: 900;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
}

.modal-card {
  width: 100%;
  max-width: 440px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  box-shadow: 0 20px 45px rgba(15, 23, 42, 0.22);
  padding: 20px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.modal-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.modal-eyebrow {
  font-size: 10.5px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--brand);
}

.modal-head h2 {
  margin: 2px 0 0;
  font-size: 18px;
  color: var(--ink);
}

.close-btn {
  border: 0;
  background: transparent;
  font-size: 22px;
  line-height: 1;
  color: var(--ink-muted);
  cursor: pointer;
  padding: 2px 6px;
}

.modal-desc {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.45;
  color: var(--ink-secondary);
}

.login-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-secondary);
}

.login-error {
  font-size: 12px;
  color: var(--red);
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  border-radius: var(--radius-md);
  padding: 8px 10px;
}

.demo-roles {
  border-top: 1px solid var(--border);
  padding-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dr-title {
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--ink-muted);
}

.dr-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.dr-btn {
  text-align: left;
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  border-radius: var(--radius-md);
  padding: 8px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 11.5px;
  color: var(--ink);
}

.dr-btn:hover {
  border-color: var(--brand);
  background: var(--brand-soft);
}

.dr-btn span {
  font-size: 10.5px;
  color: var(--brand);
}

.dr-btn small {
  font-size: 10.5px;
  color: var(--ink-muted);
}
</style>
