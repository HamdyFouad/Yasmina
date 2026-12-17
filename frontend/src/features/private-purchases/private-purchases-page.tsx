import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ExternalLink,
  FilePlus2,
  Link2,
  Loader2,
  Mail,
  MapPin,
  Play,
  RadioTower,
  Search,
  ShieldCheck,
  Sparkles,
  Store,
  Target,
  Truck,
  Upload,
  Users,
} from 'lucide-react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { toast } from 'sonner'

import { ExportMenu } from '@/components/export-menu'
import { PageHeader } from '@/components/page-header'
import { TablePagination } from '@/components/table-pagination'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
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
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Textarea } from '@/components/ui/textarea'
import {
  COMPANY_TYPE_LABELS,
  FIT_VERDICT_LABELS,
  STATUS_LABELS,
  TYPE_LABELS,
  fitVerdictTone,
  statusTone,
} from '@/features/private-purchases/labels'
import { useAuth } from '@/features/auth/auth-context'
import { PrivatePurchasesImportDialog } from '@/features/private-purchases/private-purchases-import-dialog'
import { PrivateSourceDialog } from '@/features/private-purchases/private-source-dialog'
import { CreateManualTenderDialog } from '@/features/tenders/create-manual-tender-dialog'
import { CpvFilter } from '@/features/tenders/cpv-filter'
import { DispatchRfqDialog } from '@/features/tenders/dispatch-rfq-dialog'
import { useCpvFilterState } from '@/features/tenders/use-cpv-filter-state'
import { apiErrorMessage } from '@/lib/api-error'
import { BUNDESLAENDER } from '@/lib/bundeslaender'
import { downloadExport, type ExportFormat } from '@/lib/export-download'
import {
  discoverPrivatePurchases,
  fetchPrivatePurchases,
  fetchPrivateSources,
  generatePrivateDraft,
  promotePrivateCustomer,
  promotePrivateSupplier,
  privateExportParams,
  qualifyPrivateOpportunity,
  qualifyPrivatePurchases,
  savePrivateDraft,
  updatePrivateStatus,
} from '@/lib/private-purchases-api'
import { fetchCpvCategories } from '@/lib/tenders-api'
import { formatDate, titleCase } from '@/lib/utils'
import type {
  PrivateDiscoveryResult,
  PrivateDraftResponse,
  PrivateFitFinding,
  PrivateFitVerdict,
  PrivateOpportunity,
  PrivateOpportunityStatus,
  PrivateOutreachDraft,
  PrivateTypeFilter,
} from '@/types/private-purchases'

const PAGE_LIMIT = 100

function parseScoreParam(value: string): number | null {
  if (!/^\d+$/.test(value.trim())) {
    return null
  }
  const parsed = Number.parseInt(value.trim(), 10)
  return parsed >= 1 && parsed <= 10 ? parsed : null
}

function recordTone(type: string): 'default' | 'secondary' | 'warning' {
  if (type === 'private_supplier') return 'secondary'
  if (type === 'corporate_buyer_portal') return 'warning'
  return 'default'
}

function summarizeDiscoveryFailure(value: string): string {
  const cleaned = value
    .replace(/https?:\/\/\S+/g, '')
    .replace(/\s+for\s*$/i, '')
    .replace(/\s+/g, ' ')
    .trim()
  return cleaned.length > 120 ? `${cleaned.slice(0, 117)}…` : cleaned
}

function formatVolume(value: string | null, currency: string): string {
  if (value === null) return '—'
  const number = Number(value)
  if (!Number.isFinite(number)) return '—'
  return new Intl.NumberFormat('de-DE', {
    style: 'currency',
    currency: currency || 'EUR',
    maximumFractionDigits: 0,
  }).format(number)
}

function Metric({
  label,
  value,
  hint,
}: {
  label: string
  value: string | number
  hint: string
}) {
  return (
    <Card>
      <CardContent className="space-y-1 p-4">
        <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</p>
        <p className="text-2xl font-semibold tabular-nums">{value}</p>
        <p className="text-xs text-muted-foreground">{hint}</p>
      </CardContent>
    </Card>
  )
}

function ResultChips({ opportunity }: { opportunity: PrivateOpportunity }) {
  return (
    <div className="flex flex-wrap gap-1">
      {opportunity.cpv_categories.slice(0, 2).map((slug) => (
        <Badge key={slug} variant="outline" className="text-[10px]">
          {titleCase(slug.replaceAll('_', ' '))}
        </Badge>
      ))}
      {opportunity.cpv_categories.length > 2 ? (
        <Badge variant="outline" className="text-[10px]">
          +{opportunity.cpv_categories.length - 2}
        </Badge>
      ) : null}
    </div>
  )
}

function FitBadge({ opportunity }: { opportunity: PrivateOpportunity }) {
  if (!opportunity.fit_verdict || opportunity.qualification_score == null) {
    return (
      <Badge variant="outline" className="text-[10px]">
        Not scored
      </Badge>
    )
  }
  return (
    <Badge variant={fitVerdictTone(opportunity.fit_verdict)}>
      {FIT_VERDICT_LABELS[opportunity.fit_verdict]} · {opportunity.qualification_score}/10
    </Badge>
  )
}

