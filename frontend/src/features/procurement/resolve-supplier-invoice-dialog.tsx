import * as React from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, Loader2, XCircle } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { apiErrorMessage } from '@/lib/api-error'
import { resolveSupplierInvoice } from '@/lib/procurement-api'
import { formatCurrency } from '@/lib/utils'
import type { SupplierInvoice } from '@/types/domain'

export function ResolveSupplierInvoiceDialog({
  invoice,
  resolution,
  onClose,
  onResolved,
}: {
  invoice: SupplierInvoice
  resolution: 'approve' | 'reject'
  onClose: () => void
  onResolved: (invoice: SupplierInvoice) => void
}) {
  const queryClient = useQueryClient()
  const [note, setNote] = React.useState('')
  const [error, setError] = React.useState<string | null>(null)
  const isApprove = resolution === 'approve'
  const label = isApprove ? 'Approve variance' : 'Reject invoice'

  const resolve = useMutation({
    mutationFn: () => resolveSupplierInvoice(invoice.id, resolution, { note: note.trim() }),
    onSuccess: async (updated) => {
      toast.success(`Supplier invoice ${updated.invoice_number} ${isApprove ? 'approved' : 'rejected'}`, {
        description: `${updated.po_number} · ${formatCurrency(updated.variance_net, updated.currency)} variance resolved.`,
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['procurement'] }),
        queryClient.invalidateQueries({ queryKey: ['ops'] }),
      ])
      onResolved(updated)
      onClose()
    },
    onError: (mutationError) => setError(apiErrorMessage(mutationError)),
  })

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>
            {isApprove ? 'Approve' : 'Reject'} supplier invoice {invoice.invoice_number}?
          </DialogTitle>
          <DialogDescription>
            {invoice.supplier_name} · {invoice.po_number} · variance{' '}
            {formatCurrency(invoice.variance_net, invoice.currency)}. The resolution and note are
            written to the audit log.
          </DialogDescription>
        </DialogHeader>

        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault()
            setError(null)
            if (note.trim().length < 3) {
              setError('Enter a resolution note of at least 3 characters.')
              return
            }
            resolve.mutate()
          }}
        >
          <div className="flex flex-wrap gap-1">
            {invoice.exception_codes.map((code) => (
              <span
                key={code}
                className="rounded-full border border-destructive/30 bg-destructive/10 px-2 py-0.5 font-mono text-[10px] text-destructive"
              >
                {code}
              </span>
            ))}
          </div>
          <div className="space-y-1">
            <Label htmlFor="supplier-invoice-resolution-note">Resolution note</Label>
            <Textarea
              id="supplier-invoice-resolution-note"
              rows={4}
              value={note}
              onChange={(event) => setNote(event.target.value)}
              placeholder={
                isApprove
                  ? 'e.g. Supplier confirmed the new unit price in writing.'
                  : 'e.g. Invoice returned to supplier for correction.'
              }
              required
              minLength={3}
              maxLength={2000}
            />
          </div>
          {error !== null ? (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          ) : null}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={resolve.isPending}>
              Cancel
            </Button>
            <Button
              type="submit"
              variant={isApprove ? 'default' : 'destructive'}
              disabled={resolve.isPending}
            >
              {resolve.isPending ? (
                <Loader2 className="animate-spin" />
              ) : isApprove ? (
                <CheckCircle2 />
              ) : (
                <XCircle />
              )}
              {label}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
