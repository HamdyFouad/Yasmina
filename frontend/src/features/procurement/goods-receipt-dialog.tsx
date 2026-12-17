import * as React from 'react'
import { useMutation } from '@tanstack/react-query'
import { Loader2, PackageCheck } from 'lucide-react'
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
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { apiErrorMessage } from '@/lib/api-error'
import { recordGoodsReceipt } from '@/lib/procurement-api'
import { formatDate } from '@/lib/utils'
import type { PurchaseOrder } from '@/types/domain'

function remainingQuantity(ordered: string, received: string): number {
  const difference = Number(ordered) - Number(received)
  return Number.isFinite(difference) && difference > 0 ? difference : 0
}

export function GoodsReceiptDialog({
  purchaseOrder,
  onClose,
  onRecorded,
}: {
  purchaseOrder: PurchaseOrder
  onClose: () => void
  onRecorded: (order: PurchaseOrder) => void
}) {
  const [quantities, setQuantities] = React.useState<Record<string, string>>(() =>
    Object.fromEntries(
      purchaseOrder.lines
        .map((line) => ({
          id: line.id,
          remaining: remainingQuantity(line.quantity, line.received_quantity),
        }))
        .filter((line) => line.remaining > 0)
        .map((line) => [line.id, String(line.remaining)]),
    ),
  )
  const [deliveryDate, setDeliveryDate] = React.useState(() => new Date().toISOString().slice(0, 10))
  const [note, setNote] = React.useState('')
  const [error, setError] = React.useState<string | null>(null)

  const mutation = useMutation({
    mutationFn: () => {
      const lines = purchaseOrder.lines
        .map((line) => ({
          purchase_order_line_id: line.id,
          received_quantity: (quantities[line.id] ?? '').trim(),
          remaining: remainingQuantity(line.quantity, line.received_quantity),
          lineNumber: line.line_number,
        }))
        .filter((line) => line.received_quantity !== '')
        .map((line) => {
          const value = Number(line.received_quantity)
          if (Number.isNaN(value) || value <= 0) {
            throw new Error(`Line ${line.lineNumber}: enter a positive received quantity.`)
          }
          if (value > line.remaining + 0.0001) {
            throw new Error(
              `Line ${line.lineNumber}: received quantity exceeds the open quantity (${line.remaining}).`,
            )
          }
          return {
            purchase_order_line_id: line.purchase_order_line_id,
            received_quantity: line.received_quantity,
          }
        })
      if (lines.length === 0) {
        throw new Error('Enter at least one received quantity.')
      }
      return recordGoodsReceipt(purchaseOrder.id, {
        lines,
        ...(deliveryDate ? { delivery_date: deliveryDate } : {}),
        ...(note.trim() ? { note: note.trim() } : {}),
      })
    },
    onSuccess: (order) => {
      toast.success(`Goods receipt recorded for ${order.po_number}`, {
        description: `Status: ${order.status}`,
      })
      onRecorded(order)
      onClose()
    },
    onError: (mutationError) => {
      setError(apiErrorMessage(mutationError))
    },
  })

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    setError(null)
    try {
      mutation.mutate()
    } catch (validationError) {
      setError(
        validationError instanceof Error ? validationError.message : 'Invalid goods receipt.',
      )
    }
  }

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <form className="space-y-4" onSubmit={handleSubmit}>
          <DialogHeader>
            <DialogTitle>Record goods receipt / Wareneingang</DialogTitle>
            <DialogDescription>
              {purchaseOrder.po_number} · {purchaseOrder.supplier_name} · expected{' '}
              {formatDate(purchaseOrder.expected_delivery_date)}
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-2">
            {purchaseOrder.lines.map((line) => {
              const remaining = remainingQuantity(line.quantity, line.received_quantity)
              return (
                <div
                  key={line.id}
                  className="grid gap-2 rounded-md border border-border p-3 sm:grid-cols-[1fr_150px] sm:items-center"
                >
                  <div>
                    <p className="text-sm font-medium">
                      {line.line_number}. {line.description}
                    </p>
                    <p className="text-xs text-muted-foreground">
                      Ordered {line.quantity} {line.unit} · received {line.received_quantity} ·
                      open {remaining}
                    </p>
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor={`receipt-${line.id}`}>Received quantity</Label>
                    <Input
                      id={`receipt-${line.id}`}
                      inputMode="decimal"
                      aria-label={`Received quantity for line ${line.line_number}`}
                      value={quantities[line.id] ?? ''}
                      onChange={(event) =>
                        setQuantities((current) => ({
                          ...current,
                          [line.id]: event.target.value,
                        }))
                      }
                      disabled={mutation.isPending || remaining <= 0}
                    />
                  </div>
                </div>
              )
            })}
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="receipt-delivery-date">Delivery date</Label>
              <Input
                id="receipt-delivery-date"
                type="date"
                value={deliveryDate}
                onChange={(event) => setDeliveryDate(event.target.value)}
                disabled={mutation.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="receipt-note">Note (optional)</Label>
              <Input
                id="receipt-note"
                value={note}
                maxLength={2000}
                placeholder="e.g. delivery note 12345, 2 pallets"
                onChange={(event) => setNote(event.target.value)}
                disabled={mutation.isPending}
              />
            </div>
          </div>

          {error !== null ? (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          ) : null}

          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={mutation.isPending}>
              Cancel
            </Button>
            <Button type="submit" disabled={mutation.isPending}>
              {mutation.isPending ? <Loader2 className="animate-spin" /> : <PackageCheck />}
              Record receipt
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