function FindingList({
  title,
  findings,
  empty,
}: {
  title: string
  findings: PrivateFitFinding[]
  empty: string
}) {
  return (
    <div className="space-y-1">
      <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{title}</p>
      {findings.length === 0 ? (
        <p className="text-xs text-muted-foreground">{empty}</p>
      ) : (
        <ul className="space-y-1 text-sm">
          {findings.map((finding) => (
            <li key={finding.code} className="flex gap-2">
              <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-current opacity-60" />
              <span>
                <span className="font-medium">{finding.label}.</span>{' '}
                <span className="text-muted-foreground">{finding.detail}</span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function DetailField({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="space-y-0.5">
      <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</dt>
      <dd className="text-sm">{value || '—'}</dd>
    </div>
  )
}

function OpportunityDetailSheet({
  opportunity,
  onClose,
  onDraft,
  onDispatchRfq,
  onConvertToTender,
  onPromoteCustomer,
  onPromoteSupplier,
  onQualify,
  onStatusChange,
  pending,
  qualifying,
  statusPending,
  canWrite,
  canPromote,
}: {
  opportunity: PrivateOpportunity
  onClose: () => void
  onDraft: () => void
  onDispatchRfq: () => void
  onConvertToTender: () => void
  onPromoteCustomer: () => void
  onPromoteSupplier: () => void
  onQualify: () => void
  onStatusChange: (status: PrivateOpportunityStatus) => void
  pending: boolean
  qualifying: boolean
  statusPending: boolean
  canWrite: boolean
  canPromote: boolean
}) {
  return (
    <Sheet open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <SheetContent aria-describedby={undefined}>
        <SheetHeader>
          <SheetTitle>{opportunity.company_name}</SheetTitle>
          <SheetDescription>
            {TYPE_LABELS[opportunity.record_type] ?? opportunity.record_type} ·{' '}
            {opportunity.source_domain}
          </SheetDescription>
        </SheetHeader>
        <div className="flex-1 overflow-y-auto p-5">
          <dl className="grid gap-4 sm:grid-cols-2">
            <DetailField label="Company type" value={COMPANY_TYPE_LABELS[opportunity.company_type]} />
            <DetailField
              label="Status"
              value={
                canWrite ? (
                  <Select
                    value={opportunity.status}
                    onValueChange={(value) => onStatusChange(value as PrivateOpportunityStatus)}
                    disabled={statusPending}
                  >
                    <SelectTrigger id="private-detail-status" aria-label="Private lead status">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {Object.entries(STATUS_LABELS).map(([value, label]) => (
                        <SelectItem key={value} value={value}>
                          {label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                ) : (
                  <Badge variant={statusTone(opportunity.status)}>
                    {STATUS_LABELS[opportunity.status] ?? opportunity.status}
                  </Badge>
                )
              }
            />
            <DetailField
              label="Address"
              value={
                <span className="flex items-start gap-1">
                  <MapPin className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>
                    {[opportunity.street, opportunity.postal_code, opportunity.city]
                      .filter(Boolean)
                      .join(', ') || '—'}
                    {opportunity.bundesland ? ` · ${opportunity.bundesland}` : ''}
                  </span>
                </span>
              }
            />
            <DetailField label="Deadline" value={formatDate(opportunity.deadline_date)} />
            <DetailField
              label="Estimated volume"
              value={formatVolume(opportunity.estimated_volume_net, opportunity.currency)}
            />
            <DetailField label="Discovered" value={formatDate(opportunity.discovered_at)} />
            <DetailField
              label="Contact"
              value={
                <span className="space-y-1">
                  {opportunity.contact_email ? (
                    <a className="block break-all text-primary underline" href={`mailto:${opportunity.contact_email}`}>
                      {opportunity.contact_email}
                    </a>
                  ) : null}
                  {opportunity.contact_phone ? <span className="block">{opportunity.contact_phone}</span> : null}
                </span>
              }
            />
            <DetailField
              label="Links"
              value={
                <span className="space-y-1">
                  <a
                    className="flex items-center gap-1 break-all text-primary underline"
                    href={opportunity.source_url}
                    target="_blank"
                    rel="noreferrer"
                  >
                    Source <ExternalLink className="h-3 w-3" aria-hidden="true" />
                  </a>
                  {opportunity.portal_registration_url ? (
                    <a
                      className="flex items-center gap-1 break-all text-primary underline"
                      href={opportunity.portal_registration_url}
                      target="_blank"
                      rel="noreferrer"
                    >
                      Supplier portal <ExternalLink className="h-3 w-3" aria-hidden="true" />
                    </a>
                  ) : null}
                </span>
              }
            />
          </dl>
          <div className="mt-5 space-y-2">
            <p className="text-sm font-medium">{opportunity.title || 'Private-sector opportunity'}</p>
            <p className="whitespace-pre-line text-sm text-muted-foreground">
              {opportunity.description || 'No description extracted.'}
            </p>
          </div>
          <div className="mt-5 flex flex-wrap gap-1">
            {opportunity.cpv_categories.map((slug) => (
              <Badge key={slug} variant="secondary">
                {titleCase(slug.replaceAll('_', ' '))}
              </Badge>
            ))}
          </div>
          {opportunity.matched_keywords.length > 0 ? (
            <p className="mt-3 text-xs text-muted-foreground">
              Matched keywords: {opportunity.matched_keywords.join(', ')}
            </p>
          ) : null}
          <div className="mt-5 space-y-3 rounded-lg border border-border bg-muted/30 p-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <p className="text-sm font-semibold">Qualification &amp; Go/No-Go</p>
                <p className="text-xs text-muted-foreground">
                  {opportunity.qualification_score !== null
                    ? `Fit score ${opportunity.qualification_score}/10`
                    : 'This lead has not been scored yet.'}
                  {opportunity.qualified_at
                    ? ` · evaluated ${formatDate(opportunity.qualified_at)}`
                    : ''}
                </p>
              </div>
              <FitBadge opportunity={opportunity} />
            </div>
            {opportunity.qualification_summary ? (
              <p className="text-sm">{opportunity.qualification_summary}</p>
            ) : null}
            <FindingList
              title="Why pursue"
              findings={opportunity.fit_reasons ?? []}
              empty="No positive fit signals were detected."
            />
            <FindingList
              title="Why skip / risks"
              findings={opportunity.risk_flags ?? []}
              empty="No risk flags were detected."
            />
          </div>
        </div>
        <SheetFooter>
          <Button type="button" variant="outline" onClick={onClose}>
            Close
          </Button>
          {opportunity.linked_tender_id ? (
            <Button asChild variant="outline">
              <Link to={`/tenders?tender=${opportunity.linked_tender_id}`}>
                <FilePlus2 aria-hidden="true" />
                Open Tender
              </Link>
            </Button>
          ) : null}
          {canWrite ? (
            <>
              <Button type="button" variant="outline" onClick={onQualify} disabled={qualifying}>
                {qualifying ? (
                  <Loader2 className="animate-spin" aria-hidden="true" />
                ) : (
                  <Target aria-hidden="true" />
                )}
                Re-evaluate fit
              </Button>
              {canPromote ? (
                <>
                  <Button
                    type="button"
                    variant="outline"
                    onClick={onPromoteSupplier}
                    disabled={pending || opportunity.linked_supplier_id !== null}
                  >
                    <Truck aria-hidden="true" />
                    {opportunity.linked_supplier_id ? 'Added to Suppliers' : 'Add to Suppliers'}
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    onClick={onPromoteCustomer}
                    disabled={pending || opportunity.linked_customer_id !== null}
                  >
                    <Users aria-hidden="true" />
                    {opportunity.linked_customer_id ? 'Added to Customers' : 'Add to Customers'}
                  </Button>
                </>
              ) : null}
              <Button
                type="button"
                variant="outline"
                aria-label={`Dispatch RFQ for ${opportunity.company_name}`}
                onClick={onDispatchRfq}
                disabled={pending}
              >
                <RadioTower aria-hidden="true" />
                Dispatch RFQ
              </Button>
              {opportunity.linked_tender_id ? null : (
                <Button
                  type="button"
                  variant="outline"
                  onClick={onConvertToTender}
                  disabled={pending}
                >
                  <FilePlus2 aria-hidden="true" />
                  Convert to Tender / RFQ
                </Button>
              )}
              <Button type="button" onClick={onDraft}>
                <Mail aria-hidden="true" />
                Draft B2B Email
              </Button>
            </>
          ) : null}
        </SheetFooter>
      </SheetContent>
    </Sheet>
  )
}

function DraftSheet({
  opportunity,
  initialDraft,
  generating,
  onClose,
  onSaved,
}: {
  opportunity: PrivateOpportunity
  initialDraft: PrivateDraftResponse | null
  generating: boolean
  onClose: () => void
  onSaved: (draft: PrivateDraftResponse) => void
}) {
  const queryClient = useQueryClient()
  const [draft, setDraft] = React.useState<PrivateOutreachDraft | null>(initialDraft)
  const [error, setError] = React.useState<string | null>(null)

  const regenerate = useMutation({
    mutationFn: (input: { language: 'de' | 'de_en'; previous: 'de' | 'de_en' }) =>
      generatePrivateDraft(opportunity.id, input.language),
    onSuccess: (result) => {
      setDraft(result)
      toast.success('Draft regenerated', { description: `Language: ${result.language}` })
    },
    onError: (mutationError, input) => {
      setDraft((current) => (current === null ? current : { ...current, language: input.previous }))
      setError(apiErrorMessage(mutationError))
    },
  })

  const save = useMutation({
    mutationFn: async (saveToZoho: boolean) => {
      if (draft === null) {
        throw new Error('No draft is available yet')
      }
      return savePrivateDraft(opportunity.id, draft, saveToZoho)
    },
    onSuccess: async (result) => {
      if (result.zoho_error) {
        toast.warning('Draft saved locally', { description: result.zoho_error })
      } else if (result.zoho_saved) {
        toast.success('Draft saved to Zoho Drafts')
      } else {
        toast.success('Draft saved')
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['private-purchases'] }),
        queryClient.invalidateQueries({ queryKey: ['private-purchases', opportunity.id] }),
      ])
      onSaved(result)
      onClose()
    },
    onError: (mutationError) => {
      setError(apiErrorMessage(mutationError))
    },
  })

  const update = (patch: Partial<PrivateOutreachDraft>): void => {
    setDraft((current) => (current === null ? current : { ...current, ...patch }))
  }

  return (
    <Sheet open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <SheetContent aria-describedby={undefined}>
        <SheetHeader>
          <SheetTitle>Draft B2B email</SheetTitle>
          <SheetDescription>
            Draft-only message for {opportunity.company_name}. Nothing is sent automatically.
          </SheetDescription>
        </SheetHeader>
        <div className="flex-1 space-y-4 overflow-y-auto p-5">
          {generating || regenerate.isPending ? (
            <p className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              {regenerate.isPending ? 'Regenerating the draft…' : 'Generating the draft…'}
            </p>
          ) : null}
          {draft === null && !generating ? (
            <p role="alert" className="text-sm text-destructive">
              No draft could be generated. Try again from the row action.
            </p>
          ) : null}
          {draft !== null ? (
            <div className="space-y-3">
              <div className="grid gap-3 sm:grid-cols-2">
                <div className="space-y-1">
                  <Label htmlFor="private-draft-language">Language</Label>
                  <Select
                    value={draft.language}
                    disabled={regenerate.isPending}
                    onValueChange={(value) => {
                      const next = value as 'de' | 'de_en'
                      if (next === draft.language || regenerate.isPending) {
                        return
                      }
                      const previous = draft.language
                      setError(null)
                      update({ language: next })
                      regenerate.mutate({ language: next, previous })
                    }}
                  >
                    <SelectTrigger id="private-draft-language">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="de">Deutsch</SelectItem>
                      <SelectItem value="de_en">Deutsch + English</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-1">
                  <Label htmlFor="private-draft-recipient">Recipient e-mail</Label>
                  <Input
                    id="private-draft-recipient"
                    type="email"
                    value={draft.recipient_email}
                    onChange={(event) => update({ recipient_email: event.target.value })}
                  />
                </div>
              </div>
              <div className="space-y-1">
                <Label htmlFor="private-draft-subject">Subject</Label>
                <Input
                  id="private-draft-subject"
                  value={draft.subject}
                  onChange={(event) => update({ subject: event.target.value })}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="private-draft-body">Message</Label>
                <Textarea
                  id="private-draft-body"
                  className="min-h-80"
                  value={draft.body}
                  onChange={(event) => update({ body: event.target.value })}
                />
              </div>
            </div>
          ) : null}
          {error !== null ? (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          ) : null}
        </div>
        <SheetFooter>
          <Button
            type="button"
            variant="outline"
            onClick={onClose}
            disabled={save.isPending || regenerate.isPending}
          >
            Cancel
          </Button>
          <Button
            type="button"
            variant="outline"
            disabled={
              draft === null ||
              save.isPending ||
              regenerate.isPending ||
              !draft.subject.trim() ||
              !draft.body.trim()
            }
            onClick={() => save.mutate(false)}
          >
            {save.isPending ? <Loader2 className="animate-spin" aria-hidden="true" /> : <ShieldCheck aria-hidden="true" />}
            Save Draft
          </Button>
          <Button
            type="button"
            disabled={
              draft === null ||
              save.isPending ||
              regenerate.isPending ||
              !draft.subject.trim() ||
              !draft.body.trim()
            }
            onClick={() => save.mutate(true)}
          >
            <Mail aria-hidden="true" />
            Save to Zoho Drafts
          </Button>
        </SheetFooter>
      </SheetContent>
    </Sheet>
  )
}

export function PrivatePurchasesPage() {
  const { hasRole } = useAuth()
  const canWrite = hasRole('admin', 'sales')
  const canPromote = hasRole('admin')
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const recordType = (searchParams.get('type') as PrivateTypeFilter | null) ?? 'all'
  const bundesland = searchParams.get('bundesland') ?? ''
  const status = searchParams.get('status') ?? ''
  const search = searchParams.get('q') ?? ''
  const verdictParam = searchParams.get('verdict') ?? 'all'
  const minScoreParam = searchParams.get('min_score') ?? ''
  const maxScoreParam = searchParams.get('max_score') ?? ''
  const sortParam = searchParams.get('sort') ?? 'fit'
  const [searchInput, setSearchInput] = React.useState(search)
  const [page, setPage] = React.useState(0)
  const [selected, setSelected] = React.useState<PrivateOpportunity | null>(null)
  const [convertOpportunity, setConvertOpportunity] = React.useState<PrivateOpportunity | null>(null)
  const [rfqOpportunity, setRfqOpportunity] = React.useState<PrivateOpportunity | null>(null)
  const [draftOpportunity, setDraftOpportunity] = React.useState<PrivateOpportunity | null>(null)
  const [draft, setDraft] = React.useState<PrivateDraftResponse | null>(null)
  const [importOpen, setImportOpen] = React.useState(false)
  const [sourceOpen, setSourceOpen] = React.useState(false)

  const categoriesQuery = useQuery({
    queryKey: ['tenders', 'cpv-categories'],
    queryFn: fetchCpvCategories,
    staleTime: 300_000,
  })
  const cpv = useCpvFilterState(categoriesQuery.data?.categories ?? [], () => setPage(0))
  const sourcesQuery = useQuery({
    queryKey: ['private-purchases', 'sources'],
    queryFn: fetchPrivateSources,
  })

  const updateParam = (key: string, value: string): void => {
    const next = new URLSearchParams(searchParams)
    if (value === '') {
      next.delete(key)
    } else {
      next.set(key, value)
    }
    setPage(0)
    setSearchParams(next, { replace: true })
  }

  const list = useQuery({
    queryKey: [
      'private-purchases',
      {
        recordType,
        bundesland,
        status,
        search,
        verdict: verdictParam,
        minScore: minScoreParam,
        maxScore: maxScoreParam,
        sort: sortParam,
        page,
        cpv: cpv.filterKey,
      },
    ],
    queryFn: () =>
      fetchPrivatePurchases({
        recordType,
        bundesland: bundesland || null,
        status: status ? (status as PrivateOpportunity['status']) : null,
        search,
        fitVerdict: verdictParam as PrivateFitVerdict | 'all',
        minScore: parseScoreParam(minScoreParam),
        maxScore: parseScoreParam(maxScoreParam),
        sortBy:
          sortParam === 'fit'
            ? 'qualification_score'
            : sortParam === 'deadline'
              ? 'deadline_date'
              : sortParam === 'volume'
                ? 'estimated_volume_net'
                : 'discovered_at',
        sortDir: sortParam === 'deadline' ? 'asc' : 'desc',
        cpv: cpv.filter,
        limit: PAGE_LIMIT,
        offset: page * PAGE_LIMIT,
      }),
  })

  const discover = useMutation({
    mutationFn: async (): Promise<PrivateDiscoveryResult> => {
      if (cpv.mode === 'none') {
        throw new Error('Select at least one CPV category or code before discovery.')
      }
      return discoverPrivatePurchases({
        selectAll: cpv.mode === 'all',
        categories: cpv.filter?.categories ?? [],
        codes: cpv.filter?.codes ?? [],
        recordType:
          recordType === 'buyer'
            ? 'private_rfp'
            : recordType === 'private_supplier'
              ? 'private_supplier'
              : 'all',
        bundesland: bundesland || null,
        keyword: search || null,
        maxResults: 25,
      })
    },
    onSuccess: async (result) => {
      const sourceCount = result.sources?.count ?? 0
      const storedLeads = list.data?.stats?.total ?? 0
      const storedLeadsLabel = storedLeads.toLocaleString('de-DE')
      if (result.errors.length > 0) {
        const reason = summarizeDiscoveryFailure(result.errors[0] ?? '')
        const detail = [
          `${result.errors.length} query/source failure(s)`,
          reason ? `first: ${reason}` : '',
        ]
          .filter(Boolean)
          .join(' — ')
        if (result.stored > 0) {
          toast.warning('Private discovery finished with errors', {
            description: `${detail}. ${result.stored} lead(s) were stored.`,
          })
        } else {
          toast.error('Private discovery could not fetch new leads', {
            description: `${detail}. Your ${storedLeadsLabel} stored lead(s) are unchanged — add a custom source URL for direct fetching or check the configured search provider.`,
          })
        }
      } else if (result.stored === 0) {
        const reason =
          sourceCount === 0
            ? 'The web search returned no private pages and no custom sources are configured.'
            : 'The web search and the custom sources returned no new private pages.'
        toast.warning('No new private leads from this run', {
          description: `${reason} Your ${storedLeadsLabel} stored lead(s) are unchanged — add a source URL for direct fetching or change the CPV/keyword filters.`,
        })
      } else {
        const sourceSuffix = sourceCount > 0 ? ` · ${sourceCount} custom source(s) fetched` : ''
        const qualified = result.qualification
        const fitSuffix = qualified
          ? ` · ${qualified.pursue} worth pursuing, ${qualified.review} need review`
          : ''
        toast.success('Private discovery complete', {
          description: `${result.stored} lead(s) stored: ${result.inserted} new, ${result.updated} updated${sourceSuffix}${fitSuffix}.`,
        })
      }
      await queryClient.invalidateQueries({ queryKey: ['private-purchases'] })
    },
    onError: (error) => {
      toast.error('Private discovery failed', { description: apiErrorMessage(error) })
    },
  })

  const customerPromotion = useMutation({
    mutationFn: (id: string) => promotePrivateCustomer(id),
    onSuccess: async (result, id) => {
      toast.success(result.created ? 'Added to Customers' : 'Existing customer linked', {
        description: result.customer.name,
      })
      setSelected((current) =>
        current !== null && current.id === id
          ? { ...current, linked_customer_id: result.customer.id, status: 'promoted' }
          : current,
      )
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['private-purchases'] }),
        queryClient.invalidateQueries({ queryKey: ['master-data'] }),
      ])
    },
    onError: (error) => {
      toast.error('Could not add customer', { description: apiErrorMessage(error) })
    },
  })

  const supplierPromotion = useMutation({
    mutationFn: (id: string) => promotePrivateSupplier(id),
    onSuccess: async (result, id) => {
      toast.success(result.created ? 'Added to Suppliers' : 'Existing supplier linked', {
        description: result.supplier.name,
      })
      setSelected((current) =>
        current !== null && current.id === id
          ? { ...current, linked_supplier_id: result.supplier.id, status: 'promoted' }
          : current,
      )
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['private-purchases'] }),
        queryClient.invalidateQueries({ queryKey: ['master-data'] }),
      ])
    },
    onError: (error) => {
      toast.error('Could not add supplier', { description: apiErrorMessage(error) })
    },
  })

  const batchQualification = useMutation({
    mutationFn: () => qualifyPrivatePurchases({ force: true }),
    onSuccess: async (result) => {
      const skipped = result.skipped > 0 ? ` · ${result.skipped} already current` : ''
      toast.success(`Qualified ${result.evaluated} lead(s)`, {
        description: `${result.pursue} worth pursuing · ${result.review} need review · ${result.skip} low fit${skipped}.`,
      })
      await queryClient.invalidateQueries({ queryKey: ['private-purchases'] })
    },
    onError: (error) => {
      toast.error('Could not qualify private leads', { description: apiErrorMessage(error) })
    },
  })

  const singleQualification = useMutation({
    mutationFn: (id: string) => qualifyPrivateOpportunity(id, true),
    onSuccess: async (updated) => {
      setSelected(updated)
      toast.success('Lead re-evaluated', {
        description:
          updated.fit_verdict !== null
            ? `${FIT_VERDICT_LABELS[updated.fit_verdict]} · ${updated.qualification_score}/10`
            : 'No score was returned.',
      })
      await queryClient.invalidateQueries({ queryKey: ['private-purchases'] })
    },
    onError: (error) => {
      toast.error('Could not qualify this lead', { description: apiErrorMessage(error) })
    },
  })

  const statusUpdate = useMutation({
    mutationFn: ({ id, nextStatus }: { id: string; nextStatus: PrivateOpportunityStatus }) =>
      updatePrivateStatus(id, nextStatus),
    onSuccess: async (updated) => {
      setSelected(updated)
      toast.success(`Lead marked ${STATUS_LABELS[updated.status] ?? updated.status}`, {
        description: updated.company_name,
      })
      await queryClient.invalidateQueries({ queryKey: ['private-purchases'] })
    },
    onError: (error) => {
      toast.error('Could not update the lead status', { description: apiErrorMessage(error) })
    },
  })

  const draftGeneration = useMutation({
    mutationFn: ({ id, language }: { id: string; language: 'de' | 'de_en' }) =>
      generatePrivateDraft(id, language),
    onSuccess: (result) => {
      setDraft(result)
    },
    onError: (error) => {
      toast.error('Could not draft the e-mail', { description: apiErrorMessage(error) })
    },
  })

  const openDraft = (opportunity: PrivateOpportunity): void => {
    setSelected(null)
    setDraftOpportunity(opportunity)
    setDraft(null)
    if (opportunity.outreach_draft_json) {
      setDraft(opportunity.outreach_draft_json as PrivateDraftResponse)
    } else {
      draftGeneration.mutate({ id: opportunity.id, language: 'de' })
    }
  }

  const stats = list.data?.stats
  const topState = stats?.top_bundeslaender[0]
  const promotionPending = customerPromotion.isPending || supplierPromotion.isPending
  const exportParams = privateExportParams({
    recordType,
    bundesland: bundesland || null,
    status: status ? (status as PrivateOpportunity['status']) : null,
    search,
    fitVerdict: verdictParam as PrivateFitVerdict | 'all',
    minScore: parseScoreParam(minScoreParam),
    maxScore: parseScoreParam(maxScoreParam),
    cpv: cpv.filter,
  })

  const handleExport = async (format: ExportFormat): Promise<void> => {
    await downloadExport('/private-purchases/export', exportParams, format, 'private-purchases')
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Private Sector"
        description="Private-sector RFPs, corporate buyer portals and B2B suppliers from custom source URLs and CPV-driven discovery — separate from public tenders."
        actions={
          <div className="flex flex-wrap gap-2">
            {canWrite ? (
              <>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => setSourceOpen(true)}
                >
                  <Link2 aria-hidden="true" />
                  Add Source URL
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => setImportOpen(true)}
                >
                  <Upload aria-hidden="true" />
                  Import CSV
                </Button>
                <Button
                  type="button"
                  size="sm"
                  onClick={() => discover.mutate()}
                  disabled={discover.isPending || cpv.mode === 'none'}
                  aria-busy={discover.isPending}
                >
                  {discover.isPending ? (
                    <Loader2 className="animate-spin" aria-hidden="true" />
                  ) : (
                    <Play aria-hidden="true" />
                  )}
                  Run Private Discovery & Fetch
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => batchQualification.mutate()}
                  disabled={batchQualification.isPending || (list.data?.stats?.total ?? 0) === 0}
                  aria-busy={batchQualification.isPending}
                >
                  {batchQualification.isPending ? (
                    <Loader2 className="animate-spin" aria-hidden="true" />
                  ) : (
                    <Sparkles aria-hidden="true" />
                  )}
                  Qualify Leads
                </Button>
              </>
            ) : null}
            <ExportMenu onExport={handleExport} />
          </div>
        }
      />

      {cpv.mode === 'none' ? (
        <p className="rounded-md border border-warning/40 bg-warning/5 p-3 text-xs text-warning">
          Select at least one CPV category or code before running private discovery.
        </p>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-6">
        <Metric
          label="Total private leads"
          value={stats?.total ?? 0}
          hint="Private RFPs, buyer portals and supplier leads."
        />
        <Metric
          label="Worth pursuing"
          value={stats?.pursue ?? 0}
          hint={
            stats && stats.average_score !== null && stats.average_score !== undefined
              ? `Average fit ${stats.average_score}/10 · ${stats.review} need review.`
              : 'Run Qualify Leads to score stored opportunities.'
          }
        />
        <Metric
          label="RFPs & buyer portals"
          value={stats?.buyer_portals ?? 0}
          hint="Private tenders and corporate procurement portals."
        />
        <Metric
          label="Suppliers & manufacturers"
          value={stats?.private_supplier ?? 0}
          hint="Private manufacturers, wholesalers and B2B suppliers."
        />
        <Metric
          label="Custom sources"
          value={sourcesQuery.data?.enabled ?? 0}
          hint={
            (sourcesQuery.data?.count ?? 0) > 0
              ? `${sourcesQuery.data?.count ?? 0} registered · fetched directly with robots compliance.`
              : 'Add a source URL to fetch private portals directly.'
          }
        />
        <Metric
          label="Top Bundesland"
          value={topState ? topState.bundesland : '—'}
          hint={topState ? `${topState.count} lead(s)` : 'No regional leads yet.'}
        />
      </div>

      <CpvFilter
        categories={categoriesQuery.data?.categories ?? []}
        totalCodes={categoriesQuery.data?.total_codes ?? 0}
        selectedBases={cpv.selectedBases}
        isLoading={categoriesQuery.isLoading}
        error={categoriesQuery.isError ? apiErrorMessage(categoriesQuery.error) : null}
        title="CPV categories"
        description="The same 7-category / 49-code filter used by Tenders and Market Winners."
        onToggleAll={cpv.toggleAll}
        onToggleCategory={cpv.toggleCategory}
        onToggleCode={cpv.toggleCode}
        onClear={cpv.clear}
      />

      <search aria-label="Filter private purchases" className="rounded-lg border border-border bg-card p-4">
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4 xl:items-end">
          <div className="space-y-1">
            <Label htmlFor="private-type">Type</Label>
            <Select
              value={recordType}
              onValueChange={(value) => {
                updateParam('type', value === 'all' ? '' : value)
              }}
            >
              <SelectTrigger id="private-type">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All private leads</SelectItem>
                <SelectItem value="buyer">Private RFPs & buyer portals</SelectItem>
                <SelectItem value="private_supplier">Private suppliers & manufacturers</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1">
            <Label htmlFor="private-bundesland">Bundesland</Label>
            <Select
              value={bundesland || 'ALL'}
              onValueChange={(value) => updateParam('bundesland', value === 'ALL' ? '' : value)}
            >
              <SelectTrigger id="private-bundesland">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="ALL">All Bundesländer</SelectItem>
                {BUNDESLAENDER.map((state) => (
                  <SelectItem key={state} value={state}>
                    {state}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1">
            <Label htmlFor="private-status">Status</Label>
            <Select
              value={status || 'ALL'}
              onValueChange={(value) => updateParam('status', value === 'ALL' ? '' : value)}
            >
              <SelectTrigger id="private-status">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="ALL">All statuses</SelectItem>
                {Object.entries(STATUS_LABELS).map(([value, label]) => (
                  <SelectItem key={value} value={value}>
                    {label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1">
            <Label htmlFor="private-fit">Fit verdict</Label>
            <Select
              value={verdictParam}
              onValueChange={(value) => updateParam('verdict', value === 'all' ? '' : value)}
            >
              <SelectTrigger id="private-fit">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All fit verdicts</SelectItem>
                {Object.entries(FIT_VERDICT_LABELS).map(([value, label]) => (
                  <SelectItem key={value} value={value}>
                    {label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1">
            <Label htmlFor="private-sort">Sort by</Label>
            <Select
              value={sortParam}
              onValueChange={(value) => updateParam('sort', value === 'fit' ? '' : value)}
            >
              <SelectTrigger id="private-sort">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="fit">Fit score (high → low)</SelectItem>
                <SelectItem value="newest">Newest first</SelectItem>
                <SelectItem value="deadline">Deadline (soonest)</SelectItem>
                <SelectItem value="volume">Estimated volume</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1">
            <Label htmlFor="private-min-score">Min score</Label>
            <Input
              id="private-min-score"
              type="number"
              min={1}
              max={10}
              step={1}
              inputMode="numeric"
              value={minScoreParam}
              onChange={(event) => {
                const value = event.target.value
                if (value === '' || /^([1-9]|10)$/.test(value)) {
                  updateParam('min_score', value)
                }
              }}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="private-max-score">Max score</Label>
            <Input
              id="private-max-score"
              type="number"
              min={1}
              max={10}
              step={1}
              inputMode="numeric"
              value={maxScoreParam}
              onChange={(event) => {
                const value = event.target.value
                if (value === '' || /^([1-9]|10)$/.test(value)) {
                  updateParam('max_score', value)
                }
              }}
            />
          </div>
          <form
            className="flex items-end gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              updateParam('q', searchInput.trim())
            }}
          >
            <div className="min-w-0 flex-1 space-y-1">
              <Label htmlFor="private-search">Keyword</Label>
              <Input
                id="private-search"
                type="search"
                placeholder="e.g. Hygiene, Müllsäcke, Reinigung"
                value={searchInput}
                onChange={(event) => setSearchInput(event.target.value)}
              />
            </div>
            <Button type="submit" variant="outline" size="sm">
              <Search aria-hidden="true" />
              Search
            </Button>
          </form>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => {
              setSearchInput('')
              setPage(0)
              setSearchParams(new URLSearchParams(), { replace: true })
            }}
          >
            Clear
          </Button>
        </div>
      </search>

      {list.isError ? (
        <p role="alert" className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive">
          {apiErrorMessage(list.error)}
        </p>
      ) : null}

      <Card>
        <CardHeader className="flex-row items-center justify-between gap-2">
          <div>
            <CardTitle className="text-base">Private leads</CardTitle>
            <p className="text-sm text-muted-foreground">
              {list.data ? `${list.data.count} matching lead(s)` : 'Loading…'}
            </p>
          </div>
          {list.isFetching ? (
            <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" aria-label="Refreshing" />
          ) : null}
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableCaption className="sr-only">
              Private-sector opportunities with company, type, CPV, region, status and actions.
            </TableCaption>
            <TableHeader>
              <TableRow>
                <TableHead>Company</TableHead>
                <TableHead>Type</TableHead>
                <TableHead>Fit</TableHead>
                <TableHead>CPV</TableHead>
                <TableHead>Region</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(list.data?.opportunities ?? []).map((opportunity) => (
                <TableRow key={opportunity.id}>
                  <TableCell className="min-w-56">
                    <a
                      className="font-medium underline-offset-2 hover:underline"
                      href={opportunity.source_url}
                      target="_blank"
                      rel="noreferrer"
                    >
                      {opportunity.company_name}
                    </a>
                    <p className="text-xs text-muted-foreground">{opportunity.source_domain}</p>
                    {opportunity.title ? (
                      <p className="line-clamp-2 text-xs text-muted-foreground">{opportunity.title}</p>
                    ) : null}
                  </TableCell>
                  <TableCell>
                    <Badge variant={recordTone(opportunity.record_type)}>
                      {TYPE_LABELS[opportunity.record_type] ?? opportunity.record_type}
                    </Badge>
                  </TableCell>
                  <TableCell className="min-w-40">
                    <FitBadge opportunity={opportunity} />
                    {opportunity.qualification_summary ? (
                      <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">
                        {opportunity.qualification_summary}
                      </p>
                    ) : null}
                  </TableCell>
                  <TableCell>
                    <ResultChips opportunity={opportunity} />
                  </TableCell>
                  <TableCell className="text-xs">
                    <span className="block">{opportunity.bundesland || '—'}</span>
                    <span className="text-muted-foreground">{opportunity.city || ''}</span>
                  </TableCell>
                  <TableCell>
                    <Badge variant={statusTone(opportunity.status)}>
                      {STATUS_LABELS[opportunity.status] ?? opportunity.status}
                    </Badge>
                  </TableCell>
                  <TableCell>
                    <div className="flex flex-wrap justify-end gap-1">
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => setSelected(opportunity)}
                        aria-label={`View details for ${opportunity.company_name}`}
                      >
                        View
                      </Button>
                      {canWrite ? (
                        <>
                          {canPromote ? (
                            <>
                              <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                disabled={opportunity.linked_customer_id !== null || promotionPending}
                                onClick={() => customerPromotion.mutate(opportunity.id)}
                              >
                                <Users aria-hidden="true" />
                                {opportunity.linked_customer_id ? 'Customer' : 'Add to Customers'}
                              </Button>
                              <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                disabled={opportunity.linked_supplier_id !== null || promotionPending}
                                onClick={() => supplierPromotion.mutate(opportunity.id)}
                              >
                                <Truck aria-hidden="true" />
                                {opportunity.linked_supplier_id ? 'Supplier' : 'Add to Suppliers'}
                              </Button>
                            </>
                          ) : null}
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            onClick={() => openDraft(opportunity)}
                          >
                            <Mail aria-hidden="true" />
                            Draft B2B Email
                          </Button>
                        </>
                      ) : null}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          {list.isLoading ? (
            <p className="flex items-center gap-2 p-4 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              Loading private leads…
            </p>
          ) : null}
          {list.data !== undefined && list.data.opportunities.length === 0 ? (
            <div className="space-y-2 p-6 text-center">
              <Store className="mx-auto h-8 w-8 text-muted-foreground" aria-hidden="true" />
              <p className="text-sm font-medium">No private leads match these filters</p>
              <p className="text-xs text-muted-foreground">
                Run Private Discovery with the selected CPV categories or clear a filter.
              </p>
            </div>
          ) : null}
        </CardContent>
      </Card>

      <TablePagination
        label="private leads"
        total={list.data?.count ?? 0}
        page={page}
        pageSize={PAGE_LIMIT}
        shown={list.data?.opportunities.length ?? 0}
        isFetching={list.isFetching}
        onPageChange={setPage}
      />

      {selected !== null ? (
        <OpportunityDetailSheet
          opportunity={selected}
          onClose={() => setSelected(null)}
          onDraft={() => openDraft(selected)}
          onDispatchRfq={() => {
            setRfqOpportunity(selected)
            setSelected(null)
          }}
          onConvertToTender={() => setConvertOpportunity(selected)}
          onPromoteCustomer={() => customerPromotion.mutate(selected.id)}
          onPromoteSupplier={() => supplierPromotion.mutate(selected.id)}
          onQualify={() => singleQualification.mutate(selected.id)}
          onStatusChange={(nextStatus) =>
            statusUpdate.mutate({ id: selected.id, nextStatus })
          }
          pending={promotionPending}
          qualifying={singleQualification.isPending}
          statusPending={statusUpdate.isPending}
          canWrite={canWrite}
          canPromote={canPromote}
        />
      ) : null}

      {convertOpportunity !== null ? (
        <CreateManualTenderDialog
          key={convertOpportunity.id}
          open
          onOpenChange={(open) => {
            if (!open) {
              setConvertOpportunity(null)
            }
          }}
          initialOpportunity={convertOpportunity}
          onCreated={({ tenderId, opportunity }) => {
            if (opportunity !== undefined) {
              setSelected(opportunity)
            }
            setConvertOpportunity(null)
            navigate(`/tenders?tender=${tenderId}`)
          }}
        />
      ) : null}

      {rfqOpportunity !== null ? (
        <DispatchRfqDialog
          key={rfqOpportunity.id}
          privateOpportunity={rfqOpportunity}
          onClose={() => setRfqOpportunity(null)}
        />
      ) : null}

      {draftOpportunity !== null ? (
        <DraftSheet
          key={`${draftOpportunity.id}-${draft?.generated_at ?? 'new'}`}
          opportunity={draftOpportunity}
          initialDraft={draft}
          generating={draftGeneration.isPending}
          onClose={() => {
            setDraftOpportunity(null)
            setDraft(null)
          }}
          onSaved={() => undefined}
        />
      ) : null}

      {importOpen ? (
        <PrivatePurchasesImportDialog onClose={() => setImportOpen(false)} />
      ) : null}

      {sourceOpen ? <PrivateSourceDialog onClose={() => setSourceOpen(false)} /> : null}
    </div>
  )
}
