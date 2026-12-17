import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowDownWideNarrow,
  ChevronLeft,
  ChevronRight,
  FileText,
  Loader2,
  Plus,
  RefreshCw,
  Search,
  ShieldX,
  Sparkles,
  Upload,
} from 'lucide-react'
import { useSearchParams } from 'react-router-dom'
import { toast } from 'sonner'

import { EmptyState } from '@/components/empty-state'
import { ExportMenu } from '@/components/export-menu'
import { PageHeader } from '@/components/page-header'
import { QualificationBadge } from '@/components/qualification-badge'
import { StatusBadge } from '@/components/status-badge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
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
import { CpvFilter } from '@/features/tenders/cpv-filter'
import { cpvApiParams, useCpvFilterState } from '@/features/tenders/use-cpv-filter-state'
import { CreateManualTenderDialog } from '@/features/tenders/create-manual-tender-dialog'
import { DispatchRfqDialog } from '@/features/tenders/dispatch-rfq-dialog'
import { ManualSupplierQuoteDialog } from '@/features/tenders/manual-supplier-quote-dialog'
import type { ManualSupplierQuotePrefill } from '@/features/tenders/manual-supplier-quote-dialog'
import { OfferCreationDialog } from '@/features/tenders/offer-creation-dialog'
import { TenderDetailSheet } from '@/features/tenders/tender-detail-sheet'
import { UploadTenderDialog } from '@/features/tenders/upload-tender-dialog'
import { apiErrorMessage } from '@/lib/api-error'
import { downloadExport } from '@/lib/export-download'
import type { ExportFormat } from '@/lib/export-download'
import {
  fetchCpvCategories,
  fetchTenders,
  qualifyTenderBatch,
  type TenderReadiness,
  type TenderRecommendation,
  type TenderSort,
} from '@/lib/tenders-api'
import { formatDate } from '@/lib/utils'
import { documentCountLabel, positionBadgeLabel } from '@/lib/tender-readiness'
import type { Tender, TenderStatus } from '@/types/domain'

const PAGE_SIZE = 10

const STATUS_OPTIONS: { value: TenderStatus | 'ALL'; label: string }[] = [
  { value: 'ALL', label: 'All statuses' },
  { value: 'DRAFT', label: 'Draft' },
  { value: 'PUBLISHED', label: 'Published' },
  { value: 'CLOSED', label: 'Closed' },
  { value: 'IN_EVALUATION', label: 'In evaluation' },
  { value: 'AWARDED', label: 'Awarded' },
  { value: 'CANCELLED', label: 'Cancelled' },
  { value: 'ARCHIVED', label: 'Archived' },
]

function isTenderStatus(value: string): value is TenderStatus {
  return STATUS_OPTIONS.some((option) => option.value === value && option.value !== 'ALL')
}

const RECOMMENDATION_OPTIONS: { value: TenderRecommendation | 'ALL'; label: string }[] = [
  { value: 'ALL', label: 'All' },
  { value: 'recommended', label: 'Recommended' },
  { value: 'consider', label: 'Consider' },
  { value: 'skip', label: 'Skip' },
  { value: 'needs_documents', label: 'Needs docs' },
  { value: 'unscored', label: 'Unscored' },
]

const READINESS_OPTIONS: { value: TenderReadiness | 'ALL'; label: string }[] = [
  { value: 'ALL', label: 'All readiness' },
  { value: 'ready', label: 'Ready' },
  { value: 'missing_documents', label: 'Missing docs' },
  { value: 'missing_positions', label: 'Missing positions' },
]

function isPastDeadline(value: string): boolean {
  const deadline = new Date(value)
  return !Number.isNaN(deadline.getTime()) && deadline.getTime() < Date.now()
}

function parseScoreFilter(value: string): number | undefined {
  const trimmed = value.trim()
  if (!/^\d+$/.test(trimmed)) {
    return undefined
  }
  const parsed = Number.parseInt(trimmed, 10)
  return parsed >= 1 && parsed <= 10 ? parsed : undefined
}

