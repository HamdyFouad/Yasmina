import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Award,
  Building2,
  DownloadCloud,
  ExternalLink,
  Loader2,
  Mail,
  RefreshCw,
  Search,
  Trophy,
  Users,
} from 'lucide-react'
import { toast } from 'sonner'

import { EmptyState } from '@/components/empty-state'
import { ExportMenu } from '@/components/export-menu'
import { PageHeader } from '@/components/page-header'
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
import { Skeleton } from '@/components/ui/skeleton'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { OutreachDraftDialog } from '@/features/market-intelligence/outreach-draft-dialog'
import { WinnerDrawer } from '@/features/market-intelligence/winner-drawer'
import { useAuth } from '@/features/auth/auth-context'
import { CpvFilter } from '@/features/tenders/cpv-filter'
import { cpvApiParams, useCpvFilterState } from '@/features/tenders/use-cpv-filter-state'
import {
  fetchAwardYears,
  fetchAwards,
  fetchMarketAnalytics,
  fetchWinners,
  generateOutreachDraft,
  promoteWinner,
  syncAwards,
} from '@/lib/market-intelligence-api'
import { apiErrorMessage } from '@/lib/api-error'
import { downloadExport } from '@/lib/export-download'
import { fetchCpvCategories } from '@/lib/tenders-api'
import { formatCurrency, formatDate } from '@/lib/utils'
import type {
  AwardSort,
  MarketAward,
  MarketFilters,
  MarketView,
  MarketWinner,
  OutreachDraft,
  WinnerSizeTier,
  WinnerSort,
} from '@/types/market-intelligence'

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
]

const SIZE_LABELS: Record<WinnerSizeTier, string> = {
  small: 'Small',
  medium: 'Medium',
  large: 'Large',
}

const PAGE_SIZE = 25

function sizeBadgeVariant(tier: WinnerSizeTier): 'outline' | 'secondary' | 'success' {
  if (tier === 'large') return 'success'
  if (tier === 'medium') return 'secondary'
  return 'outline'
}

function formatVolume(value: string | null, currency = 'EUR'): string {
  return formatCurrency(value ?? '0.00', currency)
}

function stateSummary(winner: MarketWinner): string {
  if (winner.bundesland_breakdown.length === 0) return '—'
  return winner.bundesland_breakdown
    .slice(0, 3)
    .map((item) => `${item.bundesland} (${item.share_pct}%)`)
    .join(', ')
}

function activeYears(winner: MarketWinner): string {
  const years = winner.yearly_breakdown
    .filter((item) => item.wins_count > 0)
    .map((item) => item.year)
  return years.length > 0 ? years.join(', ') : '—'
}

function WinShareBar({ value }: { value: number }) {
  return (
    <div className="flex items-center gap-2">
      <div
        className="h-2 w-24 overflow-hidden rounded-full bg-muted"
        role="progressbar"
        aria-label="Win share"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={value}
      >
        <div className="h-full rounded-full bg-primary" style={{ width: `${Math.min(value, 100)}%` }} />
      </div>
      <span className="text-xs tabular-nums">{value}%</span>
    </div>
  )
}

function KpiCard({
  label,
  value,
  detail,
  icon: Icon,
}: {
  label: string
  value: string
  detail: React.ReactNode
  icon: typeof Trophy
}) {
  return (
    <Card>
      <CardContent className="space-y-1 p-4">
        <div className="flex items-center justify-between">
          <p className="text-[11px] uppercase tracking-wide text-muted-foreground">{label}</p>
          <Icon className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
        </div>
        <p className="text-2xl font-semibold tabular-nums">{value}</p>
        <div className="text-xs text-muted-foreground">{detail}</div>
      </CardContent>
    </Card>
  )
}

