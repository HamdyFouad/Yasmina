import * as React from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Loader2, Save } from 'lucide-react'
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
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { apiErrorMessage } from '@/lib/api-error'
import { updateDraftOffer } from '@/lib/offers-api'
import { formatCurrency, formatPercent } from '@/lib/utils'
import type { CustomerOffer, OfferLineUpdateRequest } from '@/types/domain'

interface LineDraft {
  lineId: string
  position: string
  description: string
  quantity: string
  margin: string
  vat: string
  cost: string
}

function percentInput(value: string): string {
  const amount = Number.parseFloat(value)
  return Number.isFinite(amount) ? (amount * 100).toFixed(2) : '0.00'
}

/** Client-side preview only; the server recalculates the authoritative totals. */
function previewLine(line: LineDraft): { unitPrice: string; total: string } {
  const quantity = Number.parseFloat(line.quantity)
  const margin = Number.parseFloat(line.margin) / 100
  const cost = Number.parseFloat(line.cost)
  if (!Number.isFinite(quantity) || !Number.isFinite(margin) || !Number.isFinite(cost)) {
    return { unitPrice: '0.0000', total: '0.00' }
  }
  const unitPrice = cost * (1 + margin)
  return {
    unitPrice: unitPrice.toFixed(4),
    total: (quantity * unitPrice).toFixed(2),
  }
}

