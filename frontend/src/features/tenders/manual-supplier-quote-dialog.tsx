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
import {
  PACKAGING_FIELDS,
  packagingFieldError,
  parsePackagingValues,
} from '@/features/tenders/packaging'
import type { PackagingKey, PackagingValues } from '@/features/tenders/packaging'
import type { ManualSupplierQuoteRequest, Tender, UnitOfMeasure } from '@/types/domain'

export interface ManualSupplierQuotePrefill {
  tenderItemId: string
  supplierName: string | null
  description: string
  unitPriceNet: string | null
  packSize: number | null
  moq: string | null
  unit: UnitOfMeasure | null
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
  unitsPerCarton: string
  unitsPerPalette: string
  cartonsPerPalette: string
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
    unitsPerCarton: '',
    unitsPerPalette: '',
    cartonsPerPalette: '',
    metersPerRoll: '',
    deliveryDays: '',
    notes: '',
  }
}

function extrasPackaging(extra: LineExtras): PackagingValues {
  return {
    units_per_pack: extra.unitsPerPack,
    packs_per_carton: extra.packsPerCarton,
    units_per_carton: extra.unitsPerCarton,
    units_per_palette: extra.unitsPerPalette,
    cartons_per_palette: extra.cartonsPerPalette,
    meters_per_roll: extra.metersPerRoll,
  }
}

