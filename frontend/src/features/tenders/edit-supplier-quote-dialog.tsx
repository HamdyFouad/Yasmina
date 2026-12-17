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
import { Textarea } from '@/components/ui/textarea'
import { apiErrorMessage } from '@/lib/api-error'
import { unitLabel } from '@/lib/labels'
import { updateSupplierQuote } from '@/lib/sourcing-api'
import {
  PACKAGING_FIELDS,
  packagingFieldError,
  packagingFromAttributes,
  parsePackagingValues,
} from '@/features/tenders/packaging'
import type { PackagingKey, PackagingValues } from '@/features/tenders/packaging'
import type {
  Currency,
  SupplierQuote,
  SupplierQuoteLine,
  SupplierQuoteUpdateRequest,
  TenderItem,
  UnitOfMeasure,
} from '@/types/domain'

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
const DECIMAL_RE = /^\d+(?:[.,]\d{1,4})?$/
const INTEGER_RE = /^\d+$/
const CURRENCIES: Currency[] = ['EUR', 'USD', 'CHF']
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

interface LineForm {
  key: string
  lineNumber: number
  description: string
  tenderItemId: string | null
  quantity: string
  unit: UnitOfMeasure
  unitPriceNet: string
  moq: string
  packSize: string
  deliveryDays: string
  notes: string
  tiers: string
  unitsPerPack: string
  packsPerCarton: string
  unitsPerCarton: string
  unitsPerPalette: string
  cartonsPerPalette: string
  metersPerRoll: string
}

function lineToForm(line: SupplierQuoteLine): LineForm {
  const packaging = packagingFromAttributes(line.attributes)
  return {
    key: line.id,
    lineNumber: line.line_number,
    description: line.description,
    tenderItemId: line.tender_item_id,
    quantity: line.quantity,
    unit: line.unit,
    unitPriceNet: line.unit_price_net,
    moq: line.moq ?? '',
    packSize: line.pack_size?.toString() ?? '',
    deliveryDays: line.delivery_days?.toString() ?? '',
    notes: line.notes ?? '',
    tiers: line.tiers
      .map((tier) => `${tier.min_quantity}=${tier.unit_price_net}`)
      .join(', '),
    unitsPerPack: packaging.units_per_pack,
    packsPerCarton: packaging.packs_per_carton,
    unitsPerCarton: packaging.units_per_carton,
    unitsPerPalette: packaging.units_per_palette,
    cartonsPerPalette: packaging.cartons_per_palette,
    metersPerRoll: packaging.meters_per_roll,
  }
}

function emptyLineForm(lineNumber: number): LineForm {
  return {
    key: `new-quote-line-${Date.now()}-${lineNumber}`,
    lineNumber,
    description: '',
    tenderItemId: null,
    quantity: '1.0000',
    unit: 'STUECK',
    unitPriceNet: '',
    moq: '',
    packSize: '',
    deliveryDays: '',
    notes: '',
    tiers: '',
    unitsPerPack: '',
    packsPerCarton: '',
    unitsPerCarton: '',
    unitsPerPalette: '',
    cartonsPerPalette: '',
    metersPerRoll: '',
  }
}

function linePackagingValues(line: LineForm): PackagingValues {
  return {
    units_per_pack: line.unitsPerPack,
    packs_per_carton: line.packsPerCarton,
    units_per_carton: line.unitsPerCarton,
    units_per_palette: line.unitsPerPalette,
    cartons_per_palette: line.cartonsPerPalette,
    meters_per_roll: line.metersPerRoll,
  }
}

function packagingPatch(key: PackagingKey, value: string): Partial<LineForm> {
  switch (key) {
    case 'units_per_pack':
      return { unitsPerPack: value }
    case 'packs_per_carton':
      return { packsPerCarton: value }
    case 'units_per_carton':
      return { unitsPerCarton: value }
    case 'units_per_palette':
      return { unitsPerPalette: value }
    case 'cartons_per_palette':
      return { cartonsPerPalette: value }
    case 'meters_per_roll':
      return { metersPerRoll: value }
  }
}

