import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Download,
  FileText,
  Loader2,
  Plus,
  RefreshCw,
  Sparkles,
  Truck,
  Users,
} from 'lucide-react'
import { toast } from 'sonner'

import { StatusBadge } from '@/components/status-badge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Separator } from '@/components/ui/separator'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { useAuth } from '@/features/auth/auth-context'
import type { ManualSupplierQuotePrefill } from '@/features/tenders/manual-supplier-quote-dialog'
import { SupplierQuotePanel } from '@/features/tenders/supplier-quote-panel'
import { TenderImportantLinksAndDocuments } from '@/features/tenders/tender-documents-section'
import { TenderEmailThreads } from '@/features/tenders/tender-email-threads'
import { TenderQualificationPanel } from '@/features/tenders/tender-qualification-panel'
import { TenderTimelineCard } from '@/features/tenders/tender-timeline-card'
import { apiErrorMessage } from '@/lib/api-error'
import { unitLabel } from '@/lib/labels'
import { downloadX84Bid, fetchOffers, matchTender } from '@/lib/offers-api'
import { assignTenderOwner, downloadTenderDocument, fetchTender } from '@/lib/tenders-api'
import { documentCountLabel, positionCountLabel } from '@/lib/tender-readiness'
import { fetchUsers } from '@/lib/users-api'
import {
  formatCurrency,
  formatDate,
  formatDateTime,
  formatPercent,
  formatQuantity,
  titleCase,
} from '@/lib/utils'
import type { CustomerOffer, Tender, TenderItem } from '@/types/domain'

function MetaItem({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs uppercase tracking-wide text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 text-sm font-medium text-foreground">{children}</dd>
    </div>
  )
}

function Section({
  title,
  description,
  action,
  children,
}: {
  title: string
  description?: string
  action?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold tracking-tight">{title}</h3>
          {description !== undefined ? (
            <p className="text-xs text-muted-foreground">{description}</p>
          ) : null}
        </div>
        {action}
      </div>
      {children}
    </section>
  )
}

function positionAttributes(item: TenderItem): string[] {
  const attributes: string[] = []
  if (item.material !== null) {
    attributes.push(titleCase(item.material))
  }
  if (item.color !== null) {
    attributes.push(titleCase(item.color))
  }
  if (item.glove_size !== 'NOT_APPLICABLE') {
    attributes.push(`Gr. ${item.glove_size}`)
  }
  if (item.thickness_mm !== null) {
    attributes.push(`${formatQuantity(item.thickness_mm)} mm`)
  }
  return attributes
}

function sourceFormatLabel(value: string): string {
  return value.startsWith('GAEB_') ? value.replace('_', ' ') : titleCase(value)
}

const X84_EXPORT_STATUSES: ReadonlySet<CustomerOffer['status']> = new Set([
  'APPROVED',
  'SENT',
  'ACCEPTED',
])

