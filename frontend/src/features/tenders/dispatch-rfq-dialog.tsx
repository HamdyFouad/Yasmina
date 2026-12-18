import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, Loader2, Plus, RadioTower, Trash2 } from 'lucide-react'
import { Link } from 'react-router-dom'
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
import { apiErrorMessage, isApiError } from '@/lib/api-error'
import { fetchSupplierFacets, fetchSuppliers } from '@/lib/master-data-api'
import { categoryLabel } from '@/lib/supplier-categories'
import { dispatchRfq } from '@/lib/sourcing-api'
import type {
  RfqDispatchRequest,
  RfqDispatchResponse,
  RfqSupplier,
  RfqTransport,
  Tender,
} from '@/types/domain'
import type { PrivateOpportunity } from '@/types/private-purchases'

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

const TRANSPORT_OPTIONS: { value: RfqTransport; label: string }[] = [
  { value: 'auto', label: 'Automatic (server setting)' },
  { value: 'n8n', label: 'n8n signed webhook' },
  { value: 'smtp', label: 'SMTP e-mail' },
  { value: 'zoho_oauth', label: 'Zoho Mail OAuth' },
]

interface SupplierDraft extends RfqSupplier {
  key: string
  savedSupplierId: string
}

function randomId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `rfq-${Date.now()}-${Math.random().toString(16).slice(2)}`
}

function stableHash(value: string): string {
  let hash = 0x811c9dc5
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index)
    hash = Math.imul(hash, 0x01000193)
  }
  return (hash >>> 0).toString(16).padStart(8, '0')
}

function newSupplier(): SupplierDraft {
  return {
    key: randomId(),
    savedSupplierId: '',
    supplier_id: null,
    name: '',
    email: '',
    contact_name: '',
  }
}

interface DispatchFailure {
  title: string
  detail: string
  action?: 'email-accounts'
  partial?: boolean
  succeeded?: string[]
  failed?: string[]
}

function stringList(value: unknown): string[] {
  if (!Array.isArray(value)) {
    return []
  }
  return value.filter(
    (item): item is string => typeof item === 'string' && item.trim().length > 0,
  )
}

function partialFailureDetails(error: unknown): {
  partial: boolean
  succeeded: string[]
  failed: string[]
} | null {
  if (!isApiError(error) || typeof error.detailData !== 'object' || error.detailData === null) {
    return null
  }
  const record = error.detailData as Record<string, unknown>
  let succeeded = stringList(record['succeeded'])
  let failed = stringList(record['failed'])
  if (succeeded.length === 0 && failed.length === 0 && Array.isArray(record['deliveries'])) {
    for (const delivery of record['deliveries']) {
      if (typeof delivery !== 'object' || delivery === null) {
        continue
      }
      const entry = delivery as Record<string, unknown>
      const email = typeof entry['email'] === 'string' ? entry['email'] : null
      if (email === null) {
        continue
      }
      if (entry['status'] === 'sent') {
        succeeded.push(email)
      } else if (entry['status'] === 'failed') {
        failed.push(email)
      }
    }
  }
  const partial = record['partial'] === true || succeeded.length > 0
  if (!partial || (succeeded.length === 0 && failed.length === 0)) {
    return null
  }
  succeeded = [...new Set(succeeded)]
  failed = [...new Set(failed)]
  return { partial, succeeded, failed }
}

function errorCopy(error: unknown): DispatchFailure {
  if (isApiError(error)) {
    if (error.status === 409) {
      return {
        title: 'An identical RFQ is already pending',
        detail:
          'The reservation is still inside the dispatch TTL. Retry after it expires, or wait for the current dispatch to finish.',
      }
    }
    if (error.status === 503) {
      const detail = error.detail
      if (/no active default zoho|mailbox.*connect|connect.*mailbox/i.test(detail)) {
        return {
          title: 'Connect Zoho Mail first',
          detail: `${detail.replace(/[.!?]$/, '')}. Connect the mailbox under Email Accounts, then retry this RFQ.`,
          action: 'email-accounts',
        }
      }
      if (/zoho oauth is not configured/i.test(detail)) {
        return {
          title: 'Zoho Mail OAuth is not configured',
          detail: `${detail} An administrator must add the Zoho OAuth client settings before RFQs can be sent.`,
        }
      }
      return {
        title: 'RFQ dispatch is not configured',
        detail,
      }
    }
    if (error.status === 502) {
      const detail = error.detail
      const partial = partialFailureDetails(error)
      return {
        title: partial?.partial
          ? 'RFQ partially delivered'
          : /smtp/i.test(detail)
            ? 'SMTP RFQ delivery failed'
            : /zoho/i.test(detail)
              ? 'Zoho Mail rejected the RFQ'
              : /n8n/i.test(detail)
                ? 'n8n rejected the RFQ'
                : 'RFQ dispatch failed',
        detail,
        ...(partial ?? {}),
      }
    }
  }
  return { title: 'RFQ dispatch failed', detail: apiErrorMessage(error) }
}