function parseDecimal(raw: string, options: { allowZero: boolean }): string | null {
  const normalized = raw.trim().replace(',', '.')
  if (!DECIMAL_RE.test(normalized)) {
    return null
  }
  const value = Number.parseFloat(normalized)
  if (!Number.isFinite(value) || (options.allowZero ? value < 0 : value <= 0)) {
    return null
  }
  return value.toFixed(4)
}

function parseOptionalDays(raw: string): number | null | 'invalid' {
  const normalized = raw.trim()
  if (normalized.length === 0) {
    return null
  }
  if (!INTEGER_RE.test(normalized)) {
    return 'invalid'
  }
  const days = Number.parseInt(normalized, 10)
  return days <= 365 ? days : 'invalid'
}

function parseTiers(raw: string): { min_quantity: string; unit_price_net: string }[] | null {
  const parts = raw
    .split(/[,;]+/)
    .map((part) => part.trim())
    .filter(Boolean)
  if (parts.length === 0) {
    return []
  }
  const parsed: { min_quantity: string; unit_price_net: string }[] = []
  let previous = 0
  for (const part of parts) {
    const [rawMin, rawPrice] = part.split('=')
    const min = parseDecimal(rawMin ?? '', { allowZero: false })
    const price = parseDecimal(rawPrice ?? '', { allowZero: true })
    if (min === null || price === null) {
      return null
    }
    const numericMin = Number.parseFloat(min)
    if (numericMin <= previous) {
      return null
    }
    previous = numericMin
    parsed.push({ min_quantity: min, unit_price_net: price })
  }
  return parsed
}