export function EditOfferDialog({
  offer,
  onClose,
  onSaved,
}: {
  offer: CustomerOffer
  onClose: () => void
  onSaved: (offer: CustomerOffer) => void
}) {
  const queryClient = useQueryClient()
  const freightLine = offer.lines.find((line) => line.position_number === 'FREIGHT')
  const palletLine = offer.lines.find((line) => line.position_number === 'PALLET')
  const [customerName, setCustomerName] = React.useState(offer.customer_name)
  const [customerEmail, setCustomerEmail] = React.useState(offer.customer_contact_email ?? '')
  const [validUntil, setValidUntil] = React.useState(offer.valid_until)
  const [freight, setFreight] = React.useState(freightLine?.unit_price_net ?? '0.00')
  const [palletUnit, setPalletUnit] = React.useState(palletLine?.unit_price_net ?? '0.00')
  const [palletCount, setPalletCount] = React.useState(palletLine?.quantity ?? '0')
  const [lines, setLines] = React.useState<LineDraft[]>(() =>
    offer.lines
      .filter((line) => line.position_number !== 'FREIGHT' && line.position_number !== 'PALLET')
      .map((line) => ({
        lineId: line.id,
        position: line.position_number,
        description: line.description,
        quantity: line.quantity,
        margin: percentInput(line.margin_rate),
        vat: percentInput(line.vat_rate),
        cost: line.cost_unit_price_net,
      })),
  )
  const [error, setError] = React.useState<string | null>(null)

  const updateLine = (lineId: string, patch: Partial<LineDraft>): void => {
    setLines((current) =>
      current.map((line) => (line.lineId === lineId ? { ...line, ...patch } : line)),
    )
  }

  const save = useMutation({
    mutationFn: async () => {
      const linePayload: OfferLineUpdateRequest[] = lines.map((line) => ({
        line_id: line.lineId,
        position_number: line.position,
        margin_rate: (Number.parseFloat(line.margin) / 100).toFixed(4),
        vat_rate: (Number.parseFloat(line.vat) / 100).toFixed(4),
        quantity: line.quantity,
      }))
      const parsedPallets = Number.parseInt(palletCount, 10)
      return updateDraftOffer(offer.id, {
        customer_name: customerName.trim(),
        customer_contact_email: customerEmail.trim() || null,
        valid_until: validUntil,
        freight_flat_net: freight,
        pallet_unit_net: palletUnit,
        pallet_count: Number.isFinite(parsedPallets) ? Math.max(0, parsedPallets) : 0,
        lines: linePayload,
      })
    },
    onSuccess: async (result) => {
      toast.success('Draft offer updated', {
        description: `${result.offer.offer_number} · ${formatCurrency(result.offer.total_gross, result.offer.currency)}`,
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['offers'] }),
        queryClient.invalidateQueries({ queryKey: ['offer', offer.id] }),
      ])
      onSaved(result.offer)
      onClose()
    },
    onError: (mutationError) => setError(apiErrorMessage(mutationError)),
  })

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Edit draft offer {offer.offer_number}</DialogTitle>
          <DialogDescription>
            Only DRAFT offers can be edited. Totals, VAT and unit prices are recalculated
            deterministically by the server.
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <Label htmlFor="edit-offer-customer">Customer name</Label>
            <Input
              id="edit-offer-customer"
              value={customerName}
              onChange={(event) => setCustomerName(event.target.value)}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="edit-offer-email">Customer e-mail</Label>
            <Input
              id="edit-offer-email"
              type="email"
              value={customerEmail}
              onChange={(event) => setCustomerEmail(event.target.value)}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="edit-offer-valid">Valid until</Label>
            <Input
              id="edit-offer-valid"
              type="date"
              value={validUntil}
              onChange={(event) => setValidUntil(event.target.value)}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="edit-offer-freight">Freight (flat, net)</Label>
            <Input
              id="edit-offer-freight"
              inputMode="decimal"
              value={freight}
              onChange={(event) => setFreight(event.target.value)}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="edit-offer-pallet-unit">Pallet unit (net)</Label>
            <Input
              id="edit-offer-pallet-unit"
              inputMode="decimal"
              value={palletUnit}
              onChange={(event) => setPalletUnit(event.target.value)}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="edit-offer-pallet-count">Pallet count</Label>
            <Input
              id="edit-offer-pallet-count"
              inputMode="numeric"
              value={palletCount}
              onChange={(event) => setPalletCount(event.target.value)}
            />
          </div>
        </div>

        <div className="mt-4 overflow-x-auto rounded-md border border-border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Pos.</TableHead>
                <TableHead>Description</TableHead>
                <TableHead>Qty</TableHead>
                <TableHead>Margin %</TableHead>
                <TableHead>VAT %</TableHead>
                <TableHead className="text-right">Unit price</TableHead>
                <TableHead className="text-right">Total</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {lines.map((line) => {
                const preview = previewLine(line)
                return (
                  <TableRow key={line.lineId}>
                    <TableCell className="text-xs">{line.position}</TableCell>
                    <TableCell className="min-w-40 text-xs">{line.description}</TableCell>
                    <TableCell>
                      <Input
                        aria-label={`Quantity for ${line.position}`}
                        className="h-8 w-24"
                        value={line.quantity}
                        onChange={(event) =>
                          updateLine(line.lineId, { quantity: event.target.value })
                        }
                      />
                    </TableCell>
                    <TableCell>
                      <Input
                        aria-label={`Margin for ${line.position}`}
                        className="h-8 w-20"
                        value={line.margin}
                        onChange={(event) =>
                          updateLine(line.lineId, { margin: event.target.value })
                        }
                      />
                    </TableCell>
                    <TableCell>
                      <Input
                        aria-label={`VAT for ${line.position}`}
                        className="h-8 w-20"
                        value={line.vat}
                        onChange={(event) => updateLine(line.lineId, { vat: event.target.value })}
                      />
                    </TableCell>
                    <TableCell className="text-right text-xs">
                      {formatCurrency(preview.unitPrice, offer.currency)}
                    </TableCell>
                    <TableCell className="text-right text-xs">
                      {formatCurrency(preview.total, offer.currency)}
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        </div>
        <p className="text-xs text-muted-foreground">
          Current VAT split:{' '}
          {[
            ...new Set(
              lines.map((line) =>
                formatPercent((Number.parseFloat(line.vat) / 100 || 0).toFixed(4)),
              ),
            ),
          ].join(', ')}
          .
        </p>

        {error !== null ? (
          <p role="alert" className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-xs text-destructive">
            {error}
          </p>
        ) : null}

        <DialogFooter>
          <Button type="button" variant="outline" onClick={onClose} disabled={save.isPending}>
            Cancel
          </Button>
          <Button type="submit" onClick={() => save.mutate()} disabled={save.isPending}>
            {save.isPending ? <Loader2 className="animate-spin" /> : <Save />}
            Save draft
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
