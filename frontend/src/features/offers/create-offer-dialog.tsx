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
import { formatCurrency, formatPercent } from '@/lib/utils'
import type { CustomerOffer, MarginMode, OfferCreateRequest, UnitOfMeasure } from '@/types/domain'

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

const VAT_OPTIONS = [
  { value: '19', label: '19 %' },
  { value: '7', label: '7 %' },
  { value: '0', label: '0 %' },
] as const

interface LineDraft {
  key: string
  position_number: string
  description: string
  quantity: string
  unit: UnitOfMeasure
  cost_unit_price_net: string
  margin_mode: MarginMode | 'inherit'
  margin_rate: string
  discount_rate: string
  vat_rate: string
}

interface OfferForm {
  customerName: string
  customerEmail: string
  customerReference: string
  offerNumber: string
  validUntil: string
  paymentTerms: string
  deliveryTerms: string
  notes: string
  marginMode: MarginMode
  marginPercent: string
  discountPercent: string
  vatPercent: string
  freight: string
  palletUnit: string
  palletCount: string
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
    margin_mode: 'inherit',
    margin_rate: '',
    discount_rate: '',
    vat_rate: '',
  }
}

function parseNumber(raw: string): number | null {
  const normalized = raw.trim().replace(',', '.')
  if (!/^-?\d+(?:\.\d+)?$/.test(normalized)) {
    return null
  }
  const value = Number.parseFloat(normalized)
  return Number.isFinite(value) ? value : null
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

function fraction(value: number): string {
  return (value / 100).toFixed(4)
}

function roundHalfUp(value: number, decimals: number): number {
  const factor = 10 ** decimals
  return Math.floor(value * factor + 0.5 + 1e-9) / factor
}

interface LinePreview {
  unitPrice: number
  totalNet: number
  vatRate: number
  valid: boolean
}

function previewLine(
  line: LineDraft,
  offerMode: MarginMode,
  offerMargin: number | null,
  offerDiscount: number | null,
  offerVat: number | null,
): LinePreview {
  const quantity = parseNumber(line.quantity)
  const cost = parseNumber(line.cost_unit_price_net)
  const lineMode = line.margin_mode === 'inherit' ? offerMode : line.margin_mode
  const margin =
    parsePercent(line.margin_rate, {
      allowZero: true,
      strictBelowHundred: lineMode === 'gross',
      max: lineMode === 'gross' ? 100 : 500,
    }) ?? offerMargin
  const lineDiscount = parsePercent(line.discount_rate, { allowZero: true }) ?? 0
  const discount = lineDiscount
  const vat = parsePercent(line.vat_rate, { allowZero: true }) ?? offerVat
  if (
    quantity === null ||
    quantity <= 0 ||
    cost === null ||
    cost < 0 ||
    margin === null ||
    discount === null ||
    vat === null ||
    offerDiscount === null ||
    vat === null
  ) {
    return { unitPrice: 0, totalNet: 0, vatRate: 0, valid: false }
  }
  const marginFraction = margin / 100
  const discountFraction = 1 - (1 - discount / 100) * (1 - offerDiscount / 100)
  const listBase =
    lineMode === 'gross'
      ? roundHalfUp(cost / (1 - marginFraction), 4)
      : roundHalfUp(cost * (1 + marginFraction), 4)
  const unitPrice = roundHalfUp(listBase * (1 - discountFraction), 4)
  const totalNet = roundHalfUp(quantity * unitPrice, 2)
  return {
    unitPrice,
    totalNet,
    vatRate: vat / 100,
    valid: true,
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
  const [form, setForm] = React.useState<OfferForm>(() => ({
    customerName: '',
    customerEmail: '',
    customerReference: '',
    offerNumber: '',
    validUntil: isoDateAfterDays(30),
    paymentTerms: '',
    deliveryTerms: '',
    notes: '',
    marginMode: 'markup',
    marginPercent: '15',
    discountPercent: '0',
    vatPercent: '19',
    freight: '0.00',
    palletUnit: '0.00',
    palletCount: '0',
  }))
  const [lines, setLines] = React.useState<LineDraft[]>(() => [newLine(1)])
  const [error, setError] = React.useState<string | null>(null)

  const setField = <K extends keyof OfferForm>(field: K, value: OfferForm[K]): void => {
    setForm((current) => ({ ...current, [field]: value }))
  }

  const offerMargin = parsePercent(form.marginPercent, {
    allowZero: true,
    strictBelowHundred: form.marginMode === 'gross',
    max: form.marginMode === 'gross' ? 100 : 500,
  })
  const offerDiscount = parsePercent(form.discountPercent, { allowZero: true })
  const offerVat = parsePercent(form.vatPercent, { allowZero: true })
  const freightValue = parseNumber(form.freight)
  const palletUnitValue = parseNumber(form.palletUnit)
  const palletCountValue = /^\d+$/.test(form.palletCount.trim())
    ? Number.parseInt(form.palletCount.trim(), 10)
    : null

  const linePreviews = React.useMemo(
    () =>
      lines.map((line) =>
        previewLine(line, form.marginMode, offerMargin, offerDiscount, offerVat),
      ),
    [lines, form.marginMode, offerMargin, offerDiscount, offerVat],
  )
  const preview = React.useMemo(() => {
    if (
      offerVat === null ||
      freightValue === null ||
      freightValue < 0 ||
      palletUnitValue === null ||
      palletUnitValue < 0 ||
      palletCountValue === null ||
      palletCountValue < 0 ||
      palletCountValue > 10_000 ||
      linePreviews.some((line) => !line.valid)
    ) {
      return null
    }
    const offerVatFraction = offerVat / 100
    const byRate = new Map<number, number>()
    let linesNet = 0
    for (const line of linePreviews) {
      linesNet += line.totalNet
      byRate.set(line.vatRate, (byRate.get(line.vatRate) ?? 0) + line.totalNet)
    }
    const freight = roundHalfUp(freightValue, 2)
    const palletNet =
      palletCountValue > 0 && roundHalfUp(palletUnitValue, 2) > 0
        ? roundHalfUp(roundHalfUp(palletUnitValue, 2) * palletCountValue, 2)
        : 0
    const charges = roundHalfUp(freight + palletNet, 2)
    if (charges > 0) {
      byRate.set(offerVatFraction, (byRate.get(offerVatFraction) ?? 0) + charges)
    }
    const totalNet = roundHalfUp(linesNet + charges, 2)
    let totalVat = 0
    for (const [rate, base] of byRate) {
      totalVat += roundHalfUp(roundHalfUp(base, 2) * rate, 2)
    }
    totalVat = roundHalfUp(totalVat, 2)
    return { totalNet, totalVat, totalGross: roundHalfUp(totalNet + totalVat, 2) }
  }, [linePreviews, offerVat, freightValue, palletUnitValue, palletCountValue])

  const updateLine = (key: string, patch: Partial<LineDraft>): void => {
    setLines((current) =>
      current.map((line) => (line.key === key ? { ...line, ...patch } : line)),
    )
  }

  const create = useMutation({
    mutationFn: (payload: OfferCreateRequest) => createOffer(payload),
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

  const buildPayload = (): OfferCreateRequest => {
    if (!form.customerName.trim()) {
      throw new Error('Enter the customer name.')
    }
    if (!form.validUntil) {
      throw new Error('Choose a validity date.')
    }
    if (offerMargin === null) {
      throw new Error(
        form.marginMode === 'gross'
          ? 'Enter an offer gross margin between 0 and below 100 %.'
          : 'Enter an offer margin between 0 and 500 %.',
      )
    }
    if (offerDiscount === null) {
      throw new Error('Enter an offer discount between 0 and 100 %.')
    }
    if (offerVat === null) {
      throw new Error('Enter an offer VAT rate between 0 and 100 %.')
    }
    if (freightValue === null || freightValue < 0) {
      throw new Error('Enter a non-negative freight amount.')
    }
    if (palletUnitValue === null || palletUnitValue < 0) {
      throw new Error('Enter a non-negative pallet unit price.')
    }
    if (palletCountValue === null || palletCountValue > 10_000) {
      throw new Error('Enter a whole pallet count between 0 and 10000.')
    }
    const prepared = lines.map((line, index) => {
      if (!line.description.trim()) {
        throw new Error(`Line ${index + 1}: enter a description.`)
      }
      const quantity = parseNumber(line.quantity)
      const cost = parseNumber(line.cost_unit_price_net)
      if (quantity === null || quantity <= 0) {
        throw new Error(`Line ${index + 1}: enter a positive quantity.`)
      }
      if (cost === null || cost < 0) {
        throw new Error(`Line ${index + 1}: enter a non-negative supplier cost.`)
      }
      const lineMode = line.margin_mode === 'inherit' ? form.marginMode : line.margin_mode
      const marginText = line.margin_rate.trim()
      const margin =
        marginText.length === 0
          ? null
          : parsePercent(marginText, {
              allowZero: true,
              strictBelowHundred: lineMode === 'gross',
              max: lineMode === 'gross' ? 100 : 500,
            })
      if (marginText.length > 0 && margin === null) {
        throw new Error(
          lineMode === 'gross'
            ? `Line ${index + 1}: gross margin must be between 0 and below 100 %.`
            : `Line ${index + 1}: margin must be between 0 and 500 %.`,
        )
      }
      const discountText = line.discount_rate.trim()
      const discount = discountText.length === 0 ? null : parsePercent(discountText, { allowZero: true })
      if (discountText.length > 0 && discount === null) {
        throw new Error(`Line ${index + 1}: discount must be between 0 and 100 %.`)
      }
      const vatText = line.vat_rate.trim()
      const vat = vatText.length === 0 ? null : parsePercent(vatText, { allowZero: true })
      if (vatText.length > 0 && vat === null) {
        throw new Error(`Line ${index + 1}: VAT must be between 0 and 100 %.`)
      }
      const resolvedMargin = margin ?? offerMargin
      const resolvedVat = vat ?? offerVat
      if (resolvedMargin === null || resolvedVat === null) {
        throw new Error(`Line ${index + 1}: invalid margin or VAT.`)
      }
      return {
        position_number: line.position_number.trim() || String(index + 1),
        description: line.description.trim(),
        quantity: quantity.toFixed(4),
        unit: line.unit,
        cost_unit_price_net: cost.toFixed(4),
        margin_mode: lineMode,
        margin_rate: fraction(resolvedMargin),
        discount_rate: fraction(discount ?? 0),
        vat_rate: fraction(resolvedVat),
      }
    })
    return {
      customer_name: form.customerName.trim(),
      ...(form.offerNumber.trim() ? { offer_number: form.offerNumber.trim() } : {}),
      ...(form.customerEmail.trim() ? { customer_contact_email: form.customerEmail.trim() } : {}),
      ...(form.customerReference.trim() ? { customer_reference: form.customerReference.trim() } : {}),
      valid_until: form.validUntil,
      ...(form.paymentTerms.trim() ? { payment_terms: form.paymentTerms.trim() } : {}),
      ...(form.deliveryTerms.trim() ? { delivery_terms: form.deliveryTerms.trim() } : {}),
      ...(form.notes.trim() ? { notes: form.notes.trim() } : {}),
      margin_mode: form.marginMode,
      margin_rate: fraction(offerMargin),
      discount_rate: fraction(offerDiscount),
      vat_rate: fraction(offerVat),
      freight_flat_net: freightValue.toFixed(2),
      pallet_unit_net: palletUnitValue.toFixed(2),
      pallet_count: palletCountValue,
      lines: prepared,
    }
  }

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    setError(null)
    try {
      create.mutate(buildPayload())
    } catch (validationError) {
      setError(validationError instanceof Error ? validationError.message : 'Invalid offer.')
    }
  }

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-4xl">
        <form className="space-y-4" onSubmit={handleSubmit} noValidate>
          <DialogHeader>
            <DialogTitle>Create standalone offer</DialogTitle>
            <DialogDescription>
              Create a DRAFT Angebot directly without a source tender. Enter percentages as whole
              numbers (for example 15 for 15 %); net, VAT and gross totals are previewed live and
              recalculated server-side.
            </DialogDescription>
          </DialogHeader>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="new-offer-customer">Customer name</Label>
              <Input
                id="new-offer-customer"
                value={form.customerName}
                onChange={(event) => setField('customerName', event.target.value)}
                required
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="new-offer-email">Customer e-mail (optional)</Label>
              <Input
                id="new-offer-email"
                type="email"
                value={form.customerEmail}
                onChange={(event) => setField('customerEmail', event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="new-offer-number">Offer number (optional)</Label>
              <Input
                id="new-offer-number"
                value={form.offerNumber}
                placeholder="Generated automatically when empty"
                onChange={(event) => setField('offerNumber', event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="new-offer-reference">Customer reference (optional)</Label>
              <Input
                id="new-offer-reference"
                value={form.customerReference}
                onChange={(event) => setField('customerReference', event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="new-offer-valid-until">Valid until</Label>
              <Input
                id="new-offer-valid-until"
                type="date"
                value={form.validUntil}
                onChange={(event) => setField('validUntil', event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="new-offer-payment-terms">Payment terms (optional)</Label>
              <Input
                id="new-offer-payment-terms"
                value={form.paymentTerms}
                onChange={(event) => setField('paymentTerms', event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="new-offer-delivery-terms">Delivery terms (optional)</Label>
              <Input
                id="new-offer-delivery-terms"
                value={form.deliveryTerms}
                onChange={(event) => setField('deliveryTerms', event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1 sm:col-span-2">
              <Label htmlFor="new-offer-notes">Notes (optional)</Label>
              <Input
                id="new-offer-notes"
                value={form.notes}
                onChange={(event) => setField('notes', event.target.value)}
                disabled={create.isPending}
              />
            </div>
          </div>

          <section className="space-y-3" aria-labelledby="new-offer-pricing-heading">
            <h3 id="new-offer-pricing-heading" className="text-sm font-semibold">
              Margin, discount and surcharges
            </h3>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              <div className="space-y-1">
                <Label htmlFor="new-offer-margin-mode">Pricing mode (margin mode)</Label>
                <Select
                  value={form.marginMode}
                  onValueChange={(value) => setField('marginMode', value as MarginMode)}
                  disabled={create.isPending}
                >
                  <SelectTrigger id="new-offer-margin-mode">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="markup">Cost plus (markup)</SelectItem>
                    <SelectItem value="gross">Gross margin</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1">
                <Label htmlFor="new-offer-margin">Offer margin %</Label>
                <Input
                  id="new-offer-margin"
                  inputMode="decimal"
                  value={form.marginPercent}
                  onChange={(event) => setField('marginPercent', event.target.value)}
                  disabled={create.isPending}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="new-offer-discount">Offer discount %</Label>
                <Input
                  id="new-offer-discount"
                  inputMode="decimal"
                  value={form.discountPercent}
                  onChange={(event) => setField('discountPercent', event.target.value)}
                  disabled={create.isPending}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="new-offer-vat">Offer VAT %</Label>
                <Select
                  value={form.vatPercent}
                  onValueChange={(value) => setField('vatPercent', value)}
                  disabled={create.isPending}
                >
                  <SelectTrigger id="new-offer-vat">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {VAT_OPTIONS.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1">
                <Label htmlFor="new-offer-freight">Freight flat net</Label>
                <Input
                  id="new-offer-freight"
                  inputMode="decimal"
                  value={form.freight}
                  onChange={(event) => setField('freight', event.target.value)}
                  disabled={create.isPending}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="new-offer-pallet-unit">Pallet unit net</Label>
                <Input
                  id="new-offer-pallet-unit"
                  inputMode="decimal"
                  value={form.palletUnit}
                  onChange={(event) => setField('palletUnit', event.target.value)}
                  disabled={create.isPending}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="new-offer-pallet-count">Pallet count</Label>
                <Input
                  id="new-offer-pallet-count"
                  inputMode="numeric"
                  value={form.palletCount}
                  onChange={(event) => setField('palletCount', event.target.value)}
                  disabled={create.isPending}
                />
              </div>
            </div>
          </section>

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
            {lines.map((line, index) => {
              const previewLineResult = linePreviews[index]
              const effectiveMode = line.margin_mode === 'inherit' ? form.marginMode : line.margin_mode
              const gross = effectiveMode === 'gross'
              return (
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
                  <div className="space-y-1 sm:col-span-5">
                    <Label htmlFor={`${line.key}-desc`}>Description {index + 1}</Label>
                    <Input
                      id={`${line.key}-desc`}
                      value={line.description}
                      onChange={(event) => updateLine(line.key, { description: event.target.value })}
                      disabled={create.isPending}
                    />
                  </div>
                  <div className="space-y-1 sm:col-span-1">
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
                  <div className="space-y-1 text-right sm:col-span-2">
                    <span className="block text-xs font-medium uppercase text-muted-foreground">
                      Line total net
                    </span>
                    <span className="block pt-1 text-sm font-medium" data-testid="line-total">
                      {previewLineResult?.valid
                        ? formatCurrency(previewLineResult.totalNet.toFixed(2), 'EUR')
                        : '—'}
                    </span>
                  </div>
                  <div className="space-y-1 sm:col-span-2">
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
                  <div className="space-y-1 sm:col-span-2">
                    <Label htmlFor={`${line.key}-mode`}>Margin mode {index + 1}</Label>
                    <Select
                      value={line.margin_mode}
                      onValueChange={(value) =>
                        updateLine(line.key, { margin_mode: value as MarginMode | 'inherit' })
                      }
                      disabled={create.isPending}
                    >
                      <SelectTrigger id={`${line.key}-mode`}>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="inherit">Use offer default</SelectItem>
                        <SelectItem value="markup">Cost plus (markup)</SelectItem>
                        <SelectItem value="gross">Gross margin</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-1 sm:col-span-2">
                    <Label htmlFor={`${line.key}-margin`}>Margin % {index + 1}</Label>
                    <Input
                      id={`${line.key}-margin`}
                      inputMode="decimal"
                      placeholder={`${form.marginPercent} (offer)`}
                      value={line.margin_rate}
                      onChange={(event) => updateLine(line.key, { margin_rate: event.target.value })}
                      disabled={create.isPending}
                    />
                  </div>
                  <div className="space-y-1 sm:col-span-2">
                    <Label htmlFor={`${line.key}-discount`}>Discount % {index + 1}</Label>
                    <Input
                      id={`${line.key}-discount`}
                      inputMode="decimal"
                      placeholder={`${form.discountPercent} (offer)`}
                      value={line.discount_rate}
                      onChange={(event) =>
                        updateLine(line.key, { discount_rate: event.target.value })
                      }
                      disabled={create.isPending}
                    />
                  </div>
                  <div className="space-y-1 sm:col-span-2">
                    <Label htmlFor={`${line.key}-vat`}>VAT % {index + 1}</Label>
                    <Input
                      id={`${line.key}-vat`}
                      inputMode="decimal"
                      placeholder={`${form.vatPercent} (offer)`}
                      value={line.vat_rate}
                      onChange={(event) => updateLine(line.key, { vat_rate: event.target.value })}
                      disabled={create.isPending}
                    />
                  </div>
                  <div className="space-y-1 text-right sm:col-span-2">
                    <span className="block text-xs font-medium uppercase text-muted-foreground">
                      Unit price net
                    </span>
                    <span className="block pt-1 text-sm font-medium">
                      {previewLineResult?.valid
                        ? formatCurrency(previewLineResult.unitPrice.toFixed(4), 'EUR')
                        : '—'}
                    </span>
                    <span className="block text-[11px] text-muted-foreground">
                      {gross ? 'Gross margin' : 'Markup'} ·{' '}
                      {formatPercent(
                        fraction(
                          parsePercent(line.margin_rate, {
                            allowZero: true,
                            strictBelowHundred: gross,
                            max: gross ? 100 : 500,
                          }) ??
                            (offerMargin ?? 0),
                        ),
                      )}
                    </span>
                  </div>
                </div>
              )
            })}
          </div>

          <section className="space-y-2" aria-labelledby="new-offer-preview-heading">
            <h3 id="new-offer-preview-heading" className="text-sm font-semibold">
              Live total preview
            </h3>
            {preview === null ? (
              <p className="rounded-md border border-dashed border-border p-3 text-xs text-muted-foreground">
                Enter valid quantities, costs, percentages and surcharges to preview net, VAT and
                gross totals.
              </p>
            ) : (
              <dl className="grid grid-cols-3 gap-2 rounded-md border border-border bg-muted/30 p-3 text-sm">
                <div>
                  <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">Net</dt>
                  <dd data-testid="offer-preview-net">
                    {formatCurrency(preview.totalNet.toFixed(2), 'EUR')}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">VAT</dt>
                  <dd data-testid="offer-preview-vat">
                    {formatCurrency(preview.totalVat.toFixed(2), 'EUR')}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">Gross</dt>
                  <dd className="font-semibold" data-testid="offer-preview-gross">
                    {formatCurrency(preview.totalGross.toFixed(2), 'EUR')}
                  </dd>
                </div>
              </dl>
            )}
          </section>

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