export function EditSupplierQuoteDialog({
  quote,
  tenderId,
  tenderItems,
  onClose,
}: {
  quote: SupplierQuote
  tenderId: string
  tenderItems: TenderItem[]
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const [supplierName, setSupplierName] = React.useState(quote.supplier_name)
  const [supplierEmail, setSupplierEmail] = React.useState(quote.supplier_contact_email ?? '')
  const [quoteReference, setQuoteReference] = React.useState(quote.quote_reference)
  const [validUntil, setValidUntil] = React.useState(quote.valid_until ?? '')
  const [deliveryDays, setDeliveryDays] = React.useState(quote.delivery_days?.toString() ?? '')
  const [incoterms, setIncoterms] = React.useState(quote.incoterms ?? '')
  const [paymentTerms, setPaymentTerms] = React.useState(quote.payment_terms ?? '')
  const [currency, setCurrency] = React.useState<Currency>(quote.currency)
  const [headerNotes, setHeaderNotes] = React.useState(quote.notes ?? '')
  const [lines, setLines] = React.useState<LineForm[]>(() => quote.lines.map(lineToForm))
  const [formError, setFormError] = React.useState<string | null>(null)
  const [attempted, setAttempted] = React.useState(false)
  const [touched, setTouched] = React.useState<ReadonlySet<string>>(new Set())

  const update = useMutation({
    mutationFn: (payload: SupplierQuoteUpdateRequest) => updateSupplierQuote(quote.id, payload),
    onSuccess: async (result) => {
      toast.success(`Supplier quote ${result.quote.quote_reference} updated`, {
        description: `${result.quote.supplier_name} · ${result.quote.line_count} line(s)`,
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['supplier-quotes', tenderId] }),
        queryClient.invalidateQueries({ queryKey: ['supplier-quote', quote.id] }),
        queryClient.invalidateQueries({ queryKey: ['procurement', 'accepted-quotes'] }),
      ])
      onClose()
    },
  })

  const updateLine = (key: string, patch: Partial<LineForm>): void => {
    setLines((current) =>
      current.map((line) => (line.key === key ? { ...line, ...patch } : line)),
    )
  }

  const removeLine = (key: string): void => {
    setLines((current) => current.filter((line) => line.key !== key))
  }

  const addLine = (): void => {
    setLines((current) => {
      const nextNumber = Math.max(0, ...current.map((line) => line.lineNumber)) + 1
      return [...current, emptyLineForm(nextNumber)]
    })
  }

  const markTouched = (field: string): void => {
    setTouched((current) => new Set(current).add(field))
  }

  const packagingErrorFor = (line: LineForm, key: PackagingKey): string | undefined => {
    const message = packagingFieldError(key, linePackagingValues(line)[key])
    return message === null ? undefined : attempted || touched.has(`pkg-${line.key}-${key}`) ? message : undefined
  }

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    if (update.isPending) {
      return
    }
    setAttempted(true)
    setFormError(null)
    const name = supplierName.trim()
    const reference = quoteReference.trim()
    const email = supplierEmail.trim()
    if (name.length === 0) {
      setFormError('Enter the supplier name.')
      return
    }
    if (reference.length === 0) {
      setFormError('Enter the supplier quote reference.')
      return
    }
    if (email.length > 0 && !EMAIL_RE.test(email)) {
      setFormError('Enter a valid supplier e-mail address or leave it empty.')
      return
    }
    if (validUntil.trim().length > 0 && !/^\d{4}-\d{2}-\d{2}$/.test(validUntil.trim())) {
      setFormError('Choose a valid validity date or leave it empty.')
      return
    }
    const parsedDeliveryDays = parseOptionalDays(deliveryDays)
    if (parsedDeliveryDays === 'invalid') {
      setFormError('Delivery days must be a whole number between 0 and 365.')
      return
    }
    if (lines.length === 0) {
      setFormError('A supplier quote needs at least one line.')
      return
    }

    const payloadLines: NonNullable<SupplierQuoteUpdateRequest['lines']> = []
    for (const line of lines) {
      const description = line.description.trim()
      if (description.length === 0) {
        setFormError(`Position ${line.lineNumber} needs a description.`)
        return
      }
      const quantity = parseDecimal(line.quantity, { allowZero: false })
      if (quantity === null) {
        setFormError(`Position ${line.lineNumber} quantity must be greater than zero.`)
        return
      }
      const unitPrice = parseDecimal(line.unitPriceNet, { allowZero: true })
      if (unitPrice === null) {
        setFormError(`Position ${line.lineNumber} unit price must be a non-negative amount.`)
        return
      }
      const moq =
        line.moq.trim().length === 0 ? null : parseDecimal(line.moq, { allowZero: false })
      if (line.moq.trim().length > 0 && moq === null) {
        setFormError(`Position ${line.lineNumber} MOQ must be greater than zero.`)
        return
      }
      let packSize: number | null = null
      if (line.packSize.trim().length > 0) {
        if (!INTEGER_RE.test(line.packSize.trim())) {
          setFormError(`Position ${line.lineNumber} pack size must be a whole number.`)
          return
        }
        packSize = Number.parseInt(line.packSize.trim(), 10)
        if (packSize <= 0 || packSize > 1_000_000) {
          setFormError(`Position ${line.lineNumber} pack size must be between 1 and 1,000,000.`)
          return
        }
      }
      const lineDays = parseOptionalDays(line.deliveryDays)
      if (lineDays === 'invalid') {
        setFormError(`Position ${line.lineNumber} delivery days must be between 0 and 365.`)
        return
      }
      const tiers = parseTiers(line.tiers)
      if (tiers === null) {
        setFormError(
          `Position ${line.lineNumber} volume tiers must look like "10=25.60, 50=24.00" with increasing quantities.`,
        )
        return
      }
      const packaging = parsePackagingValues(linePackagingValues(line))
      if (packaging.error !== null) {
        setFormError(`Position ${line.lineNumber}: ${packaging.error}`)
        return
      }
      payloadLines.push({
        line_number: line.lineNumber,
        description,
        tender_item_id: line.tenderItemId,
        quantity,
        unit: line.unit,
        unit_price_net: unitPrice,
        moq,
        pack_size: packSize,
        delivery_days: lineDays,
        notes: line.notes.trim().length > 0 ? line.notes.trim() : null,
        volume_tiers: tiers,
        attributes: packaging.attributes,
      })
    }

    update.mutate({
      supplier_name: name,
      supplier_contact_email: email.length > 0 ? email : null,
      quote_reference: reference,
      valid_until: validUntil.trim().length > 0 ? validUntil.trim() : null,
      payment_terms: paymentTerms.trim().length > 0 ? paymentTerms.trim() : null,
      incoterms: incoterms.trim().length > 0 ? incoterms.trim() : null,
      delivery_days: parsedDeliveryDays,
      currency,
      notes: headerNotes.trim().length > 0 ? headerNotes.trim() : null,
      lines: payloadLines,
    })
  }

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-5xl">
        <form noValidate className="space-y-4" onSubmit={handleSubmit}>
          <DialogHeader>
            <DialogTitle>Edit supplier quote</DialogTitle>
            <DialogDescription>
              Correct the quotation header and line values for {quote.quote_reference}. Totals are
              recalculated from the quoted quantities and unit prices.
            </DialogDescription>
          </DialogHeader>

          {formError !== null ? (
            <p
              role="alert"
              className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive"
            >
              {formError}
            </p>
          ) : null}

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="edit-quote-supplier">Supplier</Label>
              <Input
                id="edit-quote-supplier"
                value={supplierName}
                onChange={(event) => setSupplierName(event.target.value)}
                disabled={update.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="edit-quote-email">Supplier e-mail</Label>
              <Input
                id="edit-quote-email"
                type="email"
                value={supplierEmail}
                onChange={(event) => setSupplierEmail(event.target.value)}
                disabled={update.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="edit-quote-reference">Quote reference</Label>
              <Input
                id="edit-quote-reference"
                value={quoteReference}
                onChange={(event) => setQuoteReference(event.target.value)}
                disabled={update.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="edit-quote-valid-until">Valid until</Label>
              <Input
                id="edit-quote-valid-until"
                type="date"
                value={validUntil}
                onChange={(event) => setValidUntil(event.target.value)}
                disabled={update.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="edit-quote-delivery-days">Delivery days</Label>
              <Input
                id="edit-quote-delivery-days"
                inputMode="numeric"
                value={deliveryDays}
                onChange={(event) => setDeliveryDays(event.target.value)}
                disabled={update.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="edit-quote-incoterms">Incoterms</Label>
              <Input
                id="edit-quote-incoterms"
                value={incoterms}
                onChange={(event) => setIncoterms(event.target.value)}
                disabled={update.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="edit-quote-currency">Currency</Label>
              <Select
                value={currency}
                onValueChange={(value) => setCurrency(value as Currency)}
                disabled={update.isPending}
              >
                <SelectTrigger id="edit-quote-currency">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {CURRENCIES.map((entry) => (
                    <SelectItem key={entry} value={entry}>
                      {entry}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1 sm:col-span-2">
              <Label htmlFor="edit-quote-payment-terms">Payment terms</Label>
              <Textarea
                id="edit-quote-payment-terms"
                rows={2}
                value={paymentTerms}
                onChange={(event) => setPaymentTerms(event.target.value)}
                disabled={update.isPending}
              />
            </div>
            <div className="space-y-1 sm:col-span-2">
              <Label htmlFor="edit-quote-notes">Quote notes</Label>
              <Textarea
                id="edit-quote-notes"
                rows={2}
                value={headerNotes}
                onChange={(event) => setHeaderNotes(event.target.value)}
                disabled={update.isPending}
              />
            </div>
          </div>

          <fieldset className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <legend className="text-sm font-semibold">Quote lines</legend>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={addLine}
                disabled={update.isPending}
              >
                <Plus />
                Add line
              </Button>
            </div>
            {formError !== null ? (
              <p role="alert" className="text-xs text-destructive">
                {formError}
              </p>
            ) : null}
            <div className="max-h-80 overflow-auto rounded-md border border-border">
              <table className="w-full min-w-[2100px] border-collapse text-left text-sm">
                <caption className="sr-only">Supplier quote lines to edit</caption>
                <thead className="sticky top-0 z-10 bg-card">
                  <tr className="border-b border-border">
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Pos.
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Tender position
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Description
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Quantity
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Unit
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Unit price net
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      MOQ
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Pack
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Days
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Volume tiers
                    </th>
                    {PACKAGING_FIELDS.map((field) => (
                      <th
                        key={field.key}
                        scope="col"
                        className="px-3 py-2 text-xs font-medium uppercase"
                      >
                        {field.label}
                      </th>
                    ))}
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Notes
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Remove
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {lines.map((line) => (
                    <tr key={line.key} className="border-b border-border last:border-0">
                      <td className="px-3 py-2 align-top font-mono text-xs">{line.lineNumber}</td>
                      <td className="px-3 py-2 align-top">
                        <Select
                          value={line.tenderItemId ?? '__unmapped__'}
                          onValueChange={(value) =>
                            updateLine(line.key, {
                              tenderItemId: value === '__unmapped__' ? null : value,
                            })
                          }
                          disabled={update.isPending}
                        >
                          <SelectTrigger
                            aria-label={`Tender position for position ${line.lineNumber}`}
                            className="w-56"
                          >
                            <SelectValue placeholder="Unmapped" />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value="__unmapped__">Unmapped (not linked)</SelectItem>
                            {tenderItems.map((item) => (
                              <SelectItem key={item.id} value={item.id}>
                                {item.position_number} · {item.short_text}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </td>
                      <td className="px-3 py-2 align-top">
                        <Label htmlFor={`edit-line-description-${line.key}`} className="sr-only">
                          Description for position {line.lineNumber}
                        </Label>
                        <Input
                          id={`edit-line-description-${line.key}`}
                          className="min-w-56"
                          value={line.description}
                          onChange={(event) =>
                            updateLine(line.key, { description: event.target.value })
                          }
                          disabled={update.isPending}
                        />
                      </td>
                      <td className="px-3 py-2 align-top">
                        <Input
                          aria-label={`Quantity for position ${line.lineNumber}`}
                          className="w-28"
                          inputMode="decimal"
                          value={line.quantity}
                          onChange={(event) =>
                            updateLine(line.key, { quantity: event.target.value })
                          }
                          disabled={update.isPending}
                        />
                      </td>
                      <td className="px-3 py-2 align-top">
                        <Select
                          value={line.unit}
                          onValueChange={(value) =>
                            updateLine(line.key, { unit: value as UnitOfMeasure })
                          }
                          disabled={update.isPending}
                        >
                          <SelectTrigger
                            aria-label={`Unit for position ${line.lineNumber}`}
                            className="w-32"
                          >
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            {UNITS.map((unit) => (
                              <SelectItem key={unit} value={unit}>
                                {unitLabel(unit)}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </td>
                      <td className="px-3 py-2 align-top">
                        <Input
                          aria-label={`Unit price for position ${line.lineNumber}`}
                          className="w-32"
                          inputMode="decimal"
                          value={line.unitPriceNet}
                          onChange={(event) =>
                            updateLine(line.key, { unitPriceNet: event.target.value })
                          }
                          disabled={update.isPending}
                        />
                      </td>
                      <td className="px-3 py-2 align-top">
                        <Input
                          aria-label={`MOQ for position ${line.lineNumber}`}
                          className="w-24"
                          inputMode="decimal"
                          value={line.moq}
                          onChange={(event) => updateLine(line.key, { moq: event.target.value })}
                          disabled={update.isPending}
                        />
                      </td>
                      <td className="px-3 py-2 align-top">
                        <Input
                          aria-label={`Pack size for position ${line.lineNumber}`}
                          className="w-24"
                          inputMode="numeric"
                          value={line.packSize}
                          onChange={(event) =>
                            updateLine(line.key, { packSize: event.target.value })
                          }
                          disabled={update.isPending}
                        />
                      </td>
                      <td className="px-3 py-2 align-top">
                        <Input
                          aria-label={`Delivery days for position ${line.lineNumber}`}
                          className="w-20"
                          inputMode="numeric"
                          value={line.deliveryDays}
                          onChange={(event) =>
                            updateLine(line.key, { deliveryDays: event.target.value })
                          }
                          disabled={update.isPending}
                        />
                      </td>
                      <td className="px-3 py-2 align-top">
                        <Input
                          aria-label={`Volume tiers for position ${line.lineNumber}`}
                          className="w-48"
                          placeholder="10=25.60, 50=24.00"
                          value={line.tiers}
                          onChange={(event) => updateLine(line.key, { tiers: event.target.value })}
                          disabled={update.isPending}
                        />
                      </td>
                      {PACKAGING_FIELDS.map((field) => {
                        const fieldId = `edit-quote-pkg-${line.key}-${field.key}`
                        const fieldError = packagingErrorFor(line, field.key)
                        return (
                          <td key={field.key} className="px-3 py-2 align-top">
                            <Input
                              id={fieldId}
                              aria-label={`${field.label} for position ${line.lineNumber}`}
                              className="w-24"
                              inputMode={field.integer ? 'numeric' : 'decimal'}
                              placeholder="optional"
                              value={linePackagingValues(line)[field.key]}
                              onChange={(event) =>
                                updateLine(line.key, packagingPatch(field.key, event.target.value))
                              }
                              onBlur={() => markTouched(`pkg-${line.key}-${field.key}`)}
                              aria-invalid={fieldError !== undefined ? true : undefined}
                              aria-describedby={
                                fieldError !== undefined ? `${fieldId}-error` : undefined
                              }
                              disabled={update.isPending}
                            />
                            {fieldError !== undefined ? (
                              <p
                                id={`${fieldId}-error`}
                                role="alert"
                                className="mt-1 max-w-32 text-xs text-destructive"
                              >
                                {fieldError}
                              </p>
                            ) : null}
                          </td>
                        )
                      })}
                      <td className="px-3 py-2 align-top">
                        <Input
                          aria-label={`Notes for position ${line.lineNumber}`}
                          className="w-48"
                          value={line.notes}
                          onChange={(event) => updateLine(line.key, { notes: event.target.value })}
                          disabled={update.isPending}
                        />
                      </td>
                      <td className="px-3 py-2 align-top">
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          aria-label={`Remove position ${line.lineNumber}`}
                          disabled={update.isPending || lines.length <= 1}
                          onClick={() => removeLine(line.key)}
                        >
                          <Trash2 />
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="text-xs text-muted-foreground">
              Volume tiers use comma-separated <span className="font-mono">quantity=price</span>{' '}
              pairs with increasing quantities. Packaging conversion factors store the auditable
              unit factors used when pricing a tender in a different unit. Unmapped lines can be
              assigned to a tender position above.
            </p>
          </fieldset>

          {update.isError ? (
            <p
              role="alert"
              className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-xs text-destructive"
            >
              {apiErrorMessage(update.error)}
            </p>
          ) : null}

          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={update.isPending}>
              Cancel
            </Button>
            <Button type="submit" disabled={update.isPending}>
              {update.isPending ? <Loader2 className="animate-spin" /> : <Save />}
              Save changes
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
