export interface AuthUser {
  id: string
  username: string
  display_name: string
  role: 'viewer' | 'planner' | 'zoning_reviewer' | 'admin' | string
  permissions: string[]
}

const TOKEN_KEY = 'fnp_auth_token'
const USER_KEY = 'fnp_auth_user'

export function useAuth() {
  const config = useRuntimeConfig()
  const base = (config.public.apiBase as string).replace(/\/+$/, '')

  const token = useState<string | null>('fnp_token', () => null)
  const user = useState<AuthUser | null>('fnp_user', () => null)
  const loginModalOpen = useState<boolean>('fnp_login_modal', () => false)
  const hydrated = useState<boolean>('fnp_auth_hydrated', () => false)

  function hydrate() {
    if (hydrated.value || !import.meta.client) return
    hydrated.value = true
    try {
      const savedToken = localStorage.getItem(TOKEN_KEY)
      const savedUser = localStorage.getItem(USER_KEY)
      if (savedToken && savedUser) {
        token.value = savedToken
        user.value = JSON.parse(savedUser) as AuthUser
      }
    } catch {
      clearSession()
    }
  }

  function clearSession() {
    token.value = null
    user.value = null
    if (import.meta.client) {
      localStorage.removeItem(TOKEN_KEY)
      localStorage.removeItem(USER_KEY)
    }
  }

  async function login(username: string, password: string): Promise<AuthUser> {
    const res = await $fetch<{ access_token: string; token_type: string; expires_in_seconds: number; user: AuthUser }>(
      `${base}/api/v1/auth/login`,
      {
        method: 'POST',
        body: { username, password },
      },
    )
    token.value = res.access_token
    user.value = res.user
    if (import.meta.client) {
      localStorage.setItem(TOKEN_KEY, res.access_token)
      localStorage.setItem(USER_KEY, JSON.stringify(res.user))
    }
    loginModalOpen.value = false
    return res.user
  }

  function logout() {
    clearSession()
  }

  async function refreshMe(): Promise<AuthUser | null> {
    hydrate()
    if (!token.value) return null
    try {
      const res = await $fetch<{ user: AuthUser }>(`${base}/api/v1/auth/me`, {
        headers: { Authorization: `Bearer ${token.value}` },
      })
      user.value = res.user
      if (import.meta.client) {
        localStorage.setItem(USER_KEY, JSON.stringify(res.user))
      }
      return res.user
    } catch {
      clearSession()
      return null
    }
  }

  function authHeaders(): Record<string, string> {
    hydrate()
    return token.value ? { Authorization: `Bearer ${token.value}` } : {}
  }

  const canPlan = computed(() => user.value?.role === 'planner' || user.value?.role === 'admin')
  const canReviewZoning = computed(() => user.value?.role === 'zoning_reviewer' || user.value?.role === 'admin')

  return {
    token,
    user,
    loginModalOpen,
    canPlan,
    canReviewZoning,
    hydrate,
    login,
    logout,
    refreshMe,
    authHeaders,
    openLoginModal: () => { loginModalOpen.value = true },
    closeLoginModal: () => { loginModalOpen.value = false },
  }
}
