import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Loader2, Plus, Trash2 } from 'lucide-react'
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
import { useAuth } from '@/features/auth/auth-context'
import { apiErrorMessage } from '@/lib/api-error'
import { convertPrivateToTender } from '@/lib/private-purchases-api'
import { createManualTender } from '@/lib/tenders-api'
import { fetchUsers } from '@/lib/users-api'
import type {
  Currency,
  ManualTenderPositionInput,
  Tender,
  UnitOfMeasure,
} from '@/types/domain'
import type { PrivateOpportunity } from '@/types/private-purchases'

const UNIT_OPTIONS: { value: UnitOfMeasure; label: string }[] = [
  { value: 'STUECK', label: 'Stück (STUECK)' },
  { value: 'KARTON', label: 'Karton (KARTON)' },
  { value: 'PACK', label: 'Pack (PACK)' },
  { value: 'ROLLE', label: 'Rolle (ROLLE)' },
  { value: 'PALETTE', label: 'Palette (PALETTE)' },
  { value: 'KILOGRAMM', label: 'Kilogramm (KILOGRAMM)' },
  { value: 'LITER', label: 'Liter (LITER)' },
  { value: 'METER', label: 'Meter (METER)' },
  { value: 'QUADRATMETER', label: 'Quadratmeter (QUADRATMETER)' },
]

const BUNDESLAENDER = [
  'Baden-Württemberg',
  'Bayern',
  'Berlin',
  'Brandenburg',
  'Bremen',
  'Hamburg',
  'Hessen',
  'Mecklenburg-Vorpommern',
  'Niedersachsen',
  'Nordrhein-Westfalen',
  'Rheinland-Pfalz',
  'Saarland',
  'Sachsen',
  'Sachsen-Anhalt',
  'Schleswig-Holstein',
  'Thüringen',
] as const

interface PositionDraft {
  key: string
  pos_nr: string
  short_text: string
  long_text: string
  quantity: string
  unit: UnitOfMeasure
}

function defaultDeadlineDate(daysFromNow = 14): string {
  const target = new Date(Date.now() + daysFromNow * 24 * 60 * 60 * 1000)
  return target.toISOString().slice(0, 10)
}

function deadlineIso(dateValue: string): string | null {
  const trimmed = dateValue.trim()
  if (trimmed.length === 0) {
    return null
  }
  return `${trimmed}T23:59:00Z`
}

function initialPositions(opportunity?: PrivateOpportunity | null): PositionDraft[] {
  if (opportunity !== undefined && opportunity !== null) {
    return [
      {
        key: 'pos-1',
        pos_nr: '1',
        short_text:
          opportunity.title ??
          (opportunity.matched_keywords.length > 0
            ? opportunity.matched_keywords.join(', ')
            : `Supply inquiry – ${opportunity.company_name}`),
        long_text: opportunity.description ?? '',
        quantity: '100',
        unit: 'KARTON',
      },
    ]
  }
  return [
    {
      key: 'pos-1',
      pos_nr: '1',
      short_text: '',
      long_text: '',
      quantity: '100',
      unit: 'KARTON',
    },
  ]
}

