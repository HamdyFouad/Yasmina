import * as React from 'react'
import { useQueryClient } from '@tanstack/react-query'

import {
  fetchMe,
  login as loginRequest,
  logout as logoutRequest,
  logoutAll as logoutAllRequest,
  restoreSession,
} from '@/lib/auth-api'
import { SESSION_EXPIRED_EVENT } from '@/lib/api-client'
import { clearSession } from '@/lib/token-store'
import type { LoginRequest, MeResponse, Role, SessionStatus } from '@/types/auth'

interface AuthContextValue {
  status: SessionStatus
  user: MeResponse | null
  roles: Role[]
  isAuthenticated: boolean
  login: (credentials: LoginRequest) => Promise<void>
  logout: () => Promise<void>
  signOutEverywhere: () => Promise<void>
  refreshUser: () => Promise<void>
  hasRole: (...roles: Role[]) => boolean
}

const AuthContext = React.createContext<AuthContextValue | null>(null)

function rolesKey(roles: readonly Role[]): string {
  return [...roles].sort().join(',')
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const queryClient = useQueryClient()
  const [status, setStatus] = React.useState<SessionStatus>('loading')
  const [user, setUser] = React.useState<MeResponse | null>(null)

  React.useEffect(() => {
    let cancelled = false

    const bootstrap = async (): Promise<void> => {
      try {
        const me = await restoreSession()
        if (!cancelled) {
          setUser(me)
          setStatus('authenticated')
        }
      } catch {
        if (!cancelled) {
          clearSession()
          queryClient.clear()
          setUser(null)
          setStatus('unauthenticated')
        }
      }
    }

    void bootstrap()
    return () => {
      cancelled = true
    }
  }, [queryClient])

  React.useEffect(() => {
    const onSessionExpired = (): void => {
      queryClient.clear()
      setUser(null)
      setStatus('unauthenticated')
    }
    window.addEventListener(SESSION_EXPIRED_EVENT, onSessionExpired)
    return () => {
      window.removeEventListener(SESSION_EXPIRED_EVENT, onSessionExpired)
    }
  }, [queryClient])

  const login = React.useCallback(
    async (credentials: LoginRequest): Promise<void> => {
      await loginRequest(credentials)
      const me = await fetchMe()
      queryClient.clear()
      setUser(me)
      setStatus('authenticated')
    },
    [queryClient],
  )

  const logout = React.useCallback(async (): Promise<void> => {
    try {
      await logoutRequest()
    } finally {
      queryClient.clear()
      setUser(null)
      setStatus('unauthenticated')
    }
  }, [queryClient])

  const signOutEverywhere = React.useCallback(async (): Promise<void> => {
    try {
      await logoutAllRequest()
    } finally {
      clearSession()
      queryClient.clear()
      setUser(null)
      setStatus('unauthenticated')
    }
  }, [queryClient])

  const refreshUser = React.useCallback(async (): Promise<void> => {
    try {
      const me = await fetchMe()
      if (
        user !== null &&
        (user.subject !== me.subject || rolesKey(user.roles) !== rolesKey(me.roles))
      ) {
        queryClient.clear()
      }
      setUser(me)
    } catch {
      // Keep the current session; a 401 is handled by the API client.
    }
  }, [queryClient, user])

  const roles = React.useMemo<Role[]>(() => user?.roles ?? [], [user])

  const hasRole = React.useCallback(
    (...required: Role[]): boolean => {
      if (roles.includes('admin')) {
        return true
      }
      return required.some((role) => roles.includes(role))
    },
    [roles],
  )

  const value = React.useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      roles,
      isAuthenticated: status === 'authenticated',
      login,
      logout,
      signOutEverywhere,
      refreshUser,
      hasRole,
    }),
    [status, user, roles, login, logout, signOutEverywhere, refreshUser, hasRole],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthContextValue {
  const context = React.useContext(AuthContext)
  if (context === null) {
    throw new Error('useAuth must be used inside <AuthProvider>.')
  }
  return context
}