export function MarketIntelligencePage() {
  const { hasRole } = useAuth()
  const canWrite = hasRole('admin', 'sales')
  const canPromote = hasRole('admin')
  const queryClient = useQueryClient()
  const [view, setView] = React.useState<MarketView>('winners')
  const [year, setYear] = React.useState<number | undefined>(undefined)
  const [bundesland, setBundesland] = React.useState<string>('')
  const [sizeTier, setSizeTier] = React.useState<WinnerSizeTier | undefined>(undefined)
  const [searchInput, setSearchInput] = React.useState('')
  const [search, setSearch] = React.useState('')
  const [winnerSort, setWinnerSort] = React.useState<WinnerSort>('wins_count')
  const [awardSort, setAwardSort] = React.useState<AwardSort>('award_date')
  const [page, setPage] = React.useState(0)
  const [syncYear, setSyncYear] = React.useState('')
  const [syncKeyword, setSyncKeyword] = React.useState('')
  const [selectedWinner, setSelectedWinner] = React.useState<MarketWinner | null>(null)
  const [draft, setDraft] = React.useState<{ awardId: string; initial: OutreachDraft } | null>(null)

  const cpvRegistry = useQuery({
    queryKey: ['cpv-categories'],
    queryFn: fetchCpvCategories,
    staleTime: 60 * 60 * 1000,
  })
  const cpvCategories = React.useMemo(
    () => cpvRegistry.data?.categories ?? [],
    [cpvRegistry.data],
  )
  const cpv = useCpvFilterState(cpvCategories, () => setPage(0))
  const cpvReady = cpv.mode === 'all' || !cpvRegistry.isLoading
  const cpvParams = cpvApiParams(cpv.filter, false)

  const filters: MarketFilters = {
    ...(year !== undefined ? { year } : {}),
    ...(bundesland !== '' ? { bundesland } : {}),
    ...(sizeTier !== undefined ? { size_tier: sizeTier } : {}),
    ...(search !== '' ? { search } : {}),
    ...cpvParams,
  }
  const offset = page * PAGE_SIZE

  const years = useQuery({ queryKey: ['market-years'], queryFn: fetchAwardYears })
  const analytics = useQuery({
    queryKey: ['market-analytics', filters],
    queryFn: () => fetchMarketAnalytics(filters),
    enabled: cpvReady,
  })
  const winners = useQuery({
    queryKey: ['market-winners', filters, winnerSort, offset],
    queryFn: () =>
      fetchWinners({
        ...filters,
        sort_by: winnerSort,
        sort_dir: winnerSort === 'winner_name' ? 'asc' : 'desc',
        limit: PAGE_SIZE,
        offset,
      }),
    enabled: cpvReady,
  })
  const awards = useQuery({
    queryKey: ['market-awards', filters, awardSort, offset, view],
    queryFn: () =>
      fetchAwards({
        ...filters,
        sort_by: awardSort,
        sort_dir: awardSort === 'winner_name' ? 'asc' : 'desc',
        limit: PAGE_SIZE,
        offset,
      }),
    enabled: view === 'awards' && cpvReady,
  })

  const invalidate = (): void => {
    void queryClient.invalidateQueries({ queryKey: ['market-years'] })
    void queryClient.invalidateQueries({ queryKey: ['market-analytics'] })
    void queryClient.invalidateQueries({ queryKey: ['market-winners'] })
    void queryClient.invalidateQueries({ queryKey: ['market-awards'] })
  }

  const sync = useMutation({
    mutationFn: (input: {
      year?: number
      keyword?: string
      cpv_categories?: string[]
      cpv_codes?: string[]
      select_all?: boolean
    }) => syncAwards(input),
    onSuccess: (result) => {
      const description = `${result.fetched} fetched, ${result.inserted} new, ${result.updated} updated.`
      if (result.errors.length > 0) {
        toast.error('Award sync completed with errors', {
          description: `${description} ${result.errors.slice(0, 2).join(' · ')}`,
        })
      } else if (result.fetched === 0) {
        toast.warning('No award notices returned', {
          description:
            result.warnings?.[0] ??
            'TED returned no award notices for the selected filters. Check the API logs for the query diagnostics.',
        })
      } else if (result.warnings && result.warnings.length > 0) {
        toast.warning('Award notices synced with warnings', {
          description: `${description} ${result.warnings[0]}`,
        })
      } else {
        toast.success('Award notices synced', { description })
      }
      invalidate()
    },
    onError: (error) => {
      toast.error('Award sync failed', { description: apiErrorMessage(error) })
    },
  })

  const promote = useMutation({
    mutationFn: (awardId: string) => promoteWinner(awardId, 'subcontracting_partner'),
    onSuccess: (result, awardId) => {
      toast.success(
        result.created ? 'Winner promoted to supplier directory' : 'Winner linked to existing supplier',
        {
          description: `${result.supplier.name} · ${result.linked_awards} awarded tender(s) linked.`,
        },
      )
      setSelectedWinner((current) => {
        if (current === null) {
          return null
        }
        const matchesAward = current.latest_award_id === awardId
        const matchesWinner =
          result.winner_normalized_key !== undefined &&
          current.winner_normalized_key === result.winner_normalized_key
        return matchesAward || matchesWinner
          ? { ...current, linked_supplier_id: result.supplier.id }
          : current
      })
      void queryClient.invalidateQueries({ queryKey: ['master-data'] })
      void queryClient.invalidateQueries({ queryKey: ['market-winner-awards'] })
      invalidate()
    },
    onError: (error) => {
      toast.error('Promotion failed', { description: apiErrorMessage(error) })
    },
  })

  const openDraft = async (awardId: string): Promise<void> => {
    try {
      const generated = await generateOutreachDraft(awardId, 'de')
      setDraft({ awardId, initial: generated })
    } catch (error) {
      toast.error('Draft generation failed', { description: apiErrorMessage(error) })
    }
  }

  const openAwardWinner = async (award: MarketAward): Promise<void> => {
    const inCurrentPage = winners.data?.winners.find(
      (item) => item.winner_normalized_key === award.winner_normalized_key,
    )
    if (inCurrentPage !== undefined) {
      setSelectedWinner(inCurrentPage)
      return
    }
    try {
      const result = await fetchWinners({
        search: award.winner_name,
        limit: PAGE_SIZE,
        offset: 0,
      })
      const matched =
        result.winners.find(
          (item) => item.winner_normalized_key === award.winner_normalized_key,
        ) ??
        result.winners.find(
          (item) => item.winner_name.trim().toLowerCase() === award.winner_name.trim().toLowerCase(),
        )
      if (matched === undefined) {
        toast.error('Winner profile not found', { description: award.winner_name })
        return
      }
      setSelectedWinner(matched)
    } catch (error) {
      toast.error('Could not load winner profile', { description: apiErrorMessage(error) })
    }
  }

  const syncCpvInput = (): {
    cpv_categories?: string[]
    cpv_codes?: string[]
    select_all?: boolean
  } => {
    if (cpv.mode === 'all') {
      return { select_all: true }
    }
    if (cpv.filter === undefined) {
      return {}
    }
    return {
      select_all: false,
      ...(cpv.filter.categories !== undefined && cpv.filter.categories.length > 0
        ? { cpv_categories: cpv.filter.categories }
        : {}),
      ...(cpv.filter.codes !== undefined && cpv.filter.codes.length > 0
        ? { cpv_codes: cpv.filter.codes }
        : {}),
    }
  }

  const resetFilters = (): void => {
    setYear(undefined)
    setBundesland('')
    setSizeTier(undefined)
    setSearchInput('')
    setSearch('')
    setPage(0)
    cpv.clear()
  }

  const handleExport = (format: 'xlsx' | 'pdf'): Promise<void> =>
    downloadExport(
      '/market-intelligence/export',
      { ...filters, scope: view },
      format,
      `yasmina-market-${view}`,
    )

  const totalWinners = winners.data?.count ?? 0
  const totalAwards = awards.data?.count ?? 0
  const activeCount = view === 'winners' ? totalWinners : totalAwards
  const pageCount = Math.max(1, Math.ceil(activeCount / PAGE_SIZE))
  const analyticsSummary = analytics.data?.summary
  const topWinner = analyticsSummary?.top_winner ?? null
  const syncYearValue = syncYear.trim()
  const syncYearInvalid =
    syncYearValue !== '' &&
    (!/^\d{4}$/.test(syncYearValue) ||
      Number(syncYearValue) < 2000 ||
      Number(syncYearValue) > 2100)

  return (
    <div className="space-y-6">
      <PageHeader
        title="Market Winners"
        description="Official German contract-award notices, winner market share by Bundesland and size, and partnership outreach drafts."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <ExportMenu onExport={handleExport} />
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={analytics.isFetching || winners.isFetching}
              onClick={() => {
                void analytics.refetch()
                void winners.refetch()
                void awards.refetch()
              }}
            >
              {analytics.isFetching ? <Loader2 className="animate-spin" /> : <RefreshCw />}
              Refresh
            </Button>
          </div>
        }
      />

      <CpvFilter
        title="CPV award categories"
        description="Filter awarded contracts, winners, KPIs and exports by product family or individual CPV code."
        categories={cpvCategories}
        totalCodes={cpvRegistry.data?.total_codes ?? 0}
        selectedBases={cpv.selectedBases}
        isLoading={cpvRegistry.isLoading}
        error={cpvRegistry.isError ? apiErrorMessage(cpvRegistry.error) : null}
        onToggleAll={cpv.toggleAll}
        onToggleCategory={cpv.toggleCategory}
        onToggleCode={cpv.toggleCode}
        onClear={cpv.clear}
      />

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard
          label="Total awarded tenders"
          value={(analyticsSummary?.total_awarded_tenders ?? 0).toLocaleString('de-DE')}
          detail="In the active filter scope"
          icon={Award}
        />
        <KpiCard
          label="Unique winners"
          value={(analyticsSummary?.unique_winners ?? 0).toLocaleString('de-DE')}
          detail="Distinct companies"
          icon={Users}
        />
        <KpiCard
          label="Total awarded volume"
          value={formatCurrency(analyticsSummary?.total_awarded_value_net ?? '0.00', 'EUR')}
          detail="Disclosed net contract values"
          icon={DownloadCloud}
        />
        <KpiCard
          label={bundesland !== '' ? `Top winner in ${bundesland}` : 'Top winner in filter'}
          value={topWinner?.winner_name ?? '—'}
          detail={
            topWinner
              ? `${topWinner.wins_count} wins · ${topWinner.win_share_count_pct}% share · ${SIZE_LABELS[topWinner.estimated_size_tier]}`
              : 'No awards in this scope'
          }
          icon={Trophy}
        />
      </div>

      {analytics.data && analytics.data.bundesland_distribution.length > 0 ? (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Bundesland distribution</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2">
            {analytics.data.bundesland_distribution.slice(0, 6).map((item) => {
              const max = analytics.data.bundesland_distribution[0]?.count ?? 1
              return (
                <div key={item.bundesland} className="flex items-center gap-3 text-xs">
                  <span className="w-40 shrink-0 truncate">{item.bundesland}</span>
                  <div className="h-2 flex-1 overflow-hidden rounded-full bg-muted">
                    <div
                      className="h-full rounded-full bg-primary"
                      style={{ width: `${Math.round((item.count / Math.max(max, 1)) * 100)}%` }}
                    />
                  </div>
                  <span className="w-24 shrink-0 text-right tabular-nums text-muted-foreground">
                    {item.count} · {item.share_pct}%
                  </span>
                </div>
              )
            })}
          </CardContent>
        </Card>
      ) : null}

      <Card>
        <CardContent className="space-y-4 p-4">
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
            <div className="space-y-1">
              <Label htmlFor="market-year">Year</Label>
              <Select
                value={year === undefined ? 'all' : String(year)}
                onValueChange={(value) => {
                  setYear(value === 'all' ? undefined : Number(value))
                  setPage(0)
                }}
              >
                <SelectTrigger id="market-year">
                  <SelectValue placeholder="All stored years" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All stored years</SelectItem>
                  {(years.data ?? [2026, 2025, 2024, 2023, 2022]).map((value) => (
                    <SelectItem key={value} value={String(value)}>
                      {value}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="space-y-1">
              <Label htmlFor="market-bundesland">Bundesland</Label>
              <Select
                value={bundesland === '' ? 'all' : bundesland}
                onValueChange={(value) => {
                  setBundesland(value === 'all' ? '' : value)
                  setPage(0)
                }}
              >
                <SelectTrigger id="market-bundesland">
                  <SelectValue placeholder="All Bundesländer" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All Bundesländer</SelectItem>
                  {BUNDESLAENDER.map((state) => (
                    <SelectItem key={state} value={state}>
                      {state}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="space-y-1">
              <Label htmlFor="market-size">Company size tier</Label>
              <Select
                value={sizeTier ?? 'all'}
                onValueChange={(value) => {
                  setSizeTier(value === 'all' ? undefined : (value as WinnerSizeTier))
                  setPage(0)
                }}
              >
                <SelectTrigger id="market-size">
                  <SelectValue placeholder="All sizes" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All sizes</SelectItem>
                  <SelectItem value="small">Small</SelectItem>
                  <SelectItem value="medium">Medium</SelectItem>
                  <SelectItem value="large">Large</SelectItem>
                </SelectContent>
              </Select>
            </div>

            <div className="space-y-1">
              <Label htmlFor="market-sort">Sort by</Label>
              {view === 'winners' ? (
                <Select
                  value={winnerSort}
                  onValueChange={(value) => {
                    setWinnerSort(value as WinnerSort)
                    setPage(0)
                  }}
                >
                  <SelectTrigger id="market-sort">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="wins_count">Wins count</SelectItem>
                    <SelectItem value="win_share_count_pct">Market share %</SelectItem>
                    <SelectItem value="total_awarded_value_net">Contract value</SelectItem>
                    <SelectItem value="latest_award_date">Latest award</SelectItem>
                    <SelectItem value="winner_name">Winner name</SelectItem>
                  </SelectContent>
                </Select>
              ) : (
                <Select
                  value={awardSort}
                  onValueChange={(value) => {
                    setAwardSort(value as AwardSort)
                    setPage(0)
                  }}
                >
                  <SelectTrigger id="market-sort">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="award_date">Award date</SelectItem>
                    <SelectItem value="awarded_value_net">Awarded value</SelectItem>
                    <SelectItem value="winner_name">Winner name</SelectItem>
                    <SelectItem value="winner_bundesland">Bundesland</SelectItem>
                    <SelectItem value="title">Tender title</SelectItem>
                  </SelectContent>
                </Select>
              )}
            </div>
          </div>

          <form
            className="flex flex-wrap items-end gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              setSearch(searchInput.trim())
              setPage(0)
            }}
          >
            <div className="min-w-56 flex-1 space-y-1">
              <Label htmlFor="market-search">Search winner, tender, authority or CPV</Label>
              <Input
                id="market-search"
                value={searchInput}
                onChange={(event) => setSearchInput(event.target.value)}
                placeholder="e.g. Reinigung, 39830000, Stadt München"
              />
            </div>
            <Button type="submit" variant="outline" size="sm">
              <Search aria-hidden="true" />
              Search
            </Button>
            <Button type="button" variant="ghost" size="sm" onClick={resetFilters}>
              Clear filters
            </Button>
          </form>

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-3">
            <div className="flex items-center gap-1" role="group" aria-label="Market view">
              <Button
                type="button"
                size="sm"
                variant={view === 'winners' ? 'default' : 'outline'}
                aria-pressed={view === 'winners'}
                onClick={() => {
                  setView('winners')
                  setPage(0)
                }}
              >
                By winner company
              </Button>
              <Button
                type="button"
                size="sm"
                variant={view === 'awards' ? 'default' : 'outline'}
                aria-pressed={view === 'awards'}
                onClick={() => {
                  setView('awards')
                  setPage(0)
                }}
              >
                By awarded tender
              </Button>
            </div>

            {canWrite ? (
              <div className="flex flex-wrap items-end gap-2">
                <div className="space-y-1">
                  <Label htmlFor="sync-year" className="text-xs">
                    Specific year (optional)
                  </Label>
                  <Input
                    id="sync-year"
                    inputMode="numeric"
                    value={syncYear}
                    onChange={(event) => setSyncYear(event.target.value.replace(/\D/g, '').slice(0, 4))}
                    placeholder="e.g. 2021"
                    className="w-28"
                    aria-invalid={syncYearInvalid ? true : undefined}
                    aria-describedby={syncYearInvalid ? 'sync-year-error' : undefined}
                  />
                  {syncYearInvalid ? (
                    <p id="sync-year-error" role="alert" className="max-w-36 text-[11px] text-destructive">
                      Enter a 4-digit year between 2000 and 2100.
                    </p>
                  ) : null}
                </div>
                <div className="space-y-1">
                  <Label htmlFor="sync-keyword" className="text-xs">
                    Keyword (optional)
                  </Label>
                  <Input
                    id="sync-keyword"
                    value={syncKeyword}
                    onChange={(event) => setSyncKeyword(event.target.value)}
                    placeholder="e.g. Reinigung"
                    className="w-40"
                  />
                </div>
                <Button
                  type="button"
                  size="sm"
                  disabled={sync.isPending || cpv.mode === 'none' || syncYearInvalid}
                  aria-busy={sync.isPending}
                  aria-describedby={syncYearInvalid ? 'sync-cpv-hint sync-year-error' : 'sync-cpv-hint'}
                  onClick={() => {
                    const keyword = syncKeyword.trim()
                    sync.mutate({
                      ...(syncYearValue === '' ? {} : { year: Number(syncYearValue) }),
                      ...(keyword !== '' ? { keyword } : {}),
                      ...syncCpvInput(),
                    })
                  }}
                >
                  {sync.isPending ? <Loader2 className="animate-spin" /> : <DownloadCloud />}
                  {sync.isPending
                    ? 'Syncing…'
                    : syncYear === ''
                      ? 'Sync Last 5 Years'
                      : `Backfill ${syncYear}`}
                </Button>
                <p id="sync-cpv-hint" className="max-w-48 text-[11px] text-muted-foreground">
                  Sync uses the CPV selection above. Select at least one code before syncing.
                </p>
              </div>
            ) : null}
          </div>
        </CardContent>
      </Card>

      {view === 'winners' ? (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">
              Winning companies ({totalWinners.toLocaleString('de-DE')})
            </CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            {winners.isLoading ? (
              <div className="space-y-2 p-4">
                <Skeleton className="h-10 w-full" />
                <Skeleton className="h-10 w-full" />
                <Skeleton className="h-10 w-full" />
              </div>
            ) : winners.isError ? (
              <p role="alert" className="p-4 text-sm text-destructive">
                {apiErrorMessage(winners.error)}
              </p>
            ) : (winners.data?.winners.length ?? 0) === 0 ? (
              <EmptyState
                icon={Trophy}
                title="No winners in this scope"
                description="Sync award notices or widen the filters to populate the winner analytics."
                hint="The default sync covers the rolling five-year window for Germany."
              />
            ) : (
              <div className="max-h-[65vh] overflow-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Winner company</TableHead>
                      <TableHead>Size</TableHead>
                      <TableHead className="text-right">Wins</TableHead>
                      <TableHead>Win share</TableHead>
                      <TableHead className="text-right">Volume (EUR)</TableHead>
                      <TableHead>Bundesländer</TableHead>
                      <TableHead>Years</TableHead>
                      {canWrite ? <TableHead className="text-right">Actions</TableHead> : null}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {winners.data?.winners.map((winner) => (
                      <TableRow key={winner.winner_normalized_key}>
                        <TableCell className="max-w-64">
                          <button
                            type="button"
                            className="text-left font-medium underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                            onClick={() => setSelectedWinner(winner)}
                          >
                            {winner.winner_name}
                          </button>
                          {winner.winner_city ? (
                            <span className="block text-xs text-muted-foreground">
                              {winner.winner_city}
                              {winner.winner_bundesland ? ` · ${winner.winner_bundesland}` : ''}
                            </span>
                          ) : null}
                        </TableCell>
                        <TableCell>
                          <Badge variant={sizeBadgeVariant(winner.estimated_size_tier)}>
                            {SIZE_LABELS[winner.estimated_size_tier]}
                          </Badge>
                        </TableCell>
                        <TableCell className="text-right tabular-nums">{winner.wins_count}</TableCell>
                        <TableCell>
                          <WinShareBar value={winner.win_share_count_pct} />
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-right tabular-nums">
                          {formatVolume(winner.total_awarded_value_net)}
                        </TableCell>
                        <TableCell className="max-w-56 text-xs text-muted-foreground">
                          {stateSummary(winner)}
                        </TableCell>
                        <TableCell className="text-xs text-muted-foreground">
                          {activeYears(winner)}
                        </TableCell>
                        {canWrite ? (
                          <TableCell>
                            <div className="flex flex-wrap items-center justify-end gap-1">
                              {canPromote ? (
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="ghost"
                                  disabled={!winner.latest_award_id || promote.isPending}
                                  onClick={() => {
                                    if (winner.latest_award_id) promote.mutate(winner.latest_award_id)
                                  }}
                                >
                                  <Building2 aria-hidden="true" />
                                  Promote
                                </Button>
                              ) : null}
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                disabled={!winner.latest_award_id}
                                onClick={() => {
                                  if (winner.latest_award_id) void openDraft(winner.latest_award_id)
                                }}
                              >
                                <Mail aria-hidden="true" />
                                Draft email
                              </Button>
                            </div>
                          </TableCell>
                        ) : null}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </CardContent>
        </Card>
      ) : (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">
              Awarded tenders ({totalAwards.toLocaleString('de-DE')})
            </CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            {awards.isLoading ? (
              <div className="space-y-2 p-4">
                <Skeleton className="h-10 w-full" />
                <Skeleton className="h-10 w-full" />
              </div>
            ) : awards.isError ? (
              <p role="alert" className="p-4 text-sm text-destructive">
                {apiErrorMessage(awards.error)}
              </p>
            ) : (awards.data?.awards.length ?? 0) === 0 ? (
              <EmptyState
                icon={Award}
                title="No awarded tenders in this scope"
                description="Sync award notices or widen the filters."
                hint="Use Sync Last 5 Years to ingest the default window."
              />
            ) : (
              <div className="max-h-[65vh] overflow-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Award date</TableHead>
                      <TableHead>Tender</TableHead>
                      <TableHead>Winner</TableHead>
                      <TableHead>Bundesland</TableHead>
                      <TableHead>Authority</TableHead>
                      <TableHead className="text-right">Value (EUR)</TableHead>
                      <TableHead>Notice</TableHead>
                      {canWrite ? <TableHead className="text-right">Actions</TableHead> : null}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {awards.data?.awards.map((award: MarketAward) => (
                      <TableRow key={award.id}>
                        <TableCell className="whitespace-nowrap text-xs">
                          {award.award_date ? formatDate(award.award_date) : '—'}
                          {award.award_year ? (
                            <span className="block text-muted-foreground">{award.award_year}</span>
                          ) : null}
                        </TableCell>
                        <TableCell className="max-w-64">
                          <span className="line-clamp-2 text-sm">{award.title ?? 'Untitled tender'}</span>
                          {award.tender_reference ? (
                            <span className="block text-xs text-muted-foreground">
                              {award.tender_reference}
                            </span>
                          ) : null}
                          {award.cpv_codes.length > 0 ? (
                            <span className="mt-1 block font-mono text-[11px] text-muted-foreground">
                              CPV {award.cpv_codes.slice(0, 3).join(', ')}
                              {award.cpv_codes.length > 3 ? '…' : ''}
                            </span>
                          ) : null}
                        </TableCell>
                        <TableCell>
                          <button
                            type="button"
                            className="text-left text-sm font-medium underline-offset-2 hover:underline"
                            onClick={() => void openAwardWinner(award)}
                          >
                            {award.winner_name}
                          </button>
                          <span className="mt-1 block">
                            <Badge variant={sizeBadgeVariant(award.estimated_size_tier)}>
                              {SIZE_LABELS[award.estimated_size_tier]}
                            </Badge>
                          </span>
                        </TableCell>
                        <TableCell className="text-sm">{award.winner_bundesland ?? '—'}</TableCell>
                        <TableCell className="max-w-48 text-xs text-muted-foreground">
                          {award.contracting_authority ?? '—'}
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-right tabular-nums">
                          {award.awarded_value_net
                            ? formatCurrency(award.awarded_value_net, award.currency)
                            : '—'}
                        </TableCell>
                        <TableCell>
                          {award.notice_url ? (
                            <a
                              href={award.notice_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-1 text-xs underline"
                            >
                              <ExternalLink className="h-3 w-3" aria-hidden="true" />
                              TED
                            </a>
                          ) : (
                            '—'
                          )}
                        </TableCell>
                        {canWrite ? (
                          <TableCell>
                            <div className="flex flex-wrap items-center justify-end gap-1">
                              {canPromote ? (
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="ghost"
                                  disabled={promote.isPending}
                                  onClick={() => promote.mutate(award.id)}
                                >
                                  <Building2 aria-hidden="true" />
                                  Promote
                                </Button>
                              ) : null}
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                onClick={() => void openDraft(award.id)}
                              >
                                <Mail aria-hidden="true" />
                                Draft email
                              </Button>
                            </div>
                          </TableCell>
                        ) : null}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </CardContent>
        </Card>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-xs text-muted-foreground">
          {activeCount === 0 ? 'No results' : `Page ${page + 1} of ${pageCount}`}
        </p>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={page === 0}
            onClick={() => setPage((current) => Math.max(0, current - 1))}
          >
            Previous
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={page + 1 >= pageCount}
            onClick={() => setPage((current) => current + 1)}
          >
            Next
          </Button>
        </div>
      </div>

      <WinnerDrawer
        winner={selectedWinner}
        onClose={() => setSelectedWinner(null)}
        onPromote={(awardId) => promote.mutate(awardId)}
        onDraft={(awardId) => void openDraft(awardId)}
        canWrite={canWrite}
        canPromote={canPromote}
      />

      {draft !== null ? (
        <OutreachDraftDialog
          key={`${draft.awardId}-${draft.initial.generated_at ?? ''}`}
          awardId={draft.awardId}
          initial={draft.initial}
          onClose={() => setDraft(null)}
        />
      ) : null}
    </div>
  )
}