export function CreateManualTenderDialog({
  open,
  onOpenChange,
  initialOpportunity,
  onCreated,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  initialOpportunity?: PrivateOpportunity | null
  onCreated?: (result: {
    tenderId: string
    tender: Tender
    opportunity?: PrivateOpportunity
  }) => void
}) {
  const queryClient = useQueryClient()
  const { user, hasRole } = useAuth()
  const isAdmin = hasRole('admin')
  const isConversion = initialOpportunity !== undefined && initialOpportunity !== null

  const titleRef = React.useRef<HTMLInputElement>(null)
  const buyerRef = React.useRef<HTMLInputElement>(null)

  const [title, setTitle] = React.useState(() =>
    initialOpportunity !== undefined && initialOpportunity !== null
      ? (initialOpportunity.title ?? `${initialOpportunity.company_name} – Private RFQ`)
      : '',
  )
  const [buyerName, setBuyerName] = React.useState(() =>
    initialOpportunity !== undefined && initialOpportunity !== null
      ? initialOpportunity.company_name
      : '',
  )
  const [buyerEmail, setBuyerEmail] = React.useState(() =>
    initialOpportunity !== undefined && initialOpportunity !== null
      ? (initialOpportunity.contact_email ?? '')
      : '',
  )
  const [sourcePortal, setSourcePortal] = React.useState<'MANUAL' | 'PRIVATE_SECTOR'>(() =>
    isConversion ? 'PRIVATE_SECTOR' : 'MANUAL',
  )
  const [tenderNumber, setTenderNumber] = React.useState('')
  const [vatRate, setVatRate] = React.useState('0.19')
  const [currency, setCurrency] = React.useState<Currency>('EUR')
  const [deadlineDate, setDeadlineDate] = React.useState(() =>
    initialOpportunity?.deadline_date ?? defaultDeadlineDate(14),
  )
  const [bundesland, setBundesland] = React.useState(() => initialOpportunity?.bundesland ?? '')
  const [cpvInput, setCpvInput] = React.useState(() =>
    initialOpportunity !== undefined && initialOpportunity !== null
      ? initialOpportunity.cpv_codes.join(', ')
      : '',
  )
  const [description, setDescription] = React.useState(() => initialOpportunity?.description ?? '')
  const [ownerSelection, setOwnerSelection] = React.useState<string | null>(null)
  const [positions, setPositions] = React.useState<PositionDraft[]>(() =>
    initialPositions(initialOpportunity),
  )
  const [attempted, setAttempted] = React.useState(false)
  const [formError, setFormError] = React.useState<string | null>(null)

  const users = useQuery({
    queryKey: ['auth', 'users'],
    queryFn: fetchUsers,
    enabled: open && isAdmin,
  })
  const activeUsers = React.useMemo(
    () => (users.data?.users ?? []).filter((account) => account.is_active),
    [users.data],
  )
  const defaultOwnerId = React.useMemo(() => {
    if (!isAdmin) {
      return ''
    }
    const subject = user?.subject
    if (subject && activeUsers.some((account) => account.username === subject)) {
      return subject
    }
    // The env bootstrap admin is not a database user; fall back to a real
    // active account instead of preselecting a non-existent username.
    return activeUsers[0]?.username ?? ''
  }, [activeUsers, isAdmin, user?.subject])
  const ownerId = ownerSelection ?? defaultOwnerId

  const submit = useMutation({
    mutationFn: async (parsedPositions: ManualTenderPositionInput[]) => {
      const cpvCodes = cpvInput
        .split(/[\s,;]+/)
        .map((code) => code.trim())
        .filter((code) => code.length > 0)
      const deadline = deadlineIso(deadlineDate)
      if (isConversion && initialOpportunity) {
        const result = await convertPrivateToTender(initialOpportunity.id, {
          title: title.trim(),
          buyer_name: buyerName.trim(),
          buyer_email: buyerEmail.trim() || null,
          description: description.trim() || null,
          deadline_at: deadline,
          cpv_codes: cpvCodes,
          bundesland: bundesland || null,
          owner_id: isAdmin && ownerId.trim() ? ownerId.trim() : null,
          positions: parsedPositions,
        })
        return {
          tenderId: result.tender_id,
          tender: result.tender,
          opportunity: result.opportunity,
        }
      }
      const result = await createManualTender({
        title: title.trim(),
        buyer_name: buyerName.trim(),
        buyer_email: buyerEmail.trim() || null,
        tender_number: tenderNumber.trim() || null,
        source_portal: sourcePortal,
        description: description.trim() || null,
        deadline_at: deadline,
        cpv_codes: cpvCodes,
        bundesland: bundesland || null,
        owner_id: isAdmin && ownerId.trim() ? ownerId.trim() : null,
        vat_rate: vatRate,
        currency,
        positions: parsedPositions,
      })
      return {
        tenderId: result.tender_id,
        tender: result.tender,
      }
    },
    onSuccess: async (result) => {
      toast.success(
        isConversion ? 'Private lead converted to tender' : 'Manual tender created',
        {
          description: `${result.tender.tender_number} · ${result.tender.items.length} position(s) ready for matching, RFQ and pricing.`,
        },
      )
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['tenders'] }),
        queryClient.invalidateQueries({ queryKey: ['ops', 'summary'] }),
        ...(isConversion ? [queryClient.invalidateQueries({ queryKey: ['private-purchases'] })] : []),
      ])
      onOpenChange(false)
      onCreated?.(result)
    },
    onError: (error) => {
      setFormError(apiErrorMessage(error))
    },
  })

  const titleInvalid = attempted && title.trim().length === 0
  const buyerInvalid = attempted && buyerName.trim().length === 0

  const addPosition = (): void => {
    setPositions((current) => [
      ...current,
      {
        key: `pos-${Date.now()}-${current.length + 1}`,
        pos_nr: String(current.length + 1),
        short_text: '',
        long_text: '',
        quantity: '100',
        unit: 'KARTON',
      },
    ])
  }

  const updatePosition = (key: string, patch: Partial<PositionDraft>): void => {
    setPositions((current) =>
      current.map((item) => (item.key === key ? { ...item, ...patch } : item)),
    )
  }

  const removePosition = (key: string): void => {
    setPositions((current) => (current.length > 1 ? current.filter((item) => item.key !== key) : current))
  }

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    setAttempted(true)
    setFormError(null)
    if (title.trim().length === 0) {
      titleRef.current?.focus()
      return
    }
    if (buyerName.trim().length === 0) {
      buyerRef.current?.focus()
      return
    }
    const parsedPositions: ManualTenderPositionInput[] = []
    const seenPos = new Set<string>()
    for (let index = 0; index < positions.length; index += 1) {
      const row = positions[index]
      if (row === undefined) {
        continue
      }
      const posNr = row.pos_nr.trim() || String(index + 1)
      if (seenPos.has(posNr)) {
        setFormError(`Duplicate position number "${posNr}". Each position must be unique.`)
        return
      }
      seenPos.add(posNr)
      if (row.short_text.trim().length === 0) {
        setFormError(`Position ${posNr} requires a short description.`)
        return
      }
      const quantityNum = Number(row.quantity.replace(',', '.'))
      if (!Number.isFinite(quantityNum) || quantityNum <= 0) {
        setFormError(`Position ${posNr} requires a quantity greater than 0.`)
        return
      }
      parsedPositions.push({
        pos_nr: posNr,
        short_text: row.short_text.trim(),
        long_text: row.long_text.trim() || null,
        quantity: row.quantity.replace(',', '.').trim(),
        unit: row.unit,
      })
    }
    if (parsedPositions.length === 0) {
      setFormError('Add at least one position.')
      return
    }
    submit.mutate(parsedPositions)
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>
            {isConversion ? 'Convert Private Lead to Tender / RFQ' : 'New Manual Tender / Inquiry'}
          </DialogTitle>
          <DialogDescription>
            {isConversion
              ? 'Create a formal tender from this private-sector opportunity so you can run catalogue matching, dispatch supplier RFQs, compare quotes, and price an offer.'
              : 'Capture an email RFQ, phone inquiry, or private bid request directly into the tender pipeline without uploading a GAEB or PDF file.'}
          </DialogDescription>
        </DialogHeader>

        <form className="space-y-4" onSubmit={handleSubmit} noValidate>
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5 sm:col-span-2">
              <Label htmlFor="manual-tender-title">Title *</Label>
              <Input
                ref={titleRef}
                id="manual-tender-title"
                required
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                placeholder="e.g. Q1 Hygiene & Waste Bags Framework Inquiry"
                aria-invalid={titleInvalid}
                aria-describedby={titleInvalid ? 'manual-tender-title-error' : undefined}
              />
              {titleInvalid ? (
                <p id="manual-tender-title-error" className="text-xs text-destructive">
                  Enter a title for this tender or inquiry.
                </p>
              ) : null}
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="manual-tender-buyer">Buyer / Customer *</Label>
              <Input
                ref={buyerRef}
                id="manual-tender-buyer"
                required
                value={buyerName}
                onChange={(event) => setBuyerName(event.target.value)}
                placeholder="e.g. Hotel Muster GmbH"
                aria-invalid={buyerInvalid}
                aria-describedby={buyerInvalid ? 'manual-tender-buyer-error' : undefined}
              />
              {buyerInvalid ? (
                <p id="manual-tender-buyer-error" className="text-xs text-destructive">
                  Enter the buyer or customer name.
                </p>
              ) : null}
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="manual-tender-email">Buyer email (optional)</Label>
              <Input
                id="manual-tender-email"
                type="email"
                value={buyerEmail}
                onChange={(event) => setBuyerEmail(event.target.value)}
                placeholder="einkauf@kunde.de"
              />
            </div>

            {!isConversion ? (
              <>
                <div className="space-y-1.5">
                  <Label htmlFor="manual-tender-number">Tender number (optional)</Label>
                  <Input
                    id="manual-tender-number"
                    value={tenderNumber}
                    maxLength={64}
                    placeholder="Generated automatically when empty"
                    onChange={(event) => setTenderNumber(event.target.value)}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="manual-tender-vat-rate">VAT rate</Label>
                  <Select value={vatRate} onValueChange={setVatRate}>
                    <SelectTrigger id="manual-tender-vat-rate">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="0.19">19 %</SelectItem>
                      <SelectItem value="0.07">7 %</SelectItem>
                      <SelectItem value="0.00">0 %</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="manual-tender-currency">Currency</Label>
                  <Select
                    value={currency}
                    onValueChange={(value) => setCurrency(value as Currency)}
                  >
                    <SelectTrigger id="manual-tender-currency">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="EUR">EUR</SelectItem>
                      <SelectItem value="USD">USD</SelectItem>
                      <SelectItem value="CHF">CHF</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </>
            ) : null}

            <div className="space-y-1.5">
              <Label htmlFor="manual-tender-deadline">Submission deadline</Label>
              <Input
                id="manual-tender-deadline"
                type="date"
                value={deadlineDate}
                onChange={(event) => setDeadlineDate(event.target.value)}
              />
            </div>

            {!isConversion ? (
              <div className="space-y-1.5">
                <Label htmlFor="manual-tender-source">Source channel</Label>
                <Select
                  value={sourcePortal}
                  onValueChange={(value) =>
                    setSourcePortal(value === 'PRIVATE_SECTOR' ? 'PRIVATE_SECTOR' : 'MANUAL')
                  }
                >
                  <SelectTrigger id="manual-tender-source">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="MANUAL">Manual inquiry</SelectItem>
                    <SelectItem value="PRIVATE_SECTOR">Private sector RFQ</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            ) : null}

            <div className="space-y-1.5">
              <Label htmlFor="manual-tender-bundesland">Bundesland (optional)</Label>
              <Select
                value={bundesland || '__none__'}
                onValueChange={(value) => setBundesland(value === '__none__' ? '' : value)}
              >
                <SelectTrigger id="manual-tender-bundesland">
                  <SelectValue placeholder="Select state" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="__none__">Not specified</SelectItem>
                  {BUNDESLAENDER.map((state) => (
                    <SelectItem key={state} value={state}>
                      {state}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="manual-tender-cpv">CPV codes (optional)</Label>
              <Input
                id="manual-tender-cpv"
                value={cpvInput}
                onChange={(event) => setCpvInput(event.target.value)}
                placeholder="19640000-4, 33760000-5"
              />
            </div>

            {isAdmin ? (
              <div className="space-y-1.5">
                <Label htmlFor="manual-tender-owner">Owner</Label>
                <Select
                  value={ownerId || '__unassigned__'}
                  onValueChange={(value) => {
                    setOwnerSelection(value === '__unassigned__' ? '' : value)
                  }}
                >
                  <SelectTrigger id="manual-tender-owner">
                    <SelectValue placeholder="Unassigned" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__unassigned__">Unassigned</SelectItem>
                    {activeUsers.map((account) => (
                      <SelectItem key={account.username} value={account.username}>
                        {account.username} ({account.roles.join(', ')})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            ) : null}

            <div className="space-y-1.5 sm:col-span-2">
              <Label htmlFor="manual-tender-description">Description / notes (optional)</Label>
              <Textarea
                id="manual-tender-description"
                rows={2}
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                placeholder="Delivery cadence, quality requirements, or customer notes"
              />
            </div>
          </div>

          <div className="space-y-3 rounded-md border border-border p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-sm font-semibold">Positions ({positions.length})</h3>
                <p className="text-xs text-muted-foreground">
                  Add the line items to quote. They feed catalogue matching, RFQs, and pricing.
                </p>
              </div>
              <Button type="button" variant="outline" size="sm" onClick={addPosition}>
                <Plus aria-hidden="true" />
                Add position
              </Button>
            </div>

            <div className="space-y-3">
              {positions.map((pos, index) => (
                <div
                  key={pos.key}
                  className="grid gap-2 rounded-md border border-border/80 bg-muted/20 p-3 sm:grid-cols-12"
                >
                  <div className="space-y-1 sm:col-span-2">
                    <Label htmlFor={`pos-nr-${pos.key}`} className="text-xs">
                      Pos.
                    </Label>
                    <Input
                      id={`pos-nr-${pos.key}`}
                      value={pos.pos_nr}
                      onChange={(event) => updatePosition(pos.key, { pos_nr: event.target.value })}
                      placeholder={String(index + 1)}
                    />
                  </div>
                  <div className="space-y-1 sm:col-span-5">
                    <Label htmlFor={`pos-short-${pos.key}`} className="text-xs">
                      Description *
                    </Label>
                    <Input
                      id={`pos-short-${pos.key}`}
                      value={pos.short_text}
                      onChange={(event) =>
                        updatePosition(pos.key, { short_text: event.target.value })
                      }
                      placeholder="e.g. Müllsäcke 120L LDPE blau"
                    />
                  </div>
                  <div className="space-y-1 sm:col-span-2">
                    <Label htmlFor={`pos-qty-${pos.key}`} className="text-xs">
                      Qty *
                    </Label>
                    <Input
                      id={`pos-qty-${pos.key}`}
                      type="number"
                      min="0.0001"
                      step="any"
                      value={pos.quantity}
                      onChange={(event) =>
                        updatePosition(pos.key, { quantity: event.target.value })
                      }
                    />
                  </div>
                  <div className="space-y-1 sm:col-span-2">
                    <Label htmlFor={`pos-unit-${pos.key}`} className="text-xs">
                      Unit
                    </Label>
                    <Select
                      value={pos.unit}
                      onValueChange={(value) =>
                        updatePosition(pos.key, { unit: value as UnitOfMeasure })
                      }
                    >
                      <SelectTrigger id={`pos-unit-${pos.key}`}>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {UNIT_OPTIONS.map((opt) => (
                          <SelectItem key={opt.value} value={opt.value}>
                            {opt.label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="flex items-end justify-end sm:col-span-1">
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      disabled={positions.length <= 1}
                      aria-label={`Remove position ${pos.pos_nr || index + 1}`}
                      onClick={() => removePosition(pos.key)}
                    >
                      <Trash2 className="h-4 w-4" aria-hidden="true" />
                    </Button>
                  </div>
                  <div className="space-y-1 sm:col-span-12">
                    <Label htmlFor={`pos-long-${pos.key}`} className="text-xs">
                      Long text for position {pos.pos_nr || index + 1} (optional)
                    </Label>
                    <Textarea
                      id={`pos-long-${pos.key}`}
                      rows={2}
                      value={pos.long_text}
                      onChange={(event) =>
                        updatePosition(pos.key, { long_text: event.target.value })
                      }
                      placeholder="Detailed specification, packaging or quality requirements"
                    />
                  </div>
                </div>
              ))}
            </div>
          </div>

          {formError !== null ? (
            <p
              role="alert"
              className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-xs text-destructive"
            >
              {formError}
            </p>
          ) : null}

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={submit.isPending}
              onClick={() => onOpenChange(false)}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={submit.isPending}>
              {submit.isPending ? <Loader2 className="animate-spin" aria-hidden="true" /> : null}
              {isConversion ? 'Convert to Tender' : 'Create Tender'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