function DispatchResult({ result }: { result: RfqDispatchResponse }) {
  const email = result.transport === 'smtp' || result.transport === 'zoho_oauth'
  const zoho = result.transport === 'zoho_oauth'
  return (
    <div
      role="status"
      className="space-y-2 rounded-md border border-success/30 bg-success/5 p-3 text-sm"
    >
      <p className="font-medium">
        {result.replayed
          ? 'Existing RFQ dispatch replayed'
          : zoho
            ? 'RFQ e-mails sent via Zoho Mail'
            : email
              ? 'RFQ e-mails sent'
              : 'RFQ dispatched'}
      </p>
      <dl className="grid gap-1 text-xs text-muted-foreground sm:grid-cols-2">
        <div>
          <dt className="inline font-medium">Event: </dt>
          <dd className="inline break-all font-mono">{result.event_id}</dd>
        </div>
        {email ? (
          <div>
            <dt className="inline font-medium">Recipients: </dt>
            <dd className="inline">{result.recipient_count ?? 0}</dd>
          </div>
        ) : (
          <div>
            <dt className="inline font-medium">Webhook status: </dt>
            <dd className="inline">{result.webhook_status ?? '—'}</dd>
          </div>
        )}
        <div className="sm:col-span-2">
          <dt className="inline font-medium">Dispatch key: </dt>
          <dd className="inline break-all font-mono">{result.idempotency_key}</dd>
        </div>
      </dl>
      <p className="text-xs text-muted-foreground">
        {zoho
          ? 'Supplier replies sync into the connected Zoho mailbox and appear on this tender’s e-mail thread.'
          : email
            ? 'Supplier replies arrive at the configured company mailbox. Add their quote through the manual supplier quote entry when it arrives.'
            : 'Incoming supplier quote references will appear in the Supplier quotes panel after the n8n callback.'}
      </p>
    </div>
  )
}

