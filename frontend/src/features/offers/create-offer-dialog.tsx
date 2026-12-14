import * as React from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Loader2, Plus, Save, Trash2 } from 'lucide-react'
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { apiErrorMessage } from '@/lib/api-error'
import { createOffer } from '@/lib/offers-api'
import type { CustomerOffer, UnitOfMeasure } from '@/types/domain'

const UNITS: UnitOfMeasure[] = [
  'STUECK',
  'PACK',
  'KARTON',
  'PALETTE',
  'ROLLE',
  'KILOGRAMM',
  'LITER',
  'METER',
  'QUADRATMETER',
  'NOT_APPLICABLE',
]

interface LineDraft {
  key: string
  position_number: string
  description: string
  quantity: string
  unit: UnitOfMeasure
  cost_unit_price_net: string
  margin_rate: string
  vat_rate: string
}

function isoDateAfterDays(days: number): string {
  const date = new Date()
  date.setDate(date.getDate() + days)
  return date.toISOString().slice(0, 10)
}

function newLine(index: number): LineDraft {
  return {
    key: `offer-line-${Date.now()}-${index}`,
    position_number: String(index),
    description: '',
    quantity: '1',
    unit: 'STUECK',
    cost_unit_price_net: '0.00',
    margin_rate: '0.15',
    vat_rate: '0.19',
  }
}