export function TendersPage() {
  const { hasRole } = useAuth()
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const [status, setStatus] = React.useState<TenderStatus | null>(null)
  const [recommendation, setRecommendation] = React.useState<TenderRecommendation | null>(null)
  const [readiness, setReadiness] = React.useState<TenderReadiness | null>(null)
  const [sortBy, setSortBy] = React.useState<TenderSort>('newest')
  const [hideHardBlockers, setHideHardBlockers] = React.useState(false)
  const [minScore, setMinScore] = React.useState('')
  const [maxScore, setMaxScore] = React.useState('')
  const [search, setSearch] = React.useState('')
  const [appliedSearch, setAppliedSearch] = React.useState('')
  const [page, setPage] = React.useState(0)
  const [selectedId, setSelectedId] = React.useState<string | null>(null)
  const [uploadOpen, setUploadOpen] = React.useState(false)
  const [manualOpen, setManualOpen] = React.useState(false)
  const [offerTender, setOfferTender] = React.useState<Tender | null>(null)
  const [quoteTender, setQuoteTender] = React.useState<Tender | null>(null)
  const [quotePrefill, setQuotePrefill] = React.useState<ManualSupplierQuotePrefill | null>(null)
  const [rfqTender, setRfqTender] = React.useState<Tender | null>(null)
  const canIntake = hasRole('sales', 'admin')

  const tenderParam = searchParams.get('tender')
  const activeTenderId = selectedId ?? (tenderParam && tenderParam.length > 0 ? tenderParam : null)

  const clearTenderSheet = (): void => {
    setSelectedId(null)
    if (searchParams.has('tender')) {
      const next = new URLSearchParams(searchParams)
      next.delete('tender')
      setSearchParams(next, { replace: true })
    }
  }

  const cpvRegistry = useQuery({
    queryKey: ['cpv-categories'],
    queryFn: fetchCpvCategories,
    staleTime: 60 * 60 * 1000,
  })
  const cpvCategories = React.useMemo(
    () => cpvRegistry.data?.categories ?? [],
    [cpvRegistry.data],
  )
  const cpvTotal = cpvRegistry.data?.total_codes ?? 0
  const cpv = useCpvFilterState(cpvCategories, () => setPage(0))
  const cpvReady = cpv.mode === 'all' || !cpvRegistry.isLoading

  const offset = page * PAGE_SIZE
  const minScoreValue = parseScoreFilter(minScore)
  const maxScoreValue = parseScoreFilter(maxScore)
  const tenders = useQuery({
    queryKey: [
      'tenders',
      {
        status,
        recommendation,
        readiness,
        minScore: minScoreValue,
        maxScore: maxScoreValue,
        sortBy,
        hideHardBlockers,
        search: appliedSearch,
        offset,
        cpv: cpv.filterKey,
      },
    ],
    queryFn: () =>
      fetchTenders({
        limit: PAGE_SIZE,
        offset,
        ...(status !== null ? { status } : {}),
        ...(appliedSearch !== '' ? { q: appliedSearch } : {}),
        ...(recommendation !== null ? { recommendation } : {}),
        ...(readiness !== null ? { readiness } : {}),
        ...(minScoreValue !== undefined ? { minScore: minScoreValue } : {}),
        ...(maxScoreValue !== undefined ? { maxScore: maxScoreValue } : {}),
        ...(hideHardBlockers ? { hideHardBlockers: true } : {}),
        ...(sortBy !== 'newest' ? { sortBy } : {}),
        ...(cpv.filter !== undefined ? { cpv: cpv.filter } : {}),
      }),
    enabled: cpvReady,
  })

  const qualifyBatch = useMutation({
    mutationFn: () => qualifyTenderBatch({ force: false }),
    onSuccess: async (result) => {
      const failed = result.errors.length
      const description = [
        `${result.evaluated.toLocaleString('de-DE')} evaluated`,
        `${result.created.toLocaleString('de-DE')} new`,
        `${result.updated.toLocaleString('de-DE')} updated`,
        ...(result.skipped > 0
          ? [`${result.skipped.toLocaleString('de-DE')} already current`]
          : []),
        ...(failed > 0 ? [`${failed.toLocaleString('de-DE')} failed`] : []),
      ].join(' · ')
      if (failed > 0) {
        toast.warning('Unscored tenders qualified with errors', { description })
      } else {
        toast.success('Unscored tenders qualified', { description })
      }
      // Show the new ranking immediately: clear the bid-fit filter and sort by
      // the freshly computed fit score.
      setRecommendation(null)
      setSortBy('fit_score_desc')
      setPage(0)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['tenders'] }),
        queryClient.invalidateQueries({ queryKey: ['tender'] }),
        queryClient.invalidateQueries({ queryKey: ['company-profile'] }),
      ])
    },
    onError: (error) => {
      toast.error('Could not qualify tenders', { description: apiErrorMessage(error) })
    },
  })

  const total = tenders.data?.count ?? 0
  const rows = tenders.data?.tenders ?? []
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const rangeStart = total === 0 ? 0 : offset + 1
  const rangeEnd = offset + rows.length

  const handleStatusChange = (value: string): void => {
    setStatus(isTenderStatus(value) ? value : null)
    setPage(0)
  }

  const handleRecommendationChange = (value: TenderRecommendation | 'ALL'): void => {
    setRecommendation(value === 'ALL' ? null : value)
    setPage(0)
  }

  const handleReadinessChange = (value: TenderReadiness | 'ALL'): void => {
    setReadiness(value === 'ALL' ? null : value)
    setPage(0)
  }

  const handleExport = (format: ExportFormat): Promise<void> =>
    downloadExport(
      '/tenders/export',
      {
        status: status ?? undefined,
        q: appliedSearch !== '' ? appliedSearch : undefined,
        recommendation: recommendation ?? undefined,
        readiness: readiness ?? undefined,
        min_score: minScoreValue,
        max_score: maxScoreValue,
        hide_hard_blockers: hideHardBlockers ? true : undefined,
        sort_by: sortBy !== 'newest' ? sortBy : undefined,
        ...cpvApiParams(cpv.filter, false),
      },
      format,
      'yasmina-tenders',
    )

  const handleRefresh = async (): Promise<void> => {
    const result = await tenders.refetch()
    if (result.isError) {
      toast.error('Could not refresh tenders', {
        description: apiErrorMessage(result.error),
      })
      return
    }
    toast.success('Tenders refreshed', {
      description: `${(result.data?.count ?? 0).toLocaleString('de-DE')} tender(s) visible`,
    })
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Tenders & pipeline"
        description="Discovered and published tenders, their deadlines, CPV codes and attached documents."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <ExportMenu onExport={handleExport} />
            {canIntake ? (
              <>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={qualifyBatch.isPending}
                  aria-busy={qualifyBatch.isPending}
                  title="Score every stale or unscored tender against the Company Profile and rank by best fit"
                  onClick={() => qualifyBatch.mutate()}
                >
                  {qualifyBatch.isPending ? (
                    <Loader2 className="motion-safe:animate-spin" />
                  ) : (
                    <Sparkles />
                  )}
                  {qualifyBatch.isPending ? 'Qualifying…' : 'Qualify unscored'}
                </Button>
                <Button type="button" size="sm" variant="outline" onClick={() => setManualOpen(true)}>
                  <Plus />
                  New Manual Tender / Inquiry
                </Button>
                <Button type="button" size="sm" onClick={() => setUploadOpen(true)}>
                  <Upload />
                  Upload tender
                </Button>
              </>
            ) : null}
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={tenders.isFetching}
              aria-busy={tenders.isFetching}
              onClick={() => void handleRefresh()}
            >
              {tenders.isFetching ? <Loader2 className="motion-safe:animate-spin" /> : <RefreshCw />}
              {tenders.isFetching ? 'Refreshing…' : 'Refresh'}
            </Button>
          </div>
        }
      />

      <CpvFilter
        categories={cpvCategories}
        totalCodes={cpvTotal}
        selectedBases={cpv.selectedBases}
        isLoading={cpvRegistry.isLoading}
        error={cpvRegistry.isError ? apiErrorMessage(cpvRegistry.error) : null}
        onToggleAll={cpv.toggleAll}
        onToggleCategory={cpv.toggleCategory}
        onToggleCode={cpv.toggleCode}
        onClear={cpv.clear}
      />

      <div className="space-y-3">
        <div
          role="group"
          aria-label="Filter tenders by bid fit"
          className="flex gap-1.5 overflow-x-auto pb-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        >
          {RECOMMENDATION_OPTIONS.map((option) => {
            const selected =
              option.value === 'ALL' ? recommendation === null : recommendation === option.value
            return (
              <button
                key={option.value}
                type="button"
                aria-pressed={selected}
                className={
                  selected
                    ? 'shrink-0 rounded-full border border-primary bg-primary/10 px-3 py-1.5 text-xs font-semibold text-primary'
                    : 'shrink-0 rounded-full border border-border bg-background px-3 py-1.5 text-xs font-medium text-muted-foreground hover:bg-accent hover:text-foreground'
                }
                onClick={() => handleRecommendationChange(option.value)}
              >
                {option.label}
              </button>
            )
          })}
        </div>
        <div
          role="group"
          aria-label="Filter tenders by readiness"
          className="flex gap-1.5 overflow-x-auto pb-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        >
          {READINESS_OPTIONS.map((option) => {
            const selected =
              option.value === 'ALL' ? readiness === null : readiness === option.value
            return (
              <button
                key={option.value}
                type="button"
                aria-pressed={selected}
                className={
                  selected
                    ? 'shrink-0 rounded-full border border-primary bg-primary/10 px-3 py-1.5 text-xs font-semibold text-primary'
                    : 'shrink-0 rounded-full border border-border bg-background px-3 py-1.5 text-xs font-medium text-muted-foreground hover:bg-accent hover:text-foreground'
                }
                onClick={() => handleReadinessChange(option.value)}
              >
                {option.label}
              </button>
            )
          })}
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <form
              role="search"
              className="flex items-center gap-2"
              onSubmit={(event) => {
                event.preventDefault()
                setAppliedSearch(search.trim())
                setPage(0)
              }}
            >
              <label htmlFor="tender-search" className="sr-only">
                Search tenders
              </label>
              <Input
                id="tender-search"
                value={search}
                placeholder="Search number, title or client"
                className="w-64"
                onChange={(event) => setSearch(event.target.value)}
              />
              <Button type="submit" variant="outline" size="sm">
                <Search />
                Search
              </Button>
            </form>
            <label htmlFor="tender-status" className="text-sm text-muted-foreground">
              Status
            </label>
            <Select
              value={status ?? 'ALL'}
              onValueChange={handleStatusChange}
            >
              <SelectTrigger id="tender-status" className="w-44">
                <SelectValue placeholder="All statuses" />
              </SelectTrigger>
              <SelectContent>
                {STATUS_OPTIONS.map((option) => (
                  <SelectItem key={option.value} value={option.value}>
                    {option.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <div className="flex items-center gap-1.5">
              <label htmlFor="tender-min-score" className="text-xs text-muted-foreground">
                Min score
              </label>
              <Input
                id="tender-min-score"
                type="number"
                min={1}
                max={10}
                step={1}
                inputMode="numeric"
                value={minScore}
                onChange={(event) => {
                  setMinScore(event.target.value)
                  setPage(0)
                }}
                className="h-8 w-20"
              />
            </div>
            <div className="flex items-center gap-1.5">
              <label htmlFor="tender-max-score" className="text-xs text-muted-foreground">
                Max score
              </label>
              <Input
                id="tender-max-score"
                type="number"
                min={1}
                max={10}
                step={1}
                inputMode="numeric"
                value={maxScore}
                onChange={(event) => {
                  setMaxScore(event.target.value)
                  setPage(0)
                }}
                className="h-8 w-20"
              />
            </div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              aria-pressed={hideHardBlockers}
              title="Hide tenders with hard exclusion criteria"
              onClick={() => {
                setHideHardBlockers((current) => !current)
                setPage(0)
              }}
            >
              <ShieldX />
              Hide hard blockers
            </Button>
            <Button
              type="button"
              variant={sortBy === 'fit_score_desc' ? 'secondary' : 'outline'}
              size="sm"
              aria-pressed={sortBy === 'fit_score_desc'}
              title="Sort by bid fit score, highest first"
              onClick={() => {
                setSortBy((current) =>
                  current === 'fit_score_desc' ? 'newest' : 'fit_score_desc',
                )
                setPage(0)
              }}
            >
              <ArrowDownWideNarrow />
              Best fit first
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">
            {total.toLocaleString('de-DE')} tender(s) visible to your role
          </p>
        </div>
      </div>

      {tenders.isLoading ? (
        <Card>
          <CardContent className="space-y-3 p-5">
            {Array.from({ length: 5 }, (_, index) => (
              <Skeleton key={index} className="h-10 w-full" />
            ))}
          </CardContent>
        </Card>
      ) : tenders.isError ? (
        <Card>
          <CardContent className="flex flex-col items-center gap-3 p-10 text-center">
            <AlertTriangle className="h-6 w-6 text-destructive" />
            <div>
              <p className="text-sm font-medium">Could not load tenders</p>
              <p className="text-xs text-muted-foreground">{apiErrorMessage(tenders.error)}</p>
            </div>
            <Button variant="outline" size="sm" onClick={() => void tenders.refetch()}>
              <RefreshCw />
              Retry
            </Button>
          </CardContent>
        </Card>
      ) : rows.length === 0 ? (
        <EmptyState
          icon={FileText}
          title="No tenders found"
          description={
            status === null && recommendation === null && readiness === null && cpv.mode === 'all'
              ? 'No tenders have been ingested yet. Upload a GAEB or PDF tender to populate the board.'
              : 'No tenders match the selected status, bid-fit, readiness and CPV filters.'
          }
          hint="Use the bid-fit or readiness pills to narrow the board, run Qualify unscored, or open a tender and evaluate its bid fit."
        />
      ) : (
        <Card>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Tender</TableHead>
                <TableHead>Client</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Bid fit</TableHead>
                <TableHead>Readiness</TableHead>
                <TableHead>Deadline</TableHead>
                <TableHead>Positions</TableHead>
                <TableHead>Owner</TableHead>
                <TableHead className="text-right">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((tender) => {
                const documentCount = tender.document_count ?? tender.documents?.length ?? 0
                const hasPortal = Boolean(tender.portal_url)
                const hasDocumentUrl = Boolean(tender.documents_url)
                return (
                  <TableRow
                    key={tender.id}
                    className="cursor-pointer"
                    onClick={() => setSelectedId(tender.id)}
                  >
                    <TableCell>
                      <div className="font-mono text-xs text-muted-foreground">
                        {tender.tender_number}
                      </div>
                      <div className="max-w-80 truncate font-medium">{tender.title}</div>
                    </TableCell>
                    <TableCell className="max-w-48 truncate">{tender.client_name}</TableCell>
                    <TableCell>
                      <StatusBadge status={tender.status} />
                    </TableCell>
                    <TableCell>
                      <QualificationBadge qualification={tender.qualification} />
                    </TableCell>
                    <TableCell>
                      <div className="flex min-w-[9.5rem] flex-col items-start gap-1">
                        <Badge variant={documentCount > 0 ? 'secondary' : 'warning'}>
                          {documentCountLabel(documentCount)}
                        </Badge>
                        <div className="flex flex-wrap gap-1">
                          <Badge
                            variant={hasPortal ? 'outline' : 'warning'}
                            className="text-[10px]"
                          >
                            {hasPortal ? 'Portal link' : 'No portal link'}
                          </Badge>
                          <Badge
                            variant={hasDocumentUrl ? 'outline' : 'warning'}
                            className="text-[10px]"
                          >
                            {hasDocumentUrl ? 'Doc URL' : 'No document URL'}
                          </Badge>
                        </div>
                      </div>
                    </TableCell>
                    <TableCell className="whitespace-nowrap">
                      <div>{formatDate(tender.submission_deadline)}</div>
                      {isPastDeadline(tender.submission_deadline) ? (
                        <div className="text-[11px] font-medium text-destructive">
                          Deadline passed
                        </div>
                      ) : null}
                    </TableCell>
                    <TableCell>
                      <Badge variant={tender.items.length > 0 ? 'secondary' : 'warning'}>
                        {positionBadgeLabel(tender.items.length)}
                      </Badge>
                    </TableCell>
                    <TableCell className="max-w-32 truncate text-sm text-muted-foreground">
                      {tender.owner ?? '—'}
                    </TableCell>
                    <TableCell className="text-right">
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={(event) => {
                          event.stopPropagation()
                          setSelectedId(tender.id)
                        }}
                      >
                        Open
                      </Button>
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        </Card>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-xs text-muted-foreground">
          {total === 0 ? 'No results' : `Showing ${rangeStart}–${rangeEnd} of ${total}`}
        </p>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={page === 0 || tenders.isFetching}
            onClick={() => setPage((current) => Math.max(0, current - 1))}
          >
            <ChevronLeft />
            Previous
          </Button>
          <span className="text-xs text-muted-foreground">
            Page {page + 1} of {pageCount}
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={page + 1 >= pageCount || tenders.isFetching}
            onClick={() => setPage((current) => current + 1)}
          >
            Next
            <ChevronRight />
          </Button>
        </div>
      </div>

      <TenderDetailSheet
        tenderId={activeTenderId}
        onOpenChange={(open) => {
          if (!open) {
            clearTenderSheet()
          }
        }}
        onCreateOffer={(tender) => {
          clearTenderSheet()
          setOfferTender(tender)
        }}
        onAddQuote={(tender) => {
          clearTenderSheet()
          setQuotePrefill(null)
          setQuoteTender(tender)
        }}
        onUseMatch={(tender, prefill) => {
          clearTenderSheet()
          setQuotePrefill(prefill)
          setQuoteTender(tender)
        }}
        onDispatchRfq={(tender) => {
          clearTenderSheet()
          setRfqTender(tender)
        }}
      />

      {offerTender !== null ? (
        <OfferCreationDialog tender={offerTender} onClose={() => setOfferTender(null)} />
      ) : null}

      {quoteTender !== null ? (
        <ManualSupplierQuoteDialog
          tender={quoteTender}
          prefill={quotePrefill}
          onClose={() => {
            const tenderId = quoteTender.id
            setQuoteTender(null)
            setQuotePrefill(null)
            setSelectedId(tenderId)
          }}
        />
      ) : null}

      {rfqTender !== null ? (
        <DispatchRfqDialog
          tender={rfqTender}
          onClose={() => {
            const tenderId = rfqTender.id
            setRfqTender(null)
            setSelectedId(tenderId)
          }}
        />
      ) : null}

      {uploadOpen ? (
        <UploadTenderDialog
          onClose={() => setUploadOpen(false)}
          onOpenTender={(tenderId) => {
            setUploadOpen(false)
            setSelectedId(tenderId)
            setPage(0)
            void tenders.refetch()
          }}
        />
      ) : null}

      {manualOpen ? (
        <CreateManualTenderDialog
          open
          onOpenChange={setManualOpen}
          onCreated={({ tenderId }) => {
            setSelectedId(tenderId)
            setPage(0)
            void tenders.refetch()
          }}
        />
      ) : null}
    </div>
  )
}