export function DispatchRfqDialog({
  tender,
  privateOpportunity,
  onClose,
}: {
  tender?: Tender
  privateOpportunity?: PrivateOpportunity
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const { hasRole } = useAuth()
  const canManageMailbox = hasRole('admin')
  const isPrivate = tender === undefined && privateOpportunity !== undefined
  const targetId = tender?.id ?? privateOpportunity?.id ?? ''
  const targetLabel = tender?.tender_number ?? privateOpportunity?.company_name ?? 'RFQ'
  const [suppliers, setSuppliers] = React.useState<SupplierDraft[]>(() => [newSupplier()])
  const [filterCountry, setFilterCountry] = React.useState('')
  const [filterCategory, setFilterCategory] = React.useState('')
  const [supplierSearch, setSupplierSearch] = React.useState('')
  const facets = useQuery({
    queryKey: ['master-data', 'supplier-facets'],
    queryFn: fetchSupplierFacets,
    staleTime: 60_000,
  })
  const savedSuppliers = useQuery({
    queryKey: [
      'master-data',
      'suppliers',
      { active: true, filterCountry, filterCategory, supplierSearch, limit: 200 },
    ],
    queryFn: () =>
      fetchSuppliers({
        active: true,
        ...(supplierSearch.trim() ? { search: supplierSearch.trim() } : {}),
        ...(filterCountry ? { countryCode: filterCountry } : {}),
        ...(filterCategory ? { categories: [filterCategory] } : {}),
        limit: 200,
      }),
    staleTime: 60_000,
  })
  const [responseDeadline, setResponseDeadline] = React.useState('')
  const [notes, setNotes] = React.useState('')
  const [transport, setTransport] = React.useState<RfqTransport>('auto')
  const [attempted, setAttempted] = React.useState(false)
  const [result, setResult] = React.useState<RfqDispatchResponse | null>(null)
  const firstSupplierRef = React.useRef<HTMLInputElement>(null)

  // Reopening the dialog with the same supplier/deadline/notes content must
  // reuse the idempotency key so a pending dispatch can be retried after TTL.
  const idempotencyKey = React.useMemo(() => {
    const canonical = JSON.stringify({
      tender_id: tender?.id ?? null,
      private_purchase_id: privateOpportunity?.id ?? null,
      suppliers: suppliers.map((supplier) => ({
        supplier_id: supplier.supplier_id ?? (supplier.savedSupplierId || null),
        name: supplier.name.trim(),
        email: supplier.email.trim(),
        contact_name: (supplier.contact_name ?? '').trim(),
      })),
      response_deadline: responseDeadline,
      notes: notes.trim(),
      transport,
    })
    return `rfq-${targetId.slice(0, 8)}-${stableHash(canonical)}`
  }, [tender?.id, privateOpportunity?.id, targetId, suppliers, responseDeadline, notes, transport])

  const dispatch = useMutation({
    mutationFn: (payload: RfqDispatchRequest) => dispatchRfq(payload, idempotencyKey),
    onSuccess: async (data) => {
      setResult(data)
      toast.success(
        data.replayed
          ? 'Existing RFQ dispatch replayed'
          : data.transport === 'zoho_oauth'
            ? 'RFQ e-mails sent via Zoho Mail'
            : data.transport === 'smtp'
              ? 'RFQ e-mails sent'
              : 'RFQ dispatched',
      )
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['email-messages'] }),
        ...(tender !== undefined
          ? [queryClient.invalidateQueries({ queryKey: ['supplier-quotes', tender.id] })]
          : []),
        ...(privateOpportunity !== undefined
          ? [queryClient.invalidateQueries({ queryKey: ['private-purchases'] })]
          : []),
      ])
    },
  })

  const supplierErrors = suppliers.map((supplier) => ({
    name: supplier.name.trim().length === 0 ? 'Enter the supplier name.' : undefined,
    email: EMAIL_RE.test(supplier.email.trim())
      ? undefined
      : 'Enter a valid supplier e-mail address.',
  }))
  const deadlineError =
    responseDeadline.length > 0 &&
    Number.isNaN(Date.parse(`${responseDeadline}T00:00:00Z`))
      ? 'Choose a valid response deadline.'
      : undefined
  const hasErrors =
    supplierErrors.some((error) => error.name !== undefined || error.email !== undefined) ||
    deadlineError !== undefined

  const updateSupplier = (key: string, patch: Partial<RfqSupplier>): void => {
    setSuppliers((current) =>
      current.map((supplier) => (supplier.key === key ? { ...supplier, ...patch } : supplier)),
    )
  }

  const applySavedSupplier = (key: string, supplierId: string): void => {
    const saved = savedSuppliers.data?.suppliers.find((supplier) => supplier.id === supplierId)
    if (saved === undefined) return
    updateSupplier(key, {
      supplier_id: supplierId,
      name: saved.name,
      email: saved.primary_contact_email ?? saved.email ?? '',
      contact_name: saved.primary_contact_name ?? '',
    })
    setSuppliers((current) =>
      current.map((supplier) =>
        supplier.key === key ? { ...supplier, savedSupplierId: supplierId } : supplier,
      ),
    )
  }

  const removeSupplier = (key: string): void => {
    setSuppliers((current) => (current.length > 1 ? current.filter((item) => item.key !== key) : current))
  }

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    setAttempted(true)
    if (dispatch.isPending) {
      return
    }
    if (hasErrors) {
      firstSupplierRef.current?.focus()
      return
    }
    dispatch.mutate({
      ...(isPrivate
        ? { private_purchase_id: targetId }
        : { tender_id: targetId }),
      suppliers: suppliers.map(({ key: _key, savedSupplierId: _savedSupplierId, ...supplier }) => {
        const supplierId = supplier.supplier_id ?? (_savedSupplierId || null)
        return {
          ...(supplierId !== null ? { supplier_id: supplierId } : {}),
          name: supplier.name.trim(),
          email: supplier.email.trim(),
          ...((supplier.contact_name ?? '').trim().length > 0
            ? { contact_name: (supplier.contact_name ?? '').trim() }
            : {}),
        }
      }),
      ...(responseDeadline.length > 0
        ? { response_deadline: `${responseDeadline}T00:00:00Z` }
        : {}),
      ...(notes.trim().length > 0 ? { notes: notes.trim() } : {}),
      transport,
    })
  }

  const failure = dispatch.error !== null ? errorCopy(dispatch.error) : null

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Dispatch RFQ for {targetLabel}</DialogTitle>
          <DialogDescription>
            {isPrivate
              ? 'Send a supplier RFQ directly from this private-sector lead without converting it to a tender first. '
              : ''}
            Send the RFQ through the server&apos;s default channel or choose SMTP e-mail, the
            connected Zoho mailbox, or the signed n8n envelope for this dispatch. The same dispatch
            key is reused if you retry after a failure; pending reservations expire after the
            configured TTL.
          </DialogDescription>
        </DialogHeader>

        {result !== null ? (
          <div className="space-y-4">
            <DispatchResult result={result} />
            <DialogFooter>
              <Button type="button" onClick={onClose}>
                Close
              </Button>
            </DialogFooter>
          </div>
        ) : (
          <form className="space-y-4" noValidate onSubmit={handleSubmit}>
            {attempted && hasErrors ? (
              <p
                role="alert"
                className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive"
              >
                Fix the supplier details before dispatching the RFQ.
              </p>
            ) : null}

            <fieldset className="space-y-3">
              <legend className="text-sm font-semibold">Suppliers</legend>
              <p className="text-xs text-muted-foreground">
                Each recipient receives the tender positions, quantities and reply instructions.
              </p>
              <div className="grid gap-3 rounded-md border border-border bg-muted/30 p-3 sm:grid-cols-2">
                <div className="space-y-1">
                  <Label htmlFor="rfq-filter-country">Country</Label>
                  <Select
                    value={filterCountry || 'all'}
                    onValueChange={(value) =>
                      setFilterCountry(value === 'all' ? '' : value)
                    }
                  >
                    <SelectTrigger id="rfq-filter-country">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">All countries</SelectItem>
                      {(facets.data?.countries ?? []).map((country) => (
                        <SelectItem key={country.country_code} value={country.country_code}>
                          {country.country_code} ({country.count.toLocaleString('de-DE')})
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-1">
                  <Label htmlFor="rfq-filter-category">Product category</Label>
                  <Select
                    value={filterCategory || 'all'}
                    onValueChange={(value) =>
                      setFilterCategory(value === 'all' ? '' : value)
                    }
                  >
                    <SelectTrigger id="rfq-filter-category">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">All categories</SelectItem>
                      {(facets.data?.categories ?? []).map((item) => (
                        <SelectItem key={item.category} value={item.category}>
                          {categoryLabel(item.category)} ({item.count.toLocaleString('de-DE')})
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-1 sm:col-span-2">
                  <Label htmlFor="rfq-supplier-search">Search saved suppliers</Label>
                  <Input
                    id="rfq-supplier-search"
                    type="search"
                    value={supplierSearch}
                    onChange={(event) => setSupplierSearch(event.target.value)}
                    placeholder="Search by supplier name, legal name, or e-mail"
                    disabled={dispatch.isPending}
                  />
                </div>
                <div className="flex items-center justify-between gap-2 sm:col-span-2">
                  <p className="text-xs text-muted-foreground" aria-live="polite">
                    {(savedSuppliers.data?.count ?? 0).toLocaleString('de-DE')} matching saved
                    supplier(s)
                    {(savedSuppliers.data?.count ?? 0) >
                    (savedSuppliers.data?.suppliers.length ?? 0)
                      ? ` · showing the first ${(
                          savedSuppliers.data?.suppliers.length ?? 0
                        ).toLocaleString('de-DE')}; refine your search to see more`
                      : ''}
                  </p>
                  {filterCountry || filterCategory || supplierSearch ? (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        setFilterCountry('')
                        setFilterCategory('')
                        setSupplierSearch('')
                      }}
                    >
                      Clear supplier filters
                    </Button>
                  ) : null}
                </div>
              </div>
              <div className="space-y-3">
                {suppliers.map((supplier, index) => {
                  const errors = supplierErrors[index] ?? { name: undefined, email: undefined }
                  const nameVisible = attempted && errors.name !== undefined
                  const emailVisible = attempted && errors.email !== undefined
                  return (
                    <div key={supplier.key} className="rounded-md border border-border p-3">
                      <div className="mb-2 flex items-center justify-between gap-2">
                        <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                          Supplier {index + 1}
                        </p>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          aria-label={`Remove supplier ${index + 1}`}
                          disabled={suppliers.length === 1 || dispatch.isPending}
                          onClick={() => removeSupplier(supplier.key)}
                        >
                          <Trash2 />
                          Remove
                        </Button>
                      </div>
                      <div className="mb-3 space-y-1">
                        <Label htmlFor={`rfq-saved-supplier-${supplier.key}`}>
                          Saved supplier
                        </Label>
                        <p
                          id={`rfq-saved-supplier-${supplier.key}-hint`}
                          className="text-xs text-muted-foreground"
                        >
                          Choose a master-data supplier to prefill name, e-mail and primary contact.
                        </p>
                        <Select
                          value={supplier.savedSupplierId || 'none'}
                          onValueChange={(value) => {
                            if (value === 'none') {
                              updateSupplier(supplier.key, { supplier_id: null })
                              setSuppliers((current) =>
                                current.map((item) =>
                                  item.key === supplier.key
                                    ? { ...item, savedSupplierId: '', supplier_id: null }
                                    : item,
                                ),
                              )
                            } else {
                              applySavedSupplier(supplier.key, value)
                            }
                          }}
                          disabled={dispatch.isPending || savedSuppliers.isLoading}
                        >
                          <SelectTrigger
                            id={`rfq-saved-supplier-${supplier.key}`}
                            aria-describedby={`rfq-saved-supplier-${supplier.key}-hint`}
                          >
                            <SelectValue placeholder="Select a saved supplier" />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value="none">Manual entry</SelectItem>
                            {(savedSuppliers.data?.suppliers ?? []).map((saved) => (
                              <SelectItem key={saved.id} value={saved.id}>
                                {saved.name}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </div>
                      <div className="grid gap-3 sm:grid-cols-3">
                        <div className="space-y-1">
                          <Label htmlFor={`rfq-name-${supplier.key}`}>
                            Name <span aria-hidden="true">*</span>
                          </Label>
                          <Input
                            id={`rfq-name-${supplier.key}`}
                            ref={index === 0 ? firstSupplierRef : undefined}
                            name={`supplier-name-${index}`}
                            value={supplier.name}
                            onChange={(event) =>
                              updateSupplier(supplier.key, { name: event.target.value })
                            }
                            aria-invalid={nameVisible ? true : undefined}
                            aria-describedby={
                              nameVisible ? `rfq-name-${supplier.key}-error` : undefined
                            }
                            autoComplete="organization"
                            disabled={dispatch.isPending}
                          />
                          {nameVisible ? (
                            <p
                              id={`rfq-name-${supplier.key}-error`}
                              role="alert"
                              className="text-xs text-destructive"
                            >
                              {errors.name}
                            </p>
                          ) : null}
                        </div>
                        <div className="space-y-1">
                          <Label htmlFor={`rfq-email-${supplier.key}`}>
                            E-mail <span aria-hidden="true">*</span>
                          </Label>
                          <Input
                            id={`rfq-email-${supplier.key}`}
                            name={`supplier-email-${index}`}
                            type="email"
                            value={supplier.email}
                            onChange={(event) =>
                              updateSupplier(supplier.key, { email: event.target.value })
                            }
                            aria-invalid={emailVisible ? true : undefined}
                            aria-describedby={
                              emailVisible ? `rfq-email-${supplier.key}-error` : undefined
                            }
                            autoComplete="email"
                            disabled={dispatch.isPending}
                          />
                          {emailVisible ? (
                            <p
                              id={`rfq-email-${supplier.key}-error`}
                              role="alert"
                              className="text-xs text-destructive"
                            >
                              {errors.email}
                            </p>
                          ) : null}
                        </div>
                        <div className="space-y-1">
                          <Label htmlFor={`rfq-contact-${supplier.key}`}>Contact</Label>
                          <Input
                            id={`rfq-contact-${supplier.key}`}
                            name={`supplier-contact-${index}`}
                            value={supplier.contact_name ?? ''}
                            onChange={(event) =>
                              updateSupplier(supplier.key, { contact_name: event.target.value })
                            }
                            autoComplete="name"
                            disabled={dispatch.isPending}
                          />
                        </div>
                      </div>
                    </div>
                  )
                })}
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={dispatch.isPending}
                onClick={() => setSuppliers((current) => [...current, newSupplier()])}
              >
                <Plus />
                Add supplier
              </Button>
            </fieldset>

            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1">
                <Label htmlFor="rfq-transport">Delivery channel</Label>
                <p id="rfq-transport-hint" className="text-xs text-muted-foreground">
                  Override the server default transport for this RFQ dispatch.
                </p>
                <Select
                  value={transport}
                  onValueChange={(value) => setTransport(value as RfqTransport)}
                >
                  <SelectTrigger id="rfq-transport" aria-describedby="rfq-transport-hint">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {TRANSPORT_OPTIONS.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1">
                <Label htmlFor="rfq-deadline">Response deadline</Label>
                <p id="rfq-deadline-hint" className="text-xs text-muted-foreground">
                  Optional last day for supplier responses.
                </p>
                <Input
                  id="rfq-deadline"
                  name="responseDeadline"
                  type="date"
                  value={responseDeadline}
                  onChange={(event) => setResponseDeadline(event.target.value)}
                  aria-invalid={attempted && deadlineError !== undefined ? true : undefined}
                  aria-describedby={
                    attempted && deadlineError !== undefined
                      ? 'rfq-deadline-hint rfq-deadline-error'
                      : 'rfq-deadline-hint'
                  }
                  disabled={dispatch.isPending}
                />
                {attempted && deadlineError !== undefined ? (
                  <p id="rfq-deadline-error" role="alert" className="text-xs text-destructive">
                    {deadlineError}
                  </p>
                ) : null}
              </div>
              <div className="space-y-1 sm:col-span-2">
                <Label htmlFor="rfq-notes">Notes</Label>
                <p id="rfq-notes-hint" className="text-xs text-muted-foreground">
                  Optional instructions included in the RFQ e-mail or signed envelope.
                </p>
                <Textarea
                  id="rfq-notes"
                  name="notes"
                  rows={3}
                  value={notes}
                  onChange={(event) => setNotes(event.target.value)}
                  aria-describedby="rfq-notes-hint"
                  disabled={dispatch.isPending}
                />
              </div>
            </div>

            <div aria-live="assertive" aria-atomic="true" className="sr-only">
              {failure !== null
                ? `${failure.title}. ${failure.detail}${
                    failure.partial
                      ? ` Succeeded: ${(failure.succeeded ?? []).join(', ')}. Failed: ${(failure.failed ?? []).join(', ')}.`
                      : ''
                  }`
                : ''}
            </div>

            {failure !== null ? (
              <div className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/5 p-3">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" aria-hidden="true" />
                <div>
                  <p className="text-sm font-medium text-destructive">{failure.title}</p>
                  <p className="text-xs text-muted-foreground">{failure.detail}</p>
                  {failure.partial ? (
                    <div className="mt-2 space-y-1 text-xs text-muted-foreground">
                      {(failure.succeeded ?? []).length > 0 ? (
                        <p>
                          <span className="font-medium text-foreground">Succeeded:</span>{' '}
                          {(failure.succeeded ?? []).join(', ')}
                        </p>
                      ) : null}
                      {(failure.failed ?? []).length > 0 ? (
                        <p>
                          <span className="font-medium text-foreground">Failed:</span>{' '}
                          {(failure.failed ?? []).join(', ')}
                        </p>
                      ) : null}
                      <p>
                        Already delivered suppliers will be skipped; click Dispatch RFQ to retry
                        only the failed recipients.
                      </p>
                    </div>
                  ) : null}
                  {failure.action === 'email-accounts' && canManageMailbox ? (
                    <Button asChild variant="link" size="sm" className="mt-1 h-auto p-0">
                      <Link to="/email-accounts">Open Email Accounts</Link>
                    </Button>
                  ) : null}
                </div>
              </div>
            ) : null}

            <DialogFooter>
              <Button type="button" variant="outline" onClick={onClose} disabled={dispatch.isPending}>
                Cancel
              </Button>
              <Button type="submit" disabled={dispatch.isPending}>
                {dispatch.isPending ? <Loader2 className="animate-spin" /> : <RadioTower />}
                Dispatch RFQ
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}