function packagingPatch(key: PackagingKey, value: string): Partial<LineExtras> {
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

function parseOptionalDays(raw: string): number | null | 'invalid' {
  const normalized = raw.trim()
  if (normalized.length === 0) {
    return null
  }
  if (!/^\d+$/.test(normalized)) {
    return 'invalid'
  }
  const days = Number.parseInt(normalized, 10)
  return days <= 365 ? days : 'invalid'
}

function parseOptionalPack(raw: string): number | null | 'invalid' {
  const normalized = raw.trim()
  if (normalized.length === 0) {
    return null
  }
  if (!/^\d+$/.test(normalized)) {
    return 'invalid'
  }
  const pack = Number.parseInt(normalized, 10)
  return pack > 0 && pack <= 1_000_000 ? pack : 'invalid'
}

function parseTierInput(raw: string): {
  tiers: { min_quantity: string; unit_price_net: string }[]
  error: string | null
} {
  if (raw.trim().length === 0) {
    return { tiers: [], error: null }
  }
  const parts = raw
    .split(/[,;]+/)
    .map((part) => part.trim())
    .filter(Boolean)
  const tiers: { min_quantity: string; unit_price_net: string }[] = []
  let previous = 0
  for (const part of parts) {
    const pieces = part.split('=')
    if (pieces.length !== 2) {
      return { tiers: [], error: 'Use quantity=price pairs, for example 10=25.60, 50=24.00.' }
    }
    const min = parseQuantity(pieces[0] ?? '')
    const price = parseQuantity(pieces[1] ?? '')
    if (min === null || price === null) {
      return { tiers: [], error: 'Tier quantities and prices must be positive with up to four decimals.' }
    }
    const numericMin = Number.parseFloat(min)
    if (numericMin <= previous) {
      return { tiers: [], error: 'Tier quantities must be strictly increasing without duplicates.' }
    }
    previous = numericMin
    tiers.push({ min_quantity: min, unit_price_net: price })
  }
  return { tiers, error: null }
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
  include?: string
  costs: Record<string, string>
  quantities: Record<string, string>
  moqs: Record<string, string>
  packs: Record<string, string>
  tiers: Record<string, string>
  lineDeliveryDays: Record<string, string>
  packaging: Record<string, string>
  packagingFields: Record<string, string>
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
  const [included, setIncluded] = React.useState<Record<string, boolean>>(() =>
    Object.fromEntries(tender.items.map((item) => [item.id, true])),
  )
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
          ...defaultExtras(
            prefill != null && item.id === prefill.tenderItemId && prefill.unit !== null
              ? prefill.unit
              : item.unit,
          ),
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

  const selectedItems = tender.items.filter((item) => included[item.id] !== false)
  const displayDescription = (itemId: string, fallback: string): string =>
    prefill != null && itemId === prefill.tenderItemId && prefill.description.trim().length > 0
      ? prefill.description.trim()
      : fallback

  const updateExtra = (itemId: string, patch: Partial<LineExtras>): void => {
    setExtras((current) => ({
      ...current,
      [itemId]: {
        ...(current[itemId] ?? defaultExtras('STUECK')),
        ...patch,
      },
    }))
  }

  const packagingFieldErrors: Record<string, string> = {}
  const packagingRowErrors: Record<string, string> = {}
  for (const item of selectedItems) {
    const extra = extras[item.id] ?? defaultExtras(item.unit)
    const values = extrasPackaging(extra)
    for (const field of PACKAGING_FIELDS) {
      const message = packagingFieldError(field.key, values[field.key])
      if (message !== null) {
        packagingFieldErrors[`${item.id}:${field.key}`] = message
        if (packagingRowErrors[item.id] === undefined) {
          packagingRowErrors[item.id] = message
        }
      }
    }
  }

  const errors: FieldErrors = {
    costs: Object.fromEntries(
      selectedItems
        .filter((item) => parseCost(costs[item.id] ?? '') === null)
        .map((item) => [item.id, 'Enter a positive unit price with up to four decimals.']),
    ),
    quantities: Object.fromEntries(
      selectedItems
        .filter((item) => parseQuantity(quantities[item.id] ?? '') === null)
        .map((item) => [item.id, 'Enter a positive quantity with up to four decimals.']),
    ),
    moqs: Object.fromEntries(
      selectedItems.flatMap((item) => {
        const extra = extras[item.id] ?? defaultExtras(item.unit)
        const raw = extra.moq.trim()
        return raw.length > 0 && parseQuantity(raw) === null
          ? [[item.id, 'Enter a positive MOQ with up to four decimals.']]
          : []
      }),
    ),
    packs: Object.fromEntries(
      selectedItems.flatMap((item) => {
        const extra = extras[item.id] ?? defaultExtras(item.unit)
        return parseOptionalPack(extra.pack) === 'invalid'
          ? [[item.id, 'Pack size must be a whole number between 1 and 1,000,000.']]
          : []
      }),
    ),
    tiers: Object.fromEntries(
      selectedItems.flatMap((item) => {
        const extra = extras[item.id] ?? defaultExtras(item.unit)
        const parsed = parseTierInput(extra.tiers)
        return parsed.error !== null ? [[item.id, parsed.error]] : []
      }),
    ),
    lineDeliveryDays: Object.fromEntries(
      selectedItems.flatMap((item) => {
        const extra = extras[item.id] ?? defaultExtras(item.unit)
        return parseOptionalDays(extra.deliveryDays) === 'invalid'
          ? [[item.id, 'Delivery days must be a whole number between 0 and 365.']]
          : []
      }),
    ),
    packaging: packagingRowErrors,
    packagingFields: packagingFieldErrors,
    ...(selectedItems.length === 0
      ? { include: 'Include at least one tender position with a valid positive price.' }
      : {}),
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
    errors.include !== undefined ||
    Object.keys(errors.costs).length > 0 ||
    Object.keys(errors.quantities).length > 0 ||
    Object.keys(errors.moqs).length > 0 ||
    Object.keys(errors.packs).length > 0 ||
    Object.keys(errors.tiers).length > 0 ||
    Object.keys(errors.lineDeliveryDays).length > 0 ||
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
    field:
      | 'supplierName'
      | 'supplierEmail'
      | 'quoteReference'
      | 'validUntil'
      | 'deliveryDays'
      | 'include',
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

  const moqError = (itemId: string): string | undefined => {
    const message = errors.moqs[itemId]
    return attempted || touched.has(`moq-${itemId}`) ? message : undefined
  }

  const packError = (itemId: string): string | undefined => {
    const message = errors.packs[itemId]
    return attempted || touched.has(`pack-${itemId}`) ? message : undefined
  }

  const tierError = (itemId: string): string | undefined => {
    const message = errors.tiers[itemId]
    return attempted || touched.has(`tiers-${itemId}`) ? message : undefined
  }

  const lineDaysError = (itemId: string): string | undefined => {
    const message = errors.lineDeliveryDays[itemId]
    return attempted || touched.has(`line-days-${itemId}`) ? message : undefined
  }

  const packagingFieldVisibleError = (itemId: string, key: PackagingKey): string | undefined => {
    const message = errors.packagingFields[`${itemId}:${key}`]
    return attempted || touched.has(`packaging-${itemId}-${key}`) ? message : undefined
  }

  const focusFirstInvalid = (): void => {
    const fields = [
      'supplierName',
      'supplierEmail',
      'quoteReference',
      'validUntil',
      'deliveryDays',
    ] as const
    const first = fields.find((field) => errors[field] !== undefined)
    if (first !== undefined) {
      formRef.current?.querySelector<HTMLElement>(`#quote-${first}`)?.focus()
      return
    }
    if (errors.include !== undefined && tender.items[0] !== undefined) {
      formRef.current
        ?.querySelector<HTMLElement>(`#quote-include-${tender.items[0].id}`)
        ?.focus()
      return
    }
    const firstQuantity = selectedItems.find((item) => errors.quantities[item.id] !== undefined)
    if (firstQuantity !== undefined) {
      formRef.current?.querySelector<HTMLElement>(`#quote-quantity-${firstQuantity.id}`)?.focus()
      return
    }
    const firstCost = selectedItems.find((item) => errors.costs[item.id] !== undefined)
    if (firstCost !== undefined) {
      formRef.current?.querySelector<HTMLElement>(`#quote-cost-${firstCost.id}`)?.focus()
      return
    }
    const firstLineIssue = selectedItems.find(
      (item) =>
        errors.moqs[item.id] !== undefined ||
        errors.packs[item.id] !== undefined ||
        errors.tiers[item.id] !== undefined ||
        errors.lineDeliveryDays[item.id] !== undefined ||
        errors.packaging[item.id] !== undefined,
    )
    if (firstLineIssue !== undefined) {
      const suffix =
        errors.moqs[firstLineIssue.id] !== undefined
          ? 'moq'
          : errors.packs[firstLineIssue.id] !== undefined
            ? 'pack'
            : errors.tiers[firstLineIssue.id] !== undefined
              ? 'tiers'
              : errors.lineDeliveryDays[firstLineIssue.id] !== undefined
                ? 'days'
                : `packaging-${PACKAGING_FIELDS.find((field) =>
                    errors.packagingFields[`${firstLineIssue.id}:${field.key}`] !== undefined,
                  )?.key ?? 'units_per_pack'}`
      formRef.current
        ?.querySelector<HTMLElement>(`#quote-${suffix}-${firstLineIssue.id}`)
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
    const lines = selectedItems.map((item, index) => {
      const cost = parseCost(costs[item.id] ?? '')
      if (cost === null) {
        throw new Error('validated cost missing')
      }
      const quantity = parseQuantity(quantities[item.id] ?? '')
      if (quantity === null) {
        throw new Error('validated quantity missing')
      }
      const extra = extras[item.id] ?? defaultExtras(item.unit)
      const moq = extra.moq.trim().length > 0 ? parseQuantity(extra.moq) : null
      if (extra.moq.trim().length > 0 && moq === null) {
        throw new Error('validated MOQ missing')
      }
      const pack = parseOptionalPack(extra.pack)
      if (pack === 'invalid') {
        throw new Error('validated pack size missing')
      }
      const parsedPackaging = parsePackagingValues(extrasPackaging(extra))
      if (parsedPackaging.error !== null) {
        throw new Error(parsedPackaging.error)
      }
      const deliveryDays = parseOptionalDays(extra.deliveryDays)
      if (deliveryDays === 'invalid') {
        throw new Error('validated line delivery days missing')
      }
      const parsedTiers = parseTierInput(extra.tiers)
      if (parsedTiers.error !== null) {
        throw new Error(parsedTiers.error)
      }
      return {
        line_number: index + 1,
        description: displayDescription(item.id, item.short_text),
        tender_item_id: item.id,
        quantity,
        unit: extra.unit,
        unit_price_net: cost,
        ...(moq !== null ? { moq } : {}),
        ...(pack !== null ? { pack_size: pack } : {}),
        ...(deliveryDays !== null ? { delivery_days: deliveryDays } : {}),
        ...(extra.notes.trim().length > 0 ? { notes: extra.notes.trim() } : {}),
        ...(parsedTiers.tiers.length > 0 ? { volume_tiers: parsedTiers.tiers } : {}),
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
              Include the tender positions this supplier can quote and enter one positive supplier
              unit price per included position. The comparison total is calculated from the quoted
              quantities.
            </p>
            {visibleError('include') !== undefined ? (
              <p role="alert" className="text-xs text-destructive">
                {visibleError('include')}
              </p>
            ) : null}
            <div className="max-h-64 overflow-auto rounded-md border border-border">
              <table className="w-full min-w-[2040px] border-collapse text-left text-sm">
                <caption className="sr-only">Tender positions with supplier unit prices</caption>
                <thead className="sticky top-0 z-10 bg-card">
                  <tr className="border-b border-border">
                    <th scope="col" className="px-3 py-2 text-xs font-medium uppercase">
                      Include
                    </th>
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
                    const moqErr = moqError(item.id)
                    const packErr = packError(item.id)
                    const tiersErr = tierError(item.id)
                    const lineDaysErr = lineDaysError(item.id)
                    const inputId = `quote-cost-${item.id}`
                    const quantityId = `quote-quantity-${item.id}`
                    const moqId = `quote-moq-${item.id}`
                    const packId = `quote-pack-${item.id}`
                    const tiersId = `quote-tiers-${item.id}`
                    const daysId = `quote-days-${item.id}`
                    const extra = extras[item.id] ?? defaultExtras(item.unit)
                    const values = extrasPackaging(extra)
                    const isIncluded = included[item.id] !== false
                    return (
                      <tr
                        key={item.id}
                        className={
                          isIncluded
                            ? 'border-b border-border last:border-0'
                            : 'border-b border-border bg-muted/30 opacity-70 last:border-0'
                        }
                      >
                        <td className="px-3 py-2 align-top">
                          <input
                            id={`quote-include-${item.id}`}
                            type="checkbox"
                            aria-label={`Include position ${item.position_number}`}
                            checked={isIncluded}
                            onChange={(event) => {
                              setIncluded((current) => ({
                                ...current,
                                [item.id]: event.target.checked,
                              }))
                              markTouched('include')
                            }}
                            disabled={create.isPending}
                            className="h-4 w-4 rounded border-border"
                          />
                        </td>
                        <td className="px-3 py-2 align-top font-mono text-xs">
                          {item.position_number}
                        </td>
                        <td className="max-w-56 px-3 py-2 align-top text-xs">
                          <span className="block">
                            {displayDescription(item.id, item.short_text)}
                          </span>
                          {prefill !== null &&
                          prefill !== undefined &&
                          prefill.tenderItemId === item.id ? (
                            <span className="mt-0.5 block text-[11px] text-muted-foreground">
                              Prefilled from catalogue match
                            </span>
                          ) : null}
                        </td>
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
                            disabled={create.isPending || !isIncluded}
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
                            disabled={create.isPending || !isIncluded}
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
                            disabled={create.isPending || !isIncluded}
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
                            id={moqId}
                            aria-label={`MOQ for position ${item.position_number}`}
                            className="w-24"
                            inputMode="decimal"
                            placeholder="optional"
                            value={extra.moq}
                            onChange={(event) =>
                              updateExtra(item.id, { moq: event.target.value })
                            }
                            onBlur={() => markTouched(`moq-${item.id}`)}
                            aria-invalid={moqErr !== undefined ? true : undefined}
                            aria-describedby={moqErr !== undefined ? `${moqId}-error` : undefined}
                            disabled={create.isPending || !isIncluded}
                          />
                          {moqErr !== undefined ? (
                            <p
                              id={`${moqId}-error`}
                              role="alert"
                              className="mt-1 max-w-32 text-xs text-destructive"
                            >
                              {moqErr}
                            </p>
                          ) : null}
                        </td>
                        <td className="px-3 py-2 align-top">
                          <Input
                            id={packId}
                            aria-label={`Pack size for position ${item.position_number}`}
                            className="w-24"
                            inputMode="numeric"
                            placeholder="optional"
                            value={extra.pack}
                            onChange={(event) =>
                              updateExtra(item.id, { pack: event.target.value })
                            }
                            onBlur={() => markTouched(`pack-${item.id}`)}
                            aria-invalid={packErr !== undefined ? true : undefined}
                            aria-describedby={
                              packErr !== undefined ? `${packId}-error` : undefined
                            }
                            disabled={create.isPending || !isIncluded}
                          />
                          {packErr !== undefined ? (
                            <p
                              id={`${packId}-error`}
                              role="alert"
                              className="mt-1 max-w-32 text-xs text-destructive"
                            >
                              {packErr}
                            </p>
                          ) : null}
                        </td>
                        <td className="px-3 py-2 align-top">
                          <Input
                            id={tiersId}
                            aria-label={`Volume tiers for position ${item.position_number}`}
                            className="w-48"
                            placeholder="10=25.60, 50=24.00"
                            value={extra.tiers}
                            onChange={(event) =>
                              updateExtra(item.id, { tiers: event.target.value })
                            }
                            onBlur={() => markTouched(`tiers-${item.id}`)}
                            aria-invalid={tiersErr !== undefined ? true : undefined}
                            aria-describedby={
                              tiersErr !== undefined ? `${tiersId}-error` : undefined
                            }
                            disabled={create.isPending || !isIncluded}
                          />
                          {tiersErr !== undefined ? (
                            <p
                              id={`${tiersId}-error`}
                              role="alert"
                              className="mt-1 max-w-48 text-xs text-destructive"
                            >
                              {tiersErr}
                            </p>
                          ) : null}
                        </td>
                        {PACKAGING_FIELDS.map((field) => {
                          const fieldId = `quote-packaging-${item.id}-${field.key}`
                          const fieldErr = packagingFieldVisibleError(item.id, field.key)
                          return (
                            <td key={field.key} className="px-3 py-2 align-top">
                              <Input
                                id={fieldId}
                                aria-label={`${field.label} for position ${item.position_number}`}
                                className="w-24"
                                inputMode={field.integer ? 'numeric' : 'decimal'}
                                placeholder="optional"
                                value={values[field.key]}
                                onChange={(event) =>
                                  updateExtra(item.id, packagingPatch(field.key, event.target.value))
                                }
                                onBlur={() =>
                                  markTouched(`packaging-${item.id}-${field.key}`)
                                }
                                aria-invalid={fieldErr !== undefined ? true : undefined}
                                aria-describedby={
                                  fieldErr !== undefined ? `${fieldId}-error` : undefined
                                }
                                disabled={create.isPending || !isIncluded}
                              />
                              {fieldErr !== undefined ? (
                                <p
                                  id={`${fieldId}-error`}
                                  role="alert"
                                  className="mt-1 max-w-32 text-xs text-destructive"
                                >
                                  {fieldErr}
                                </p>
                              ) : null}
                            </td>
                          )
                        })}
                        <td className="px-3 py-2 align-top">
                          <Input
                            id={daysId}
                            aria-label={`Delivery days for position ${item.position_number}`}
                            className="w-20"
                            inputMode="numeric"
                            placeholder="optional"
                            value={extra.deliveryDays}
                            onChange={(event) =>
                              updateExtra(item.id, { deliveryDays: event.target.value })
                            }
                            onBlur={() => markTouched(`line-days-${item.id}`)}
                            aria-invalid={lineDaysErr !== undefined ? true : undefined}
                            aria-describedby={
                              lineDaysErr !== undefined ? `${daysId}-error` : undefined
                            }
                            disabled={create.isPending || !isIncluded}
                          />
                          {lineDaysErr !== undefined ? (
                            <p
                              id={`${daysId}-error`}
                              role="alert"
                              className="mt-1 max-w-28 text-xs text-destructive"
                            >
                              {lineDaysErr}
                            </p>
                          ) : null}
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
                            disabled={create.isPending || !isIncluded}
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
