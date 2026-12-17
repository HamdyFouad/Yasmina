import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { fetchEmailSyncStatus, syncEmailAccount } from '@/lib/email-accounts-api'

const AUTO_SYNC_MS = 120_000

function isDue(lastSyncedAt: string | null, now: number): boolean {
  if (lastSyncedAt === null) {
    return true
  }
  const parsed = Date.parse(lastSyncedAt)
  return Number.isNaN(parsed) || now - parsed >= AUTO_SYNC_MS
}

function throttleKey(accountId: string): string {
  return `yasmina:email-auto-sync:${accountId}`
}

function throttled(accountId: string, now: number): boolean {
  if (typeof window === 'undefined') {
    return false
  }
  try {
    const previous = Number(window.sessionStorage.getItem(throttleKey(accountId)) ?? '0')
    if (Number.isFinite(previous) && now - previous < AUTO_SYNC_MS) {
      return true
    }
    window.sessionStorage.setItem(throttleKey(accountId), String(now))
    return false
  } catch {
    return false
  }
}

/**
 * Refresh stale mailboxes once when a mail view opens. Manual "Sync Now"
 * remains available; this only fills the two-minute freshness gap.
 */
export function useAutoEmailSync(enabled: boolean): void {
  const queryClient = useQueryClient()
  const attempted = React.useRef(false)
  const status = useQuery({
    queryKey: ['email-accounts', 'sync-status'],
    queryFn: fetchEmailSyncStatus,
    enabled,
    staleTime: 30_000,
  })
  const sync = useMutation({
    mutationFn: syncEmailAccount,
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['email-accounts'] }),
        queryClient.invalidateQueries({ queryKey: ['email-messages'] }),
        queryClient.invalidateQueries({ queryKey: ['supplier-quotes'] }),
        queryClient.invalidateQueries({ queryKey: ['offers'] }),
        queryClient.invalidateQueries({ queryKey: ['ops', 'notifications'] }),
      ])
    },
  })

  const accounts = status.data?.accounts
  const syncAccount = sync.mutateAsync

  React.useEffect(() => {
    if (!enabled || attempted.current || accounts === undefined) {
      return
    }
    const now = Date.now()
    const due = accounts.filter(
      (account) =>
        account.status === 'active' &&
        isDue(account.last_synced_at, now) &&
        !throttled(account.id, now),
    )
    if (due.length === 0) {
      return
    }
    attempted.current = true
    void (async () => {
      for (const account of due) {
        try {
          await syncAccount(account.id)
        } catch {
          // A manual Sync Now remains available and surfaces the error.
        }
      }
    })()
  }, [accounts, enabled, syncAccount])
}
