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
import type {
  CustomerOffer,
  MarginMode,
  OfferLineCreateRequest,
  OfferLineUpdateRequest,
  UnitOfMeasure,
} from '@/types/domain'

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
  lineId: string | null
  position: string
  description: string
  quantity: string
  unit: UnitOfMeasure
  cost: string
  margin: string
  discount: string
  vat: string
  marginMode: MarginMode
  unitPrice: string
  unitPriceEdited: boolean
  discountEdited: boolean
  isNew: boolean
}

function percentInput(value: string): string {
  const amount = Number.parseFloat(value)
  return Number.isFinite(amount) ? (amount * 100).toFixed(2) : '0.00'
}

function formatChargeInput(value: string | null | undefined): string {
  if (value === null || value === undefined || value.trim() === '') {
    return '0.00'
  }
  const amount = Number.parseFloat(value.trim().replace(',', '.'))
  return Number.isFinite(amount) && amount >= 0 ? amount.toFixed(2) : '0.00'
}

function parseChargeInput(raw: string, label: string): string {
  const normalized = raw.trim().replace(',', '.')
  if (!/^\d+(?:\.\d{1,2})?$/.test(normalized)) {
    throw new Error(`${label} must be a non-negative amount with up to two decimals.`)
  }
  return Number.parseFloat(normalized).toFixed(2)
}

function parseDecimalInput(raw: string): number | null {
  const normalized = raw.trim().replace(',', '.')
  if (!/^-?\d+(\.\d+)?$/.test(normalized)) {
    return null
  }
  const value = Number(normalized)
  return Number.isFinite(value) ? value : null
}

function computeUnitPrice(line: LineDraft): number {
  const cost = parseDecimalInput(line.cost)
  const marginPercent = parseDecimalInput(line.margin)
  const discountPercent = parseDecimalInput(line.discount)
  if (cost === null || marginPercent === null || discountPercent === null) {
    return Number.NaN
  }
  const margin = marginPercent / 100
  const discount = discountPercent / 100
  if (line.marginMode === 'gross') {
    if (margin >= 1) {
      return Number.NaN
    }
    return (cost / (1 - margin)) * (1 - discount)
  }
  return cost * (1 + margin) * (1 - discount)
}

/** Client-side preview only; the server recalculates the authoritative totals. */
function previewLine(line: LineDraft): { unitPrice: number; total: number } {
  const quantity = parseDecimalInput(line.quantity)
  const typedPrice = parseDecimalInput(line.unitPrice)
  const computed = line.unitPriceEdited ? typedPrice : computeUnitPrice(line)
  if (quantity === null || computed === null || !Number.isFinite(computed)) {
    return { unitPrice: 0, total: 0 }
  }
  return { unitPrice: computed, total: quantity * computed }
}

function lineToDraft(line: CustomerOffer['lines'][number]): LineDraft {
  return {
    key: line.id,
    lineId: line.id,
    position: line.position_number,
    description: line.description,
    quantity: line.quantity,
    unit: line.unit,
    cost: line.cost_unit_price_net,
    margin: percentInput(line.margin_rate),
    discount: percentInput(line.discount_rate ?? '0.0000'),
    vat: percentInput(line.vat_rate),
    marginMode: line.margin_mode ?? 'markup',
    unitPrice: line.unit_price_net,
    unitPriceEdited: false,
    discountEdited: false,
    isNew: false,
  }
}

function newLineDraft(index: number, existingPositions: ReadonlySet<string>): LineDraft {
  let candidate = String(index)
  let suffix = index
  while (existingPositions.has(candidate)) {
    suffix += 1
    candidate = String(suffix)
  }
  return {
    key: `new-offer-line-${Date.now()}-${index}`,
    lineId: null,
    position: candidate,
    description: '',
    quantity: '1',
    unit: 'STUECK',
    cost: '0.00',
    margin: '15.00',
    discount: '0.00',
    vat: '19.00',
    marginMode: 'markup',
    unitPrice: '0.0000',
    unitPriceEdited: false,
    discountEdited: false,
    isNew: true,
  }
}