export function CreateOfferDialog({
  onClose,
  onCreated,
}: {
  onClose: () => void
  onCreated?: (offer: CustomerOffer) => void
}) {
  const queryClient = useQueryClient()
  const [customerName, setCustomerName] = React.useState('')
  const [customerEmail, setCustomerEmail] = React.useState('')
  const [customerReference, setCustomerReference] = React.useState('')
  const [offerNumber, setOfferNumber] = React.useState('')
  const [validUntil, setValidUntil] = React.useState(() => isoDateAfterDays(30))
  const [paymentTerms, setPaymentTerms] = React.useState('')
  const [deliveryTerms, setDeliveryTerms] = React.useState('')
  const [notes, setNotes] = React.useState('')
  const [lines, setLines] = React.useState<LineDraft[]>(() => [newLine(1)])
  const [error, setError] = React.useState<string | null>(null)

  const create = useMutation({
    mutationFn: () => {
      if (!customerName.trim()) throw new Error('Enter the customer name.')
      if (!validUntil) throw new Error('Choose a validity date.')
      const prepared = lines.map((line, index) => {
        if (!line.description.trim()) throw new Error(`Line ${index + 1}: enter a description.`)
        const quantity = Number(line.quantity)
        const cost = Number(line.cost_unit_price_net)
        const margin = Number(line.margin_rate)
        const vat = Number(line.vat_rate)
        if (!Number.isFinite(quantity) || quantity <= 0) {
          throw new Error(`Line ${index + 1}: enter a positive quantity.`)
        }
        if (!Number.isFinite(cost) || cost < 0) {
          throw new Error(`Line ${index + 1}: enter a non-negative supplier cost.`)
        }
        if (!Number.isFinite(margin) || margin < 0 || margin > 5) {
          throw new Error(`Line ${index + 1}: enter a margin between 0 and 5 (e.g. 0.15).`)
        }
        if (!Number.isFinite(vat) || vat < 0 || vat > 1) {
          throw new Error(`Line ${index + 1}: enter a VAT rate between 0 and 1 (e.g. 0.19).`)
        }
        return {
          position_number: line.position_number.trim() || String(index + 1),
          description: line.description.trim(),
          quantity: line.quantity.trim(),
          unit: line.unit,
          cost_unit_price_net: cost.toFixed(4),
          margin_rate: margin.toFixed(4),
          vat_rate: vat.toFixed(4),
        }
      })
      return createOffer({
        customer_name: customerName.trim(),
        ...(offerNumber.trim() ? { offer_number: offerNumber.trim() } : {}),
        ...(customerEmail.trim() ? { customer_contact_email: customerEmail.trim() } : {}),
        ...(customerReference.trim() ? { customer_reference: customerReference.trim() } : {}),
        valid_until: validUntil,
        ...(paymentTerms.trim() ? { payment_terms: paymentTerms.trim() } : {}),
        ...(deliveryTerms.trim() ? { delivery_terms: deliveryTerms.trim() } : {}),
        ...(notes.trim() ? { notes: notes.trim() } : {}),
        margin_rate: (Number(lines[0]?.margin_rate ?? '0.15') || 0).toFixed(4),
        vat_rate: (Number(lines[0]?.vat_rate ?? '0.19') || 0).toFixed(4),
        lines: prepared,
      })
    },
    onSuccess: async (result) => {
      toast.success(`Offer ${result.offer.offer_number} created`, {
        description: 'Standalone DRAFT offer is ready for editing and approval.',
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['offers'] }),
        queryClient.invalidateQueries({ queryKey: ['ops', 'summary'] }),
      ])
      onCreated?.(result.offer)
      onClose()
    },
    onError: (mutationError) => setError(apiErrorMessage(mutationError)),
  })

  const updateLine = (key: string, patch: Partial<LineDraft>): void => {
    setLines((current) =>
      current.map((line) => (line.key === key ? { ...line, ...patch } : line)),
    )
  }

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    setError(null)
    create.mutate()
  }

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-3xl">
        <form className="space-y-4" onSubmit={handleSubmit}>
          <DialogHeader>
            <DialogTitle>Create standalone offer</DialogTitle>
            <DialogDescription>
              Create a DRAFT Angebot directly without a source tender. Totals, VAT and MOQ
              rounding are calculated server-side.
            </DialogDescription>
          </DialogHeader>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="new-offer-customer">Customer name</Label>
              <Input
                id="new-offer-customer"
                value={customerName}
                onChange={(event) => setCustomerName(event.target.value)}
                required
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="new-offer-email">Customer e-mail (optional)</Label>
              <Input
                id="new-offer-email"
                type="email"
                value={customerEmail}
                onChange={(event) => setCustomerEmail(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="new-offer-number">Offer number (optional)</Label>
              <Input
                id="new-offer-number"
                value={offerNumber}
                placeholder="Generated automatically when empty"
                onChange={(event) => setOfferNumber(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="new-offer-reference">Customer reference (optional)</Label>
              <Input
                id="new-offer-reference"
                value={customerReference}
                onChange={(event) => setCustomerReference(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="new-offer-valid-until">Valid until</Label>
              <Input
                id="new-offer-valid-until"
                type="date"
                value={validUntil}
                onChange={(event) => setValidUntil(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="new-offer-payment-terms">Payment terms (optional)</Label>
              <Input
                id="new-offer-payment-terms"
                value={paymentTerms}
                onChange={(event) => setPaymentTerms(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="new-offer-delivery-terms">Delivery terms (optional)</Label>
              <Input
                id="new-offer-delivery-terms"
                value={deliveryTerms}
                onChange={(event) => setDeliveryTerms(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1 sm:col-span-2">
              <Label htmlFor="new-offer-notes">Notes (optional)</Label>
              <Input
                id="new-offer-notes"
                value={notes}
                onChange={(event) => setNotes(event.target.value)}
                disabled={create.isPending}
              />
            </div>
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-sm font-semibold">Offer lines</h3>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setLines((current) => [...current, newLine(current.length + 1)])}
                disabled={create.isPending}
              >
                <Plus />
                Add line
              </Button>
            </div>
            {lines.map((line, index) => (
              <div
                key={line.key}
                className="grid gap-2 rounded-md border border-border p-3 sm:grid-cols-12"
              >
                <div className="space-y-1 sm:col-span-1">
                  <Label htmlFor={`${line.key}-pos`}>Pos. {index + 1}</Label>
                  <Input
                    id={`${line.key}-pos`}
                    value={line.position_number}
                    onChange={(event) =>
                      updateLine(line.key, { position_number: event.target.value })
                    }
                    disabled={create.isPending}
                  />
                </div>
                <div className="space-y-1 sm:col-span-4">
                  <Label htmlFor={`${line.key}-desc`}>Description {index + 1}</Label>
                  <Input
                    id={`${line.key}-desc`}
                    value={line.description}
                    onChange={(event) => updateLine(line.key, { description: event.target.value })}
                    disabled={create.isPending}
                  />
                </div>
                <div className="space-y-1 sm:col-span-2">
                  <Label htmlFor={`${line.key}-qty`}>Quantity {index + 1}</Label>
                  <Input
                    id={`${line.key}-qty`}
                    inputMode="decimal"
                    value={line.quantity}
                    onChange={(event) => updateLine(line.key, { quantity: event.target.value })}
                    disabled={create.isPending}
                  />
                </div>
                <div className="space-y-1 sm:col-span-2">
                  <Label htmlFor={`${line.key}-unit`}>Unit {index + 1}</Label>
                  <Select
                    value={line.unit}
                    onValueChange={(value) => updateLine(line.key, { unit: value as UnitOfMeasure })}
                    disabled={create.isPending}
                  >
                    <SelectTrigger id={`${line.key}-unit`}>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {UNITS.map((unit) => (
                        <SelectItem key={unit} value={unit}>
                          {unit}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-1 sm:col-span-1">
                  <Label htmlFor={`${line.key}-cost`}>Cost {index + 1}</Label>
                  <Input
                    id={`${line.key}-cost`}
                    inputMode="decimal"
                    value={line.cost_unit_price_net}
                    onChange={(event) =>
                      updateLine(line.key, { cost_unit_price_net: event.target.value })
                    }
                    disabled={create.isPending}
                  />
                </div>
                <div className="space-y-1 sm:col-span-1">
                  <Label htmlFor={`${line.key}-margin`}>Margin {index + 1}</Label>
                  <Input
                    id={`${line.key}-margin`}
                    inputMode="decimal"
                    value={line.margin_rate}
                    onChange={(event) =>
                      updateLine(line.key, { margin_rate: event.target.value })
                    }
                    disabled={create.isPending}
                  />
                </div>
                <div className="space-y-1 sm:col-span-1">
                  <Label htmlFor={`${line.key}-vat`}>VAT {index + 1}</Label>
                  <Input
                    id={`${line.key}-vat`}
                    inputMode="decimal"
                    value={line.vat_rate}
                    onChange={(event) => updateLine(line.key, { vat_rate: event.target.value })}
                    disabled={create.isPending}
                  />
                </div>
                <div className="flex items-end sm:col-span-1">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    aria-label={`Remove offer line ${index + 1}`}
                    onClick={() =>
                      setLines((current) =>
                        current.length > 1
                          ? current.filter((item) => item.key !== line.key)
                          : current,
                      )
                    }
                    disabled={create.isPending || lines.length === 1}
                  >
                    <Trash2 />
                  </Button>
                </div>
              </div>
            ))}
          </div>

          {error !== null ? (
            <p role="alert" className="rounded-md border border-destructive/40 bg-destructive/10 p-2 text-sm text-destructive">
              {error}
            </p>
          ) : null}

          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={create.isPending}>
              Cancel
            </Button>
            <Button type="submit" disabled={create.isPending}>
              {create.isPending ? <Loader2 className="animate-spin" /> : <Save />}
              Create draft offer
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