function OfferPricing({
  offer,
  canGenerateX84,
}: {
  offer: CustomerOffer
  canGenerateX84: boolean
}) {
  const [downloading, setDownloading] = React.useState(false)

  const handleX84Download = async (): Promise<void> => {
    setDownloading(true)
    try {
      await downloadX84Bid(offer.id, `${offer.offer_number}.x84`, {
        existing: offer.gaeb_export_path !== null,
        readOnly: !canGenerateX84,
      })
      toast.success('GAEB .x84 bid downloaded')
    } catch (error) {
      toast.error('GAEB export failed', { description: apiErrorMessage(error) })
    } finally {
      setDownloading(false)
    }
  }

  return (
    <details className="group rounded-md border border-border bg-background">
      <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-3 p-3 [&::-webkit-details-marker]:hidden">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="font-mono text-sm font-medium">{offer.offer_number}</span>
            <StatusBadge status={offer.status} />
          </div>
          <div className="mt-0.5 text-xs text-muted-foreground">
            {offer.supplier_name ?? 'No supplier linked'} · {offer.lines.length} line(s) · margin{' '}
            {formatPercent(offer.margin_rate)} · valid until {formatDate(offer.valid_until)}
          </div>
        </div>
        <div className="flex items-center gap-4 text-right">
          <div>
            <div className="text-[11px] uppercase tracking-wide text-muted-foreground">Net</div>
            <div className="text-sm font-medium">
              {formatCurrency(offer.total_net, offer.currency)}
            </div>
          </div>
          <div>
            <div className="text-[11px] uppercase tracking-wide text-muted-foreground">Gross</div>
            <div className="text-sm font-semibold">
              {formatCurrency(offer.total_gross, offer.currency)}
            </div>
          </div>
        </div>
      </summary>
      <div className="space-y-3 border-t border-border p-3">
        {X84_EXPORT_STATUSES.has(offer.status) &&
        (canGenerateX84 || offer.gaeb_export_path !== null) ? (
          <div className="flex justify-end">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={downloading}
              onClick={() => void handleX84Download()}
            >
              {downloading ? <Loader2 className="animate-spin" /> : <Download />}
              Download .x84 bid
            </Button>
          </div>
        ) : null}
        <dl className="grid gap-2 text-sm sm:grid-cols-3">
          <MetaItem label="Supplier">
            {offer.supplier_name ?? '—'}
            {offer.supplier_email !== null ? (
              <span className="block text-xs text-muted-foreground">{offer.supplier_email}</span>
            ) : null}
          </MetaItem>
          <MetaItem label="Source">
            {offer.source_email_id !== null ? 'Synced supplier e-mail' : 'Pricing workflow'}
            {offer.customer_reference !== null ? (
              <span className="block text-xs text-muted-foreground">
                {offer.customer_reference}
              </span>
            ) : null}
          </MetaItem>
          <MetaItem label="Net total">{formatCurrency(offer.total_net, offer.currency)}</MetaItem>
          <MetaItem label="VAT">{formatCurrency(offer.total_vat, offer.currency)}</MetaItem>
          <MetaItem label="Gross total">
            {formatCurrency(offer.total_gross, offer.currency)}
          </MetaItem>
        </dl>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Pos.</TableHead>
              <TableHead>Description</TableHead>
              <TableHead className="text-right">Qty</TableHead>
              <TableHead className="text-right">Unit net</TableHead>
              <TableHead className="text-right">Total net</TableHead>
              <TableHead className="text-right">VAT</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {offer.lines.map((line) => (
              <TableRow key={line.id}>
                <TableCell className="font-mono text-xs">{line.position_number}</TableCell>
                <TableCell className="max-w-72">
                  <span className="line-clamp-2">{line.description}</span>
                </TableCell>
                <TableCell className="whitespace-nowrap text-right">
                  {formatQuantity(line.quantity)} {unitLabel(line.unit)}
                </TableCell>
                <TableCell className="text-right">
                  {formatCurrency(line.unit_price_net, offer.currency)}
                </TableCell>
                <TableCell className="text-right">
                  {formatCurrency(line.total_net, offer.currency)}
                </TableCell>
                <TableCell className="text-right">{formatPercent(line.vat_rate)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </details>
  )
}

function TenderDetailBody({
  tenderId,
  onCreateOffer,
  onAddQuote,
  onDispatchRfq,
  onUseMatch,
}: {
  tenderId: string
  onCreateOffer: (tender: Tender) => void
  onAddQuote: (tender: Tender) => void
  onDispatchRfq: (tender: Tender) => void
  onUseMatch: (tender: Tender, prefill: ManualSupplierQuotePrefill) => void
}) {
  const { hasRole } = useAuth()
  const queryClient = useQueryClient()
  const isAdmin = hasRole('admin')
  const detail = useQuery({
    queryKey: ['tender', tenderId],
    queryFn: () => fetchTender(tenderId),
  })
  const users = useQuery({
    queryKey: ['auth', 'users'],
    queryFn: fetchUsers,
    enabled: isAdmin,
  })
  const assignOwner = useMutation({
    mutationFn: (username: string) => assignTenderOwner(tenderId, username),
    onSuccess: async (data) => {
      toast.success('Tender owner updated', {
        description: `${data.tender.tender_number} is now owned by ${data.tender.owner ?? 'Unassigned'}.`,
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['tender', tenderId] }),
        queryClient.invalidateQueries({ queryKey: ['tenders'] }),
        queryClient.invalidateQueries({ queryKey: ['ops', 'summary'] }),
      ])
    },
    onError: (error) => {
      toast.error('Owner assignment failed', { description: apiErrorMessage(error) })
    },
  })
  const offers = useQuery({
    queryKey: ['tender-offers', tenderId],
    queryFn: () => fetchOffers({ tenderId, limit: 200 }),
  })
  const match = useMutation({
    mutationFn: (id: string) => matchTender(id, 5),
  })
  const [downloading, setDownloading] = React.useState(false)

  const handleDownload = async (filename: string | null): Promise<void> => {
    setDownloading(true)
    try {
      await downloadTenderDocument(tenderId, filename ?? 'tender-document')
      toast.success('Document downloaded')
    } catch (error) {
      toast.error('Download failed', { description: apiErrorMessage(error) })
    } finally {
      setDownloading(false)
    }
  }

  if (detail.isLoading) {
    return (
      <div className="flex-1 min-h-0 space-y-3 overflow-y-auto p-5">
        <Skeleton className="h-5 w-40" />
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-40 w-full" />
      </div>
    )
  }

  if (detail.isError || detail.data === undefined) {
    return (
      <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-2 p-8 text-center">
        <AlertTriangle className="h-6 w-6 text-destructive" />
        <p className="text-sm font-medium">Tender could not be loaded</p>
        <p className="max-w-sm text-xs text-muted-foreground">
          {apiErrorMessage(detail.error)}
        </p>
        <Button variant="outline" size="sm" onClick={() => void detail.refetch()}>
          <RefreshCw />
          Retry
        </Button>
      </div>
    )
  }

  const { tender, document } = detail.data
  const matchData = match.data?.tender_id === tenderId ? match.data : null
  const matchResults = matchData?.matches ?? null
  const matchGroups =
    matchData === null
      ? null
      : matchData.match_groups !== undefined && matchData.match_groups.length > 0
        ? matchData.match_groups
        : Object.entries(matchData.matches).map(([position, matches]) => ({
            position_number: position,
            lot_number: null,
            tender_item_id: '',
            matches,
          }))
  const tenderItemsByPosition = new Map(
    tender.items.map((item) => [item.position_number, item] as const),
  )
  const tenderItemsById = new Map(tender.items.map((item) => [item.id, item] as const))
  const offerList = offers.data?.offers ?? []
  const canWriteOffers = hasRole('sales', 'admin')
  const canGenerateX84 = hasRole('sales', 'approver', 'admin')
  const canCreateOffer = canWriteOffers && tender.items.length > 0
  const canEditSourcing = hasRole('sales', 'admin')
  const warningSource = tender.metadata['pdf_warnings']
  const warnings: string[] = Array.isArray(warningSource)
    ? warningSource.filter((value): value is string => typeof value === 'string')
    : []

  return (
    <div className="flex-1 min-h-0 space-y-6 overflow-y-auto p-5">
      <div className="space-y-1">
        <h2 className="text-lg font-semibold">{tender.title}</h2>
        <p className="text-xs text-muted-foreground">
          {tender.tender_number} · {tender.client_name}
        </p>
      </div>
      <div
        role="group"
        aria-label="Tender readiness"
        className="flex flex-wrap items-center gap-1.5"
      >
        <Badge variant={tender.items.length > 0 ? 'secondary' : 'warning'}>
          {positionCountLabel(tender.items.length)}
        </Badge>
        <Badge
          variant={
            (tender.documents?.length ?? tender.document_count ?? 0) > 0 ? 'secondary' : 'warning'
          }
        >
          {documentCountLabel(tender.documents?.length ?? tender.document_count ?? 0)}
        </Badge>
        <Badge variant={tender.portal_url ? 'outline' : 'warning'}>
          {tender.portal_url ? 'Portal link' : 'No portal link'}
        </Badge>
        <Badge variant={tender.documents_url ? 'outline' : 'warning'}>
          {tender.documents_url ? 'Document URL' : 'No document URL'}
        </Badge>
      </div>
      <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <MetaItem label="Client">{tender.client_name}</MetaItem>
        <MetaItem label="Submission deadline">{formatDate(tender.submission_deadline)}</MetaItem>
        <MetaItem label="Procedure">{titleCase(tender.procedure)}</MetaItem>
        <MetaItem label="Source format">{sourceFormatLabel(tender.source_format)}</MetaItem>
        <MetaItem label="Owner">
          {isAdmin ? (
            <div className="mt-1 flex items-center gap-2">
              <Select
                value={tender.owner ?? '__unassigned__'}
                disabled={assignOwner.isPending}
                onValueChange={(value) => {
                  if (value !== '__unassigned__' && value !== (tender.owner ?? '')) {
                    assignOwner.mutate(value)
                  }
                }}
              >
                <SelectTrigger
                  aria-label="Tender owner"
                  className="h-8 w-full max-w-[220px] text-xs"
                >
                  <SelectValue placeholder="Unassigned" />
                </SelectTrigger>
                <SelectContent>
                  {tender.owner === null ? (
                    <SelectItem value="__unassigned__" disabled>
                      Unassigned
                    </SelectItem>
                  ) : null}
                  {(() => {
                    const active = (users.data?.users ?? []).filter((account) => account.is_active)
                    const options: { username: string; label: string }[] = active.map(
                      (account) => ({
                        username: account.username,
                        label:
                          account.roles.length > 0
                            ? `${account.username} (${account.roles.join(', ')})`
                            : account.username,
                      }),
                    )
                    if (
                      tender.owner !== null &&
                      !options.some((item) => item.username === tender.owner)
                    ) {
                      options.unshift({ username: tender.owner, label: tender.owner })
                    }
                    return options.map((option) => (
                      <SelectItem key={option.username} value={option.username}>
                        {option.label}
                      </SelectItem>
                    ))
                  })()}
                </SelectContent>
              </Select>
              {assignOwner.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" aria-hidden="true" />
              ) : null}
            </div>
          ) : (
            (tender.owner ?? 'Unassigned')
          )}
        </MetaItem>
        <MetaItem label="Currency">{tender.currency}</MetaItem>
        <MetaItem label="CPV codes">
          {tender.cpv_codes.length > 0 ? tender.cpv_codes.join(', ') : '—'}
        </MetaItem>
        <MetaItem label="Published">{formatDate(tender.publication_date)}</MetaItem>
        <MetaItem label="Positions">
          {positionCountLabel(tender.items.length)}
        </MetaItem>
        <MetaItem label="Documents">
          {documentCountLabel(tender.documents?.length ?? tender.document_count ?? 0)}
        </MetaItem>
      </dl>

      {tender.description !== null ? (
        <p className="text-sm text-muted-foreground">{tender.description}</p>
      ) : null}

      {warnings.length > 0 ? (
        <div className="flex gap-2 rounded-md border border-warning/30 bg-warning/5 p-3 text-xs text-warning">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <div>
            <div className="font-medium">Parser warnings</div>
            <ul className="mt-1 list-inside list-disc">
              {warnings.map((warning) => (
                <li key={warning}>{warning}</li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}

      <TenderImportantLinksAndDocuments
        tender={tender}
        canEdit={canEditSourcing}
        onChanged={() => void detail.refetch()}
      />

      <TenderTimelineCard tender={tender} />

      <TenderEmailThreads tenderId={tender.id} />

      <Separator />

      <Section
        title="Bid fit & eligibility"
        description="Deterministic fit score, hard blockers and soft risks."
      >
        <TenderQualificationPanel
          tender={tender}
          canEdit={canEditSourcing}
          onChanged={() => void detail.refetch()}
        />
      </Section>

      <Separator />

      <Section
        title="Source document"
        description="Original GAEB/PDF file stored in object storage."
      >
        {document.available ? (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-border bg-background p-3">
            <div className="flex min-w-0 items-center gap-2">
              <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
              <span className="truncate text-sm">{document.filename ?? 'Stored document'}</span>
            </div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={downloading}
              onClick={() => void handleDownload(document.filename)}
            >
              {downloading ? <Loader2 className="animate-spin" /> : <Download />}
              Download
            </Button>
          </div>
        ) : (
          <p className="rounded-md border border-dashed border-border p-3 text-sm text-muted-foreground">
            This tender has no stored source document (for example, it was imported through an API).
          </p>
        )}
      </Section>

      <Section
        title="Positions"
        description={`${tender.items.length} normalized line item(s) parsed from the tender.`}
      >
        {tender.items.length === 0 ? (
          <p className="text-sm text-muted-foreground">No positions were extracted.</p>
        ) : (
          <div className="rounded-md border border-border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Pos.</TableHead>
                  <TableHead>Description</TableHead>
                  <TableHead className="text-right">Quantity</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {tender.items.map((item) => {
                  const attributes = positionAttributes(item)
                  return (
                    <TableRow key={item.id}>
                      <TableCell className="align-top font-mono text-xs">
                        {item.position_number}
                      </TableCell>
                      <TableCell className="space-y-1">
                        <div className="font-medium">{item.short_text}</div>
                        {item.long_text !== null ? (
                          <div className="line-clamp-2 text-xs text-muted-foreground">
                            {item.long_text}
                          </div>
                        ) : null}
                        {attributes.length > 0 ? (
                          <div className="flex flex-wrap gap-1 pt-1">
                            {attributes.map((attribute) => (
                              <span
                                key={attribute}
                                className="rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground"
                              >
                                {attribute}
                              </span>
                            ))}
                          </div>
                        ) : null}
                      </TableCell>
                      <TableCell className="whitespace-nowrap text-right align-top">
                        {formatQuantity(item.quantity)} {unitLabel(item.unit)}
                      </TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          </div>
        )}
      </Section>

      <Section
        title="Supplier quotes"
        description="Sourcing responses with price, validity, delivery terms and line coverage."
      >
        <SupplierQuotePanel
          tender={tender}
          canEdit={canEditSourcing}
          onAddQuote={() => onAddQuote(tender)}
          onDispatchRfq={() => onDispatchRfq(tender)}
        />
      </Section>

      <Section
        title="Catalogue matching"
        description="Hybrid lexical + pgvector similarity against the article catalogue."
        action={
          canEditSourcing ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={match.isPending}
              onClick={() => match.mutate(tenderId)}
            >
              {match.isPending ? <Loader2 className="animate-spin" /> : <Sparkles />}
              Run match
            </Button>
          ) : undefined
        }
      >
        {match.isError ? (
          <p className="rounded-md border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
            {apiErrorMessage(match.error)}
          </p>
        ) : null}
        {matchResults === null ? (
          <p className="text-sm text-muted-foreground">
            Run the matcher to rank catalogue articles for every position.
          </p>
        ) : matchGroups === null || matchGroups.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No catalogue candidates passed the relevance threshold for this tender.
          </p>
        ) : (
          <div className="space-y-4">
            {matchGroups.map((group) => {
              const position = group.position_number
              const tenderItem =
                (group.tender_item_id ? tenderItemsById.get(group.tender_item_id) : undefined) ??
                tenderItemsByPosition.get(position)
              const groupKey = `${group.tender_item_id || position}:${group.lot_number ?? ''}`
              return (
                <div key={groupKey} className="space-y-2">
                  <div className="flex flex-wrap items-center gap-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                    <span>Position {position}</span>
                    {group.lot_number !== null && group.lot_number.length > 0 ? (
                      <Badge variant="secondary">Lot {group.lot_number}</Badge>
                    ) : null}
                  </div>
                  <div className="space-y-2">
                    {group.matches.map((candidate) => (
                      <div
                        key={`${candidate.catalog_article_id ?? candidate.supplier_id ?? ''}-${candidate.article_number}`}
                        className="rounded-md border border-border bg-background p-3"
                      >
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <div className="min-w-0">
                            <div className="font-mono text-xs text-muted-foreground">
                              {candidate.article_number}
                            </div>
                            <div className="text-sm font-medium">{candidate.description}</div>
                            {candidate.supplier_name ? (
                              <div className="text-xs text-muted-foreground">
                                {candidate.supplier_name}
                              </div>
                            ) : null}
                            {candidate.unit !== null ||
                            candidate.unit_price_net !== null ||
                            candidate.pack_size !== null ||
                            candidate.moq !== null ? (
                              <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                                {candidate.unit !== null ? (
                                  <span>Unit {unitLabel(candidate.unit)}</span>
                                ) : null}
                                {candidate.unit_price_net !== null ? (
                                  <span>
                                    Article price {formatCurrency(candidate.unit_price_net)}
                                  </span>
                                ) : null}
                                {candidate.pack_size !== null ? (
                                  <span>Pack {candidate.pack_size}</span>
                                ) : null}
                                {candidate.moq !== null ? (
                                  <span>MOQ {candidate.moq}</span>
                                ) : null}
                              </div>
                            ) : null}
                          </div>
                          <div className="flex flex-col items-end gap-1">
                            <span className="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-semibold text-primary">
                              {formatPercent(candidate.score)}
                            </span>
                            {canEditSourcing && tenderItem ? (
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                aria-label={`Use match for position ${position}`}
                                onClick={() =>
                                  onUseMatch(tender, {
                                    tenderItemId: tenderItem.id,
                                    supplierName: candidate.supplier_name,
                                    description: candidate.description,
                                    unitPriceNet: candidate.unit_price_net,
                                    packSize: candidate.pack_size,
                                    moq: candidate.moq,
                                    unit: candidate.unit,
                                  })
                                }
                              >
                                Use match
                              </Button>
                            ) : null}
                          </div>
                        </div>
                        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                          <span>Lexical {formatPercent(candidate.lexical_score)}</span>
                          <span>
                            Semantic{' '}
                            {candidate.semantic_score !== null
                              ? formatPercent(candidate.semantic_score)
                              : '—'}
                          </span>
                          {candidate.matched_attributes.length > 0 ? (
                            <span>Matched: {candidate.matched_attributes.join(', ')}</span>
                          ) : null}
                        </div>
                        {candidate.reasons.length > 0 ? (
                          <ul className="mt-2 list-inside list-disc text-xs text-muted-foreground">
                            {candidate.reasons.map((reason) => (
                              <li key={reason}>{reason}</li>
                            ))}
                          </ul>
                        ) : null}
                      </div>
                    ))}
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </Section>

      <Section
        title="Pricing & linked offers"
        description="Deterministic customer offers priced from this tender."
        action={
          canCreateOffer ? (
            <Button
              type="button"
              size="sm"
              disabled={offers.isLoading}
              onClick={() => onCreateOffer(tender)}
            >
              <Plus />
              Create offer
            </Button>
          ) : undefined
        }
      >
        {offers.isLoading ? (
          <Skeleton className="h-20 w-full" />
        ) : offers.isError ? (
          <p className="text-sm text-destructive">{apiErrorMessage(offers.error)}</p>
        ) : offerList.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No customer offers reference this tender yet. Create one through the pricing workflow.
          </p>
        ) : (
          <div className="space-y-2">
            {offerList.map((offer) => (
              <OfferPricing key={offer.id} offer={offer} canGenerateX84={canGenerateX84} />
            ))}
          </div>
        )}
        <div className="flex items-start gap-2 rounded-md bg-muted p-3 text-xs text-muted-foreground">
          <Truck className="mt-0.5 h-4 w-4 shrink-0" />
          <p>
            Freight and pallet costs are deterministic zero-margin surcharge lines in the pricing
            engine. The totals above include material cost, margin, surcharges and VAT.
          </p>
        </div>
      </Section>

      <Section title="Lifecycle">
        <dl className="grid gap-4 sm:grid-cols-2">
          <MetaItem label="Created">{formatDateTime(tender.created_at)}</MetaItem>
          <MetaItem label="Last updated">{formatDateTime(tender.updated_at)}</MetaItem>
          <MetaItem label="Tender number">{tender.tender_number}</MetaItem>
          <MetaItem label="Contact">
            {tender.client_contact_email ?? '—'}
          </MetaItem>
        </dl>
      </Section>

    </div>
  )
}

export function TenderDetailSheet({
  tenderId,
  onOpenChange,
  onCreateOffer,
  onAddQuote,
  onDispatchRfq,
  onUseMatch,
}: {
  tenderId: string | null
  onOpenChange: (open: boolean) => void
  onCreateOffer: (tender: Tender) => void
  onAddQuote: (tender: Tender) => void
  onDispatchRfq: (tender: Tender) => void
  onUseMatch: (tender: Tender, prefill: ManualSupplierQuotePrefill) => void
}) {
  return (
    <Sheet open={tenderId !== null} onOpenChange={onOpenChange}>
      <SheetContent>
        <SheetHeader>
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <Users className="h-3.5 w-3.5" />
            Tender detail
          </div>
          <SheetTitle>Tender workspace</SheetTitle>
          <SheetDescription>
            Metadata, source document, catalogue matches and linked pricing offers.
          </SheetDescription>
        </SheetHeader>
        {tenderId !== null ? (
          <TenderDetailBody
            tenderId={tenderId}
            onCreateOffer={onCreateOffer}
            onAddQuote={onAddQuote}
            onDispatchRfq={onDispatchRfq}
            onUseMatch={onUseMatch}
          />
        ) : null}
      </SheetContent>
    </Sheet>
  )
}