function parsePercent(
  raw: string,
  {
    allowZero,
    strictBelowHundred = false,
    max = 100,
  }: { allowZero: boolean; strictBelowHundred?: boolean; max?: number },
): number | null {
  const normalized = raw.trim().replace(',', '.')
  if (!/^\d+(?:\.\d{1,4})?$/.test(normalized)) {
    return null
  }
  const value = Number.parseFloat(normalized)
  if (!Number.isFinite(value) || (!allowZero && value === 0)) {
    return null
  }
  if (value > max || (strictBelowHundred && value >= 100)) {
    return null
  }
  return value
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
  const [freight, setFreight] = React.useState(() =>
    formatChargeInput(freightLine?.unit_price_net),
  )
  const [palletUnit, setPalletUnit] = React.useState(() =>
    formatChargeInput(palletLine?.unit_price_net),
  )
  const [palletCount, setPalletCount] = React.useState(() =>
    palletLine === undefined ? '0' : String(Math.max(0, Number.parseInt(palletLine.quantity, 10) || 0)),
  )
  const [lines, setLines] = React.useState<LineDraft[]>(() =>
    offer.lines
      .filter((line) => line.position_number !== 'FREIGHT' && line.position_number !== 'PALLET')
      .map(lineToDraft),
  )
  const [removedLineIds, setRemovedLineIds] = React.useState<string[]>([])
  const [error, setError] = React.useState<string | null>(null)

  const updateLine = (key: string, patch: Partial<LineDraft>): void => {
    setLines((current) =>
      current.map((line) => (line.key === key ? { ...line, ...patch } : line)),
    )
  }

  const recalculateUnitPrice = (line: LineDraft, patch: Partial<LineDraft>): LineDraft => {
    const updated = { ...line, ...patch, unitPriceEdited: false }
    const computed = computeUnitPrice(updated)
    return {
      ...updated,
      unitPrice: Number.isFinite(computed) ? computed.toFixed(4) : line.unitPrice,
    }
  }

  const addLine = (): void => {
    setLines((current) => {
      const positions = new Set(current.map((line) => line.position))
      return [...current, newLineDraft(current.length + 1, positions)]
    })
  }

  const removeLine = (line: LineDraft): void => {
    if (lines.length <= 1) {
      return
    }
    if (line.lineId !== null) {
      setRemovedLineIds((current) =>
        current.includes(line.lineId as string) ? current : [...current, line.lineId as string],
      )
    }
    setLines((current) => current.filter((entry) => entry.key !== line.key))
  }

  const save = useMutation({
    mutationFn: async () => {
      const uniquePositions = new Set<string>()
      const linePayload: OfferLineUpdateRequest[] = []
      const addPayload: OfferLineCreateRequest[] = []
      let lineNumber = 0
      for (const line of lines) {
        lineNumber += 1
        const position = line.position.trim()
        if (position.length === 0) {
          throw new Error(`Line ${lineNumber}: enter a position number.`)
        }
        if (uniquePositions.has(position)) {
          throw new Error(`Line ${lineNumber}: position ${position} is duplicated.`)
        }
        uniquePositions.add(position)
        const description = line.description.trim()
        if (description.length === 0) {
          throw new Error(`Line ${lineNumber}: enter a description.`)
        }
        const quantity = parseDecimalInput(line.quantity)
        if (quantity === null || quantity <= 0) {
          throw new Error(`Line ${lineNumber}: enter a positive quantity.`)
        }
        const gross = line.marginMode === 'gross'
        const margin = parsePercent(line.margin, {
          allowZero: true,
          strictBelowHundred: gross,
          max: gross ? 100 : 500,
        })
        if (margin === null) {
          throw new Error(
            gross
              ? `Line ${lineNumber}: gross margin must be between 0 and below 100 %.`
              : `Line ${lineNumber}: margin must be between 0 and 500 %.`,
          )
        }
        const vat = parsePercent(line.vat, { allowZero: true })
        if (vat === null) {
          throw new Error(`Line ${lineNumber}: VAT must be between 0 and 100 %.`)
        }
        const discount = parsePercent(line.discount, { allowZero: true })
        if (discount === null) {
          throw new Error(`Line ${lineNumber}: discount must be between 0 and 100 %.`)
        }
        if (line.isNew) {
          const cost = parseDecimalInput(line.cost)
          if (cost === null || cost < 0) {
            throw new Error(`Line ${lineNumber}: enter a non-negative supplier cost.`)
          }
          const typedPrice = parseDecimalInput(line.unitPrice)
          if (line.unitPriceEdited && (typedPrice === null || typedPrice < 0)) {
            throw new Error(`Line ${lineNumber}: enter a non-negative unit price.`)
          }
          addPayload.push({
            position_number: position,
            description,
            quantity: quantity.toFixed(4),
            unit: line.unit,
            cost_unit_price_net: cost.toFixed(4),
            ...(line.unitPriceEdited && typedPrice !== null
              ? { unit_price_net: typedPrice.toFixed(4) }
              : { margin_rate: (margin / 100).toFixed(4) }),
            margin_mode: line.marginMode,
            discount_rate: (discount / 100).toFixed(4),
            vat_rate: (vat / 100).toFixed(4),
          })
          continue
        }
        const update: OfferLineUpdateRequest = {
          line_id: line.lineId,
          position_number: position,
          margin_mode: line.marginMode,
          vat_rate: (vat / 100).toFixed(4),
          quantity: line.quantity.trim().replace(',', '.'),
        }
        if (line.unitPriceEdited) {
          const typedPrice = parseDecimalInput(line.unitPrice)
          if (typedPrice === null || typedPrice < 0) {
            throw new Error(`Line ${lineNumber}: enter a non-negative unit price.`)
          }
          update.unit_price_net = typedPrice.toFixed(4)
          if (line.discountEdited) {
            update.discount_rate = (discount / 100).toFixed(4)
          }
        } else {
          update.margin_rate = (margin / 100).toFixed(4)
          if (line.discountEdited) {
            update.discount_rate = (discount / 100).toFixed(4)
          }
        }
        linePayload.push(update)
      }

      const normalizedFreight = parseChargeInput(freight, 'Freight')
      const normalizedPalletUnit = parseChargeInput(palletUnit, 'Pallet unit price')
      const parsedPallets = Number.parseInt(palletCount, 10)
      return updateDraftOffer(offer.id, {
        customer_name: customerName.trim(),
        customer_contact_email: customerEmail.trim() || null,
        valid_until: validUntil,
        freight_flat_net: normalizedFreight,
        pallet_unit_net: normalizedPalletUnit,
        pallet_count: Number.isFinite(parsedPallets) ? Math.max(0, parsedPallets) : 0,
        lines: linePayload,
        ...(addPayload.length > 0 ? { add_lines: addPayload } : {}),
        ...(removedLineIds.length > 0 ? { remove_line_ids: removedLineIds } : {}),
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
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-5xl">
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

        <div className="mt-4 space-y-2">
          <div className="flex items-center justify-between gap-2">
            <p className="text-sm font-medium">Offer lines</p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={addLine}
              disabled={save.isPending}
            >
              <Plus />
              Add line
            </Button>
          </div>
          <div className="overflow-x-auto rounded-md border border-border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Pos.</TableHead>
                  <TableHead>Description</TableHead>
                  <TableHead>Qty</TableHead>
                  <TableHead>Unit</TableHead>
                  <TableHead>Cost</TableHead>
                  <TableHead>Mode</TableHead>
                  <TableHead>Margin %</TableHead>
                  <TableHead>Discount %</TableHead>
                  <TableHead>VAT %</TableHead>
                  <TableHead className="text-right">Unit price</TableHead>
                  <TableHead className="text-right">Total</TableHead>
                  <TableHead>Remove</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {lines.map((line, index) => {
                  const preview = previewLine(line)
                  const displayPosition = line.position.trim() || `new-${index + 1}`
                  return (
                    <TableRow key={line.key}>
                      <TableCell className="text-xs">
                        {line.isNew ? (
                          <>
                            <Label htmlFor={`edit-line-position-${line.key}`} className="sr-only">
                              Position for new line {index + 1}
                            </Label>
                            <Input
                              id={`edit-line-position-${line.key}`}
                              aria-label={`Position for new line ${index + 1}`}
                              className="h-8 w-20"
                              value={line.position}
                              onChange={(event) =>
                                updateLine(line.key, { position: event.target.value })
                              }
                              disabled={save.isPending}
                            />
                          </>
                        ) : (
                          displayPosition
                        )}
                      </TableCell>
                      <TableCell className="min-w-40 text-xs">
                        {line.isNew ? (
                          <>
                            <Label htmlFor={`edit-line-description-${line.key}`} className="sr-only">
                              Description for new line {index + 1}
                            </Label>
                            <Input
                              id={`edit-line-description-${line.key}`}
                              aria-label={`Description for new line ${index + 1}`}
                              className="h-8 min-w-40"
                              value={line.description}
                              onChange={(event) =>
                                updateLine(line.key, { description: event.target.value })
                              }
                              disabled={save.isPending}
                            />
                          </>
                        ) : (
                          line.description
                        )}
                      </TableCell>
                      <TableCell>
                        <Input
                          aria-label={`Quantity for ${displayPosition}`}
                          className="h-8 w-24"
                          value={line.quantity}
                          onChange={(event) =>
                            updateLine(line.key, { quantity: event.target.value })
                          }
                          disabled={save.isPending}
                        />
                      </TableCell>
                      <TableCell className="text-xs">
                        {line.isNew ? (
                          <Select
                            value={line.unit}
                            onValueChange={(value) =>
                              updateLine(line.key, { unit: value as UnitOfMeasure })
                            }
                            disabled={save.isPending}
                          >
                            <SelectTrigger
                              aria-label={`Unit for new line ${index + 1}`}
                              className="h-8 w-28"
                            >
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
                        ) : (
                          line.unit
                        )}
                      </TableCell>
                      <TableCell>
                        {line.isNew ? (
                          <Input
                            aria-label={`Cost for new line ${index + 1}`}
                            className="h-8 w-24"
                            inputMode="decimal"
                            value={line.cost}
                            onChange={(event) => {
                              setLines((current) =>
                                current.map((entry) =>
                                  entry.key === line.key
                                    ? recalculateUnitPrice(entry, { cost: event.target.value })
                                    : entry,
                                ),
                              )
                            }}
                            disabled={save.isPending}
                          />
                        ) : (
                          <span className="text-xs">
                            {formatCurrency(line.cost, offer.currency)}
                          </span>
                        )}
                      </TableCell>
                      <TableCell>
                        <Select
                          value={line.marginMode}
                          onValueChange={(value) => {
                            const mode = value as MarginMode
                            setLines((current) =>
                              current.map((entry) => {
                                if (entry.key !== line.key) {
                                  return entry
                                }
                                if (entry.unitPriceEdited) {
                                  return { ...entry, marginMode: mode }
                                }
                                return recalculateUnitPrice(entry, { marginMode: mode })
                              }),
                            )
                          }}
                          disabled={save.isPending}
                        >
                          <SelectTrigger
                            aria-label={`Margin mode for ${displayPosition}`}
                            className="h-8 w-32"
                          >
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value="markup">Cost plus</SelectItem>
                            <SelectItem value="gross">Gross margin</SelectItem>
                          </SelectContent>
                        </Select>
                      </TableCell>
                      <TableCell>
                        <Input
                          aria-label={`Margin for ${displayPosition}`}
                          className="h-8 w-20"
                          value={line.margin}
                          onChange={(event) => {
                            setLines((current) =>
                              current.map((entry) =>
                                entry.key === line.key
                                  ? recalculateUnitPrice(entry, { margin: event.target.value })
                                  : entry,
                              ),
                            )
                          }}
                          disabled={save.isPending}
                        />
                      </TableCell>
                      <TableCell>
                        <Input
                          aria-label={`Discount for ${displayPosition}`}
                          className="h-8 w-20"
                          value={line.discount}
                          onChange={(event) => {
                            setLines((current) =>
                              current.map((entry) =>
                                entry.key === line.key
                                  ? recalculateUnitPrice(entry, {
                                      discount: event.target.value,
                                      discountEdited: true,
                                    })
                                  : entry,
                              ),
                            )
                          }}
                          disabled={save.isPending}
                        />
                      </TableCell>
                      <TableCell>
                        <Input
                          aria-label={`VAT for ${displayPosition}`}
                          className="h-8 w-20"
                          value={line.vat}
                          onChange={(event) =>
                            updateLine(line.key, { vat: event.target.value })
                          }
                          disabled={save.isPending}
                        />
                      </TableCell>
                      <TableCell>
                        <Input
                          aria-label={`Unit price for ${displayPosition}`}
                          className="h-8 w-28"
                          inputMode="decimal"
                          value={line.unitPrice}
                          onChange={(event) =>
                            updateLine(line.key, {
                              unitPrice: event.target.value,
                              unitPriceEdited: true,
                            })
                          }
                          disabled={save.isPending}
                        />
                      </TableCell>
                      <TableCell className="text-right text-xs">
                        {formatCurrency(
                          Number.isFinite(preview.total) ? preview.total.toFixed(2) : '0.00',
                          offer.currency,
                        )}
                      </TableCell>
                      <TableCell>
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          aria-label={`Remove line ${displayPosition}`}
                          disabled={save.isPending || lines.length <= 1}
                          onClick={() => removeLine(line)}
                        >
                          <Trash2 />
                        </Button>
                      </TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          </div>
        </div>
        <p className="text-xs text-muted-foreground">
          Current VAT split:{' '}
          {[
            ...new Set(
              lines.map((line) => {
                const vatPercent = parseDecimalInput(line.vat) ?? 0
                return formatPercent((vatPercent / 100).toFixed(4))
              }),
            ),
          ].join(', ')}
          . Editing a unit price derives the matching margin on the server; existing line cost is
          fixed and new lines use the entered supplier cost or typed unit price.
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
          <Button type="button" onClick={() => save.mutate()} disabled={save.isPending}>
            {save.isPending ? <Loader2 className="animate-spin" /> : <Save />}
            Save draft
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
