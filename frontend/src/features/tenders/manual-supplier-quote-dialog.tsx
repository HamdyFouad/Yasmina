import * as React from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Loader2, Plus } from 'lucide-react'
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
import { createSupplierQuote } from '@/lib/sourcing-api'
import { formatQuantity } from '@/lib/utils'
import { parsePackagingValues } from '@/features/tenders/packaging'
import type { ManualSupplierQuoteRequest, Tender, UnitOfMeasure } from '@/types/domain'

export interface ManualSupplierQuotePrefill {
  tenderItemId: string
  supplierName: string | null
  description: string
  unitPriceNet: string | null
  packSize: number | null
  moq: string | null
}

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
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

interface LineExtras {
  moq: string
  pack: string
  tiers: string
  unit: UnitOfMeasure
  unitsPerPack: string
  packsPerCarton: string
  unitsPerPalette: string
  metersPerRoll: string
  deliveryDays: string
  notes: string
}

function defaultExtras(unit: UnitOfMeasure): LineExtras {
  return {
    moq: '',
    pack: '',
    tiers: '',
    unit,
    unitsPerPack: '',
    packsPerCarton: '',
    unitsPerPalette: '',
    metersPerRoll: '',
    deliveryDays: '',
    notes: '',
  }
}

interface QuoteForm {
  supplierName: string
  supplierEmail: string
  quoteReference: string
  validUntil: string
  deliveryDays: string
  incoterms: string
  paymentTerms: string
}

interface FieldErrors {
  supplierName?: string
  supplierEmail?: string
  quoteReference?: string
  validUntil?: string
  deliveryDays?: string
  costs: Record<string, string>
  quantities: Record<string, string>
  packaging: Record<string, string>
}

