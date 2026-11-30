import { useQuery } from '@tanstack/react-query'
import { AlertTriangle } from 'lucide-react'

import { fetchInvoiceSellerProfile } from '@/lib/invoices-api'
import { cn } from '@/lib/utils'

/**
 * Persistent configuration warning shown before an operator can issue an
 * official invoice. It intentionally uses `role="status"` rather than an
 * assertive alert: the state is important but not time-critical.
 */
export function InvoiceSellerWarning({
  enabled = true,
  className,
}: {
  enabled?: boolean
  className?: string
}) {
  const profile = useQuery({
    queryKey: ['invoices', 'seller-profile'],
    queryFn: fetchInvoiceSellerProfile,
    enabled,
    staleTime: 60_000,
  })

  if (!profile.data || profile.data.complete) {
    return null
  }

  return (
    <div
      role="status"
      className={cn(
        'flex items-start gap-2 rounded-md border border-warning/40 bg-warning/10 p-3',
        className,
      )}
    >
      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
      <div className="space-y-1">
        <p className="text-sm font-medium">Official invoice generation is blocked</p>
        <p className="text-xs text-muted-foreground">
          Missing configuration:{' '}
          <span className="font-mono">{profile.data.missing_fields.join(', ')}</span>
        </p>
        <p className="text-xs text-muted-foreground">
          Set {profile.data.required_fields.join(', ')} in <code>.env</code> and restart the API.
          Until then, XRechnung and ZUGFeRD generation and standard invoice finalization are
          blocked. Approving an offer without issuing an invoice still works.
        </p>
      </div>
    </div>
  )
}