function isoDateAfterDays(days: number): string {
  const date = new Date()
  date.setDate(date.getDate() + days)
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${date.getFullYear()}-${month}-${day}`
}

function parseCost(raw: string): string | null {
  const normalized = raw.trim().replace(',', '.')
  if (!/^\d+(?:\.\d{1,4})?$/.test(normalized)) {
    return null
  }
  const amount = Number.parseFloat(normalized)
  return Number.isFinite(amount) && amount > 0 ? amount.toFixed(4) : null
}

function parseQuantity(raw: string): string | null {
  const normalized = raw.trim().replace(',', '.')
  if (!/^\d+(?:\.\d{1,4})?$/.test(normalized)) {
    return null
  }
  const amount = Number.parseFloat(normalized)
  return Number.isFinite(amount) && amount > 0 ? amount.toFixed(4) : null
}

function parseDays(raw: string): number | null {
  const normalized = raw.trim()
  if (normalized.length === 0) {
    return null
  }
  if (!/^\d+$/.test(normalized)) {
    return null
  }
  const days = Number.parseInt(normalized, 10)
  return days <= 365 ? days : null
}

function FieldShell({
  id,
  label,
  hint,
  required = false,
  error,
  children,
}: {
  id: string
  label: string
  hint: string
  required?: boolean
  error?: string | undefined
  children: (props: { describedBy: string; invalid: boolean | undefined }) => React.ReactNode
}) {
  const hintId = `${id}-hint`
  const errorId = `${id}-error`
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>
        {label}
        {required ? <span aria-hidden="true"> *</span> : null}
      </Label>
      <p id={hintId} className="text-xs text-muted-foreground">
        {hint}
      </p>
      {children({
        describedBy: error !== undefined ? `${hintId} ${errorId}` : hintId,
        invalid: error !== undefined ? true : undefined,
      })}
      {error !== undefined ? (
        <p id={errorId} className="text-xs text-destructive">
          <span aria-hidden="true">! </span>
          {error}
        </p>
      ) : null}
    </div>
  )
}

export function ManualSupplierQuoteDialog({
  tender,
  onClose,
  prefill = null,
}: {
  tender: Tender
  onClose: () => void
  prefill?: ManualSupplierQuotePrefill | null
}) {
  const queryClient = useQueryClient()
  const formRef = React.useRef<HTMLFormElement>(null)
  const supplierRef = React.useRef<HTMLInputElement>(null)
  const [attempted, setAttempted] = React.useState(false)
  const [touched, setTouched] = React.useState<ReadonlySet<string>>(new Set())
  const [form, setForm] = React.useState<QuoteForm>(() => ({
    supplierName: prefill?.supplierName ?? '',
    supplierEmail: '',
    quoteReference: `SQ-${tender.tender_number}-${Date.now().toString(36).toUpperCase()}`,
    validUntil: isoDateAfterDays(30),
    deliveryDays: '',
    incoterms: '',
    paymentTerms: '',
  }))
  const [costs, setCosts] = React.useState<Record<string, string>>(() =>
    Object.fromEntries(
      tender.items.map((item) => [
        item.id,
        prefill != null &&
        item.id === prefill.tenderItemId &&
        prefill.unitPriceNet !== null
          ? prefill.unitPriceNet
          : '',
      ]),
    ),
  )
  const [extras, setExtras] = React.useState<Record<string, LineExtras>>(() =>
    Object.fromEntries(
      tender.items.map((item) => [
        item.id,
        {
          ...defaultExtras(item.unit),
          moq:
            prefill != null &&
            item.id === prefill.tenderItemId &&
            prefill.moq != null
              ? prefill.moq
              : '',
          pack:
            prefill != null &&
            item.id === prefill.tenderItemId &&
            prefill.packSize != null
              ? prefill.packSize.toString()
              : '',
        },
      ]),
    ),
  )
  const [quantities, setQuantities] = React.useState<Record<string, string>>(() =>
    Object.fromEntries(tender.items.map((item) => [item.id, item.quantity])),
  )

  const updateExtra = (itemId: string, patch: Partial<LineExtras>): void => {
    setExtras((current) => ({
      ...current,
      [itemId]: {
        ...(current[itemId] ?? defaultExtras('STUECK')),
        ...patch,
      },
    }))
  }

  const errors: FieldErrors = {
    costs: Object.fromEntries(
      tender.items
        .filter((item) => parseCost(costs[item.id] ?? '') === null)
        .map((item) => [item.id, 'Enter a positive unit price with up to four decimals.']),
    ),
    quantities: Object.fromEntries(
      tender.items
        .filter((item) => parseQuantity(quantities[item.id] ?? '') === null)
        .map((item) => [item.id, 'Enter a positive quantity with up to four decimals.']),
    ),
    packaging: Object.fromEntries(
      tender.items.flatMap((item) => {
        const extra = extras[item.id] ?? defaultExtras(item.unit)
        const parsed = parsePackagingValues({
          units_per_pack: extra.unitsPerPack,
          packs_per_carton: extra.packsPerCarton,
          units_per_palette: extra.unitsPerPalette,
          meters_per_roll: extra.metersPerRoll,
        })
        return parsed.error !== null ? [[item.id, parsed.error]] : []
      }),
    ),
    ...(form.supplierName.trim().length === 0
      ? { supplierName: 'Enter the supplier name.' }
      : {}),
    ...(form.supplierEmail.trim().length > 0 && !EMAIL_RE.test(form.supplierEmail.trim())
      ? { supplierEmail: 'Enter an e-mail address like name@example.com.' }
      : {}),
    ...(form.quoteReference.trim().length === 0
      ? { quoteReference: 'Enter the supplier quote reference.' }
      : {}),
    ...(!/^\d{4}-\d{2}-\d{2}$/.test(form.validUntil) ||
    Number.isNaN(Date.parse(`${form.validUntil}T00:00:00`))
      ? { validUntil: 'Choose a valid date.' }
      : {}),
    ...(form.deliveryDays.trim().length > 0 && parseDays(form.deliveryDays) === null
      ? { deliveryDays: 'Enter a whole number of days between 0 and 365.' }
      : {}),
  }

  const hasErrors =
    errors.supplierName !== undefined ||
    errors.supplierEmail !== undefined ||
    errors.quoteReference !== undefined ||
    errors.validUntil !== undefined ||
    errors.deliveryDays !== undefined ||
    Object.keys(errors.costs).length > 0 ||
    Object.keys(errors.quantities).length > 0 ||
    Object.keys(errors.packaging).length > 0

  const create = useMutation({
    mutationFn: (payload: ManualSupplierQuoteRequest) => createSupplierQuote(payload),
    onSuccess: async (data) => {
      toast.success(`Supplier quote ${data.quote.quote_reference} saved`, {
        description: `${data.quote.supplier_name} · ${data.quote.line_count} line(s)`,
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['supplier-quotes', tender.id] }),
        queryClient.invalidateQueries({ queryKey: ['tender', tender.id] }),
        queryClient.invalidateQueries({ queryKey: ['ops', 'summary'] }),
      ])
      onClose()
    },
  })

  const setField = (field: keyof QuoteForm, value: string): void => {
    setForm((current) => ({ ...current, [field]: value }))
  }

  const markTouched = (field: string): void => {
    setTouched((current) => new Set(current).add(field))
  }

  const visibleError = (
    field: keyof Omit<FieldErrors, 'costs' | 'quantities' | 'packaging'>,
  ): string | undefined => {
    const message = errors[field]
    return attempted || touched.has(field) ? message : undefined
  }

  const costError = (itemId: string): string | undefined => {
    const message = errors.costs[itemId]
    return attempted || touched.has(itemId) ? message : undefined
  }

  const quantityError = (itemId: string): string | undefined => {
    const message = errors.quantities[itemId]
    return attempted || touched.has(`quantity-${itemId}`) ? message : undefined
  }

  const packagingError = (itemId: string): string | undefined => {
    const message = errors.packaging[itemId]
    return attempted || touched.has(`packaging-${itemId}`) ? message : undefined
  }

  const focusFirstInvalid = (): void => {
    const fields: (keyof Omit<FieldErrors, 'costs' | 'quantities' | 'packaging'>)[] = [
      'supplierName',
      'supplierEmail',
      'quoteReference',
      'validUntil',
      'deliveryDays',
    ]
    const first = fields.find((field) => errors[field] !== undefined)
    if (first !== undefined) {
      formRef.current?.querySelector<HTMLElement>(`#quote-${first}`)?.focus()
      return
    }
    const firstQuantity = tender.items.find((item) => errors.quantities[item.id] !== undefined)
    if (firstQuantity !== undefined) {
      formRef.current?.querySelector<HTMLElement>(`#quote-quantity-${firstQuantity.id}`)?.focus()
      return
    }
    const firstCost = tender.items.find((item) => errors.costs[item.id] !== undefined)
    if (firstCost !== undefined) {
      formRef.current?.querySelector<HTMLElement>(`#quote-cost-${firstCost.id}`)?.focus()
      return
    }
    const firstPackaging = tender.items.find((item) => errors.packaging[item.id] !== undefined)
    if (firstPackaging !== undefined) {
      formRef.current
        ?.querySelector<HTMLElement>(`#quote-packaging-${firstPackaging.id}`)
        ?.focus()
    }
  }

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    setAttempted(true)
    if (create.isPending) {
      return
    }
    if (hasErrors) {
      focusFirstInvalid()
      return
    }
    const lines = tender.items.map((item, index) => {
      const cost = parseCost(costs[item.id] ?? '')
      if (cost === null) {
        throw new Error('validated cost missing')
      }
      const quantity = parseQuantity(quantities[item.id] ?? '')
      if (quantity === null) {
        throw new Error('validated quantity missing')
      }
      const extra = extras[item.id] ?? defaultExtras(item.unit)
      const moq = Number.parseFloat(extra.moq.replace(',', '.'))
      const pack = Number.parseInt(extra.pack, 10)
      const parsedPackaging = parsePackagingValues({
        units_per_pack: extra.unitsPerPack,
        packs_per_carton: extra.packsPerCarton,
        units_per_palette: extra.unitsPerPalette,
        meters_per_roll: extra.metersPerRoll,
      })
      if (parsedPackaging.error !== null) {
        throw new Error(parsedPackaging.error)
      }
      const deliveryDays =
        extra.deliveryDays.trim().length > 0 ? parseDays(extra.deliveryDays) : null
      const tiers = extra.tiers
        .split(/[,;]+/)
        .map((part) => part.trim())
        .filter(Boolean)
        .flatMap((part) => {
          const [minimum, price] = part.split('=')
          const minQuantity = Number.parseFloat((minimum ?? '').trim().replace(',', '.'))
          const unitPrice = Number.parseFloat((price ?? '').trim().replace(',', '.'))
          return Number.isFinite(minQuantity) && Number.isFinite(unitPrice) && minQuantity > 0
            ? [{ min_quantity: String(minQuantity), unit_price_net: String(unitPrice) }]
            : []
        })
      return {
        line_number: index + 1,
        description:
          item.id === prefill?.tenderItemId && prefill.description
            ? prefill.description
            : item.short_text,
        tender_item_id: item.id,
        quantity,
        unit: extra.unit,
        unit_price_net: cost,
        ...(Number.isFinite(moq) && moq > 0 ? { moq: String(moq) } : {}),
        ...(Number.isFinite(pack) && pack > 0 ? { pack_size: pack } : {}),
        ...(deliveryDays !== null ? { delivery_days: deliveryDays } : {}),
        ...(extra.notes.trim().length > 0 ? { notes: extra.notes.trim() } : {}),
        ...(tiers.length > 0 ? { volume_tiers: tiers } : {}),
        ...(Object.keys(parsedPackaging.attributes).length > 0
          ? { attributes: parsedPackaging.attributes }
          : {}),
      }
    })
    create.mutate({
      tender_id: tender.id,
      supplier_name: form.supplierName.trim(),
      ...(form.supplierEmail.trim().length > 0
        ? { supplier_contact_email: form.supplierEmail.trim() }
        : {}),
      quote_reference: form.quoteReference.trim(),
      valid_until: form.validUntil,
      ...(form.incoterms.trim().length > 0 ? { incoterms: form.incoterms.trim() } : {}),
      ...(form.paymentTerms.trim().length > 0
        ? { payment_terms: form.paymentTerms.trim() }
        : {}),
      delivery_days: parseDays(form.deliveryDays),
      lines,
    })
  }

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent
        className="max-h-[92vh] overflow-y-auto sm:max-w-3xl"
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          supplierRef.current?.focus()
        }}
      >
        <form ref={formRef} noValidate className="space-y-4" onSubmit={handleSubmit}>
          <DialogHeader>
            <DialogTitle>Add supplier quote</DialogTitle>
            <DialogDescription>
              Enter a manual quotation for {tender.tender_number}. It is stored beside incoming
              n8n quotes and can fulfil offer positions.
            </DialogDescription>
          </DialogHeader>

          {attempted && hasErrors ? (
            <p
              role="alert"
              className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive"
            >
              Fix the highlighted quote fields before saving.
            </p>
          ) : null}

          <div className="grid gap-3 sm:grid-cols-2">
            <FieldShell
              id="quote-supplierName"
              label="Supplier"
              hint="Legal supplier name used in the comparison."
              required
              error={visibleError('supplierName')}
            >
              {({ describedBy, invalid }) => (
                <Input
                  id="quote-supplierName"
                  ref={supplierRef}
                  name="supplierName"
                  value={form.supplierName}
                  onChange={(event) => setField('supplierName', event.target.value)}
                  onBlur={() => markTouched('supplierName')}
                  aria-invalid={invalid}
                  aria-describedby={describedBy}
                  autoComplete="organization"
                  disabled={create.isPending}
                />
              )}
            </FieldShell>
            <FieldShell
              id="quote-supplierEmail"
              label="Supplier e-mail"
              hint="Optional contact for follow-up questions."
              error={visibleError('supplierEmail')}
            >
              {({ describedBy, invalid }) => (
                <Input
                  id="quote-supplierEmail"
                  name="supplierEmail"
                  type="email"
                  value={form.supplierEmail}
                  onChange={(event) => setField('supplierEmail', event.target.value)}
                  onBlur={() => markTouched('supplierEmail')}
                  aria-invalid={invalid}
                  aria-describedby={describedBy}
                  autoComplete="email"
                  disabled={create.isPending}
                />
              )}
            </FieldShell>
            <FieldShell
              id="quote-quoteReference"
              label="Quote reference"
              hint="Supplier document number; unique per supplier."
              required
              error={visibleError('quoteReference')}
            >
              {({ describedBy, invalid }) => (
                <Input
                  id="quote-quoteReference"
                  name="quoteReference"
                  value={form.quoteReference}
                  onChange={(event) => setField('quoteReference', event.target.value)}
                  onBlur={() => markTouched('quoteReference')}
                  aria-invalid={invalid}
                  aria-describedby={describedBy}
                  autoComplete="off"
                  spellCheck={false}
                  disabled={create.isPending}
                />
              )}
            </FieldShell>
            <FieldShell
              id="quote-validUntil"
              label="Valid until"
              hint="Last day this supplier price can be used."
              required
              error={visibleError('validUntil')}
            >
              {({ describedBy, invalid }) => (
                <Input
                  id="quote-validUntil"
                  name="validUntil"
                  type="date"
                  value={form.validUntil}
                  onChange={(event) => setField('validUntil', event.target.value)}
                  onBlur={() => markTouched('validUntil')}
                  aria-invalid={invalid}
                  aria-describedby={describedBy}
                  disabled={create.isPending}
                />
              )}
            </FieldShell>
            <FieldShell
              id="quote-deliveryDays"
              label="Delivery days"
              hint="Optional lead time in calendar days."
              error={visibleError('deliveryDays')}
            >
              {({ describedBy, invalid }) => (
                <Input
                  id="quote-deliveryDays"
                  name="deliveryDays"
                  inputMode="numeric"
                  value={form.deliveryDays}
                  onChange={(event) => setField('deliveryDays', event.target.value)}
                  onBlur={() => markTouched('deliveryDays')}
                  aria-invalid={invalid}
                  aria-describedby={describedBy}
                  autoComplete="off"
                  disabled={create.isPending}
                />
              )}
            </FieldShell>
            <FieldShell
              id="quote-incoterms"
              label="Incoterms"
              hint="Optional delivery term, for example DAP."
            >
              {({ describedBy }) => (
                <Input
                  id="quote-incoterms"
                  name="incoterms"
                  value={form.incoterms}
                  onChange={(event) => setField('incoterms', event.target.value)}
                  aria-describedby={describedBy}
                  autoComplete="off"
                  spellCheck={false}
                  disabled={create.isPending}
                />
              )}
            </FieldShell>
            <div className="sm:col-span-2">
              <FieldShell
                id="quote-paymentTerms"
                label="Payment terms"
                hint="Optional supplier payment conditions."
              >
                {({ describedBy }) => (
                  <Textarea
                    id="quote-paymentTerms"
                    name="paymentTerms"
                    rows={2}
                    value={form.paymentTerms}
                    onChange={(event) => setField('paymentTerms', event.target.value)}
                    aria-describedby={describedBy}
                    disabled={create.isPending}
                  />
                )}
              </FieldShell>
            </div>
          </div>

          <fieldset className="space-y-3">
            <legend className="text-sm font-semibold">Position prices</legend>
            <p className="text-xs text-muted-foreground">
              Enter one supplier unit price per tender position. The comparison total is calculated
              from the quoted quantities.
            </p>
            <div className="max-h-64 overflow-auto rounded-md border border-border">
              <table className="w-full min-w-[1640px] border-collapse text-left text-sm">
                <caption className="sr-only">Tender positions with supplier unit prices</caption>
                <thead className="sticky top-0 bg-card">
                  <tr className="border-b border-border">
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Pos.
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Description
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Quantity
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Supplier unit
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Unit price net
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      MOQ
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Pack size
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Volume tiers
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Units/pack
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Packs/carton
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Units/palette
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Meters/roll
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Delivery days
                    </th>
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Notes
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {tender.items.map((item) => {
                    const error = costError(item.id)
                    const qtyError = quantityError(item.id)
                    const pkgError = packagingError(item.id)
                    const inputId = `quote-cost-${item.id}`
                    const quantityId = `quote-quantity-${item.id}`
                    const packagingId = `quote-packaging-${item.id}`
                    const extra = extras[item.id] ?? defaultExtras(item.unit)
                    return (
                      <tr key={item.id} className="border-b border-border last:border-0">
                        <td className="px-3 py-2 align-top font-mono text-xs">
                          {item.position_number}
                        </td>
                        <td className="px-3 py-2 align-top">{item.short_text}</td>
                        <td className="px-3 py-2 align-top text-xs">
                          <Label htmlFor={quantityId} className="sr-only">
                            Quantity for position {item.position_number}
                          </Label>
                          <Input
                            id={quantityId}
                            name={`quantity-${item.id}`}
                            inputMode="decimal"
                            className="w-28"
                            value={quantities[item.id] ?? ''}
                            onChange={(event) =>
                              setQuantities((current) => ({
                                ...current,
                                [item.id]: event.target.value,
                              }))
                            }
                            onBlur={() => markTouched(`quantity-${item.id}`)}
                            aria-invalid={qtyError !== undefined ? true : undefined}
                            aria-describedby={
                              qtyError !== undefined ? `${quantityId}-error` : undefined
                            }
                            disabled={create.isPending}
                          />
                          <span className="mt-0.5 block text-[11px] text-muted-foreground">
                            Tender: {formatQuantity(item.quantity)} {unitLabel(item.unit)}
                          </span>
                          {qtyError !== undefined ? (
                            <p
                              id={`${quantityId}-error`}
                              role="alert"
                              className="mt-1 text-xs text-destructive"
                            >
                              {qtyError}
                            </p>
                          ) : null}
                        </td>
                        <td className="px-3 py-2 align-top">
                          <Select
                            value={extra.unit}
                            onValueChange={(value) =>
                              updateExtra(item.id, { unit: value as UnitOfMeasure })
                            }
                            disabled={create.isPending}
                          >
                            <SelectTrigger
                              aria-label={`Supplier unit for position ${item.position_number}`}
                              className="w-28"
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
                          <Label htmlFor={inputId} className="sr-only">
                            Supplier unit price for position {item.position_number}
                          </Label>
                          <Input
                            id={inputId}
                            name={`cost-${item.id}`}
                            inputMode="decimal"
                            className="w-32"
                            placeholder="0.0000"
                            autoComplete="off"
                            value={costs[item.id] ?? ''}
                            onChange={(event) =>
                              setCosts((current) => ({
                                ...current,
                                [item.id]: event.target.value,
                              }))
                            }
                            onBlur={() => markTouched(item.id)}
                            aria-invalid={error !== undefined ? true : undefined}
                            aria-describedby={error !== undefined ? `${inputId}-error` : undefined}
                            disabled={create.isPending}
                          />
                          {error !== undefined ? (
                            <p
                              id={`${inputId}-error`}
                              role="alert"
                              className="mt-1 text-xs text-destructive"
                            >
                              {error}
                            </p>
                          ) : null}
                        </td>
                        <td className="px-3 py-2 align-top">
                          <Input
                            aria-label={`MOQ for position ${item.position_number}`}
                            className="w-24"
                            inputMode="decimal"
                            placeholder="optional"
                            value={extra.moq}
                            onChange={(event) =>
                              updateExtra(item.id, { moq: event.target.value })
                            }
                            disabled={create.isPending}
                          />
                        </td>
                        <td className="px-3 py-2 align-top">
                          <Input
                            aria-label={`Pack size for position ${item.position_number}`}
                            className="w-24"
                            inputMode="numeric"
                            placeholder="optional"
                            value={extra.pack}
                            onChange={(event) =>
                              updateExtra(item.id, { pack: event.target.value })
                            }
                            disabled={create.isPending}
                          />
                        </td>
                        <td className="px-3 py-2 align-top">
                          <Input
                            aria-label={`Volume tiers for position ${item.position_number}`}
                            className="w-48"
                            placeholder="10=25.60, 50=24.00"
                            value={extra.tiers}
                            onChange={(event) =>
                              updateExtra(item.id, { tiers: event.target.value })
                            }
                            disabled={create.isPending}
                          />
                        </td>
                        <td className="px-3 py-2 align-top">
                          <Input
                            id={packagingId}
                            aria-label={`Units per pack for position ${item.position_number}`}
                            className="w-24"
                            inputMode="numeric"
                            placeholder="optional"
                            value={extra.unitsPerPack}
                            onChange={(event) =>
                              updateExtra(item.id, { unitsPerPack: event.target.value })
                            }
                            onBlur={() => markTouched(`packaging-${item.id}`)}
                            aria-invalid={pkgError !== undefined ? true : undefined}
                            aria-describedby={pkgError !== undefined ? `${packagingId}-error` : undefined}
                            disabled={create.isPending}
                          />
                          {pkgError !== undefined ? (
                            <p
                              id={`${packagingId}-error`}
                              role="alert"
                              className="mt-1 max-w-32 text-xs text-destructive"
                            >
                              {pkgError}
                            </p>
                          ) : null}
                        </td>
                        <td className="px-3 py-2 align-top">
                          <Input
                            aria-label={`Packs per carton for position ${item.position_number}`}
                            className="w-24"
                            inputMode="numeric"
                            placeholder="optional"
                            value={extra.packsPerCarton}
                            onChange={(event) =>
                              updateExtra(item.id, { packsPerCarton: event.target.value })
                            }
                            disabled={create.isPending}
                          />
                        </td>
                        <td className="px-3 py-2 align-top">
                          <Input
                            aria-label={`Units per palette for position ${item.position_number}`}
                            className="w-24"
                            inputMode="numeric"
                            placeholder="optional"
                            value={extra.unitsPerPalette}
                            onChange={(event) =>
                              updateExtra(item.id, { unitsPerPalette: event.target.value })
                            }
                            disabled={create.isPending}
                          />
                        </td>
                        <td className="px-3 py-2 align-top">
                          <Input
                            aria-label={`Meters per roll for position ${item.position_number}`}
                            className="w-24"
                            inputMode="decimal"
                            placeholder="optional"
                            value={extra.metersPerRoll}
                            onChange={(event) =>
                              updateExtra(item.id, { metersPerRoll: event.target.value })
                            }
                            disabled={create.isPending}
                          />
                        </td>
                        <td className="px-3 py-2 align-top">
                          <Input
                            aria-label={`Delivery days for position ${item.position_number}`}
                            className="w-20"
                            inputMode="numeric"
                            placeholder="optional"
                            value={extra.deliveryDays}
                            onChange={(event) =>
                              updateExtra(item.id, { deliveryDays: event.target.value })
                            }
                            disabled={create.isPending}
                          />
                        </td>
                        <td className="px-3 py-2 align-top">
                          <Input
                            aria-label={`Notes for position ${item.position_number}`}
                            className="w-48"
                            placeholder="optional"
                            value={extra.notes}
                            onChange={(event) =>
                              updateExtra(item.id, { notes: event.target.value })
                            }
                            disabled={create.isPending}
                          />
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </fieldset>

          {create.isError ? (
            <p
              role="alert"
              className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-xs text-destructive"
            >
              {apiErrorMessage(create.error)}
            </p>
          ) : null}

          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={create.isPending}>
              Cancel
            </Button>
            <Button type="submit" disabled={create.isPending}>
              {create.isPending ? <Loader2 className="animate-spin" /> : <Plus />}
              Save supplier quote
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
