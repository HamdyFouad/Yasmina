import * as React from 'react'
import { useQuery } from '@tanstack/react-query'
import { Building2, Mail, MapPin, Trophy } from 'lucide-react'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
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
import { apiErrorMessage } from '@/lib/api-error'
import { fetchAwards } from '@/lib/market-intelligence-api'
import { formatCurrency, formatDate } from '@/lib/utils'
import type { MarketWinner, WinnerSizeTier } from '@/types/market-intelligence'

const SIZE_LABELS: Record<WinnerSizeTier, string> = {
  small: 'Small',
  medium: 'Medium',
  large: 'Large',
}

function badgeVariant(tier: WinnerSizeTier): 'outline' | 'secondary' | 'success' {
  if (tier === 'large') return 'success'
  if (tier === 'medium') return 'secondary'
  return 'outline'
}

export function WinnerDrawer({
  winner,
  onClose,
  onPromote,
  onDraft,
  canWrite,
  canPromote,
}: {
  winner: MarketWinner | null
  onClose: () => void
  onPromote: (awardId: string) => void
  onDraft: (awardId: string) => void
  canWrite: boolean
  canPromote: boolean
}) {
  const awards = useQuery({
    queryKey: ['market-winner-awards', winner?.winner_normalized_key ?? ''],
    queryFn: () =>
      fetchAwards({ search: winner?.winner_name ?? '', limit: 100, offset: 0, sort_by: 'award_date' }),
    enabled: winner !== null,
  })
  const rows = React.useMemo(
    () =>
      (awards.data?.awards ?? []).filter(
        (award) => award.winner_normalized_key === winner?.winner_normalized_key,
      ),
    [awards.data, winner],
  )
  const maxYearWins = Math.max(1, ...(winner?.yearly_breakdown.map((item) => item.wins_count) ?? [1]))

  return (
    <Sheet open={winner !== null} onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-2xl">
        <SheetHeader>
          <SheetTitle className="flex flex-wrap items-center gap-2">
            <Trophy className="h-4 w-4 text-primary" aria-hidden="true" />
            {winner?.winner_name ?? 'Winner profile'}
            {winner ? (
              <Badge variant={badgeVariant(winner.estimated_size_tier)}>
                {SIZE_LABELS[winner.estimated_size_tier]}
              </Badge>
            ) : null}
          </SheetTitle>
          <SheetDescription>
            Winner intelligence, market share by Bundesland and the awarded tenders behind it.
          </SheetDescription>
        </SheetHeader>

        {winner === null ? null : (
          <div className="space-y-5 px-5 pb-6">
            <dl className="grid gap-3 text-sm sm:grid-cols-2">
              <div>
                <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">
                  Wins in scope
                </dt>
                <dd className="text-lg font-semibold tabular-nums">{winner.wins_count}</dd>
              </div>
              <div>
                <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">
                  Overall wins
                </dt>
                <dd className="text-lg font-semibold tabular-nums">{winner.overall_wins_count}</dd>
              </div>
              <div>
                <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">
                  Market share (count)
                </dt>
                <dd>{winner.win_share_count_pct}%</dd>
              </div>
              <div>
                <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">
                  Volume (EUR)
                </dt>
                <dd>{formatCurrency(winner.total_awarded_value_net, 'EUR')}</dd>
              </div>
              <div className="sm:col-span-2">
                <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">
                  Contact & location
                </dt>
                <dd className="space-y-1 text-sm">
                  <span className="flex items-center gap-1">
                    <MapPin className="h-3 w-3 text-muted-foreground" aria-hidden="true" />
                    {[winner.winner_street, winner.winner_postal_code, winner.winner_city]
                      .filter(Boolean)
                      .join(', ') || 'No address on record'}
                    {winner.winner_bundesland ? ` · ${winner.winner_bundesland}` : ''}
                  </span>
                  {winner.winner_email ? (
                    <a className="block underline" href={`mailto:${winner.winner_email}`}>
                      {winner.winner_email}
                    </a>
                  ) : null}
                  {winner.winner_phone ? <span className="block">{winner.winner_phone}</span> : null}
                  {winner.winner_website ? (
                    <a
                      className="block underline"
                      href={winner.winner_website}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      {winner.winner_website}
                    </a>
                  ) : null}
                </dd>
              </div>
            </dl>

            <section aria-labelledby="winner-states">
              <h3 id="winner-states" className="text-sm font-medium">
                State-by-state breakdown
              </h3>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Bundesland</TableHead>
                    <TableHead className="text-right">Wins</TableHead>
                    <TableHead className="text-right">Share</TableHead>
                    <TableHead className="text-right">Volume</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {winner.bundesland_breakdown.map((item) => (
                    <TableRow key={item.bundesland}>
                      <TableCell>{item.bundesland}</TableCell>
                      <TableCell className="text-right tabular-nums">{item.count}</TableCell>
                      <TableCell className="text-right tabular-nums">{item.share_pct}%</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatCurrency(item.total_awarded_value_net, 'EUR')}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </section>

            <section aria-labelledby="winner-years">
              <h3 id="winner-years" className="text-sm font-medium">
                Year-by-year trend
              </h3>
              <div className="space-y-2">
                {winner.yearly_breakdown.map((item) => (
                  <div key={item.year} className="flex items-center gap-3 text-xs">
                    <span className="w-10 tabular-nums">{item.year}</span>
                    <div className="h-2 flex-1 overflow-hidden rounded-full bg-muted">
                      <div
                        className="h-full rounded-full bg-primary"
                        style={{ width: `${Math.round((item.wins_count / maxYearWins) * 100)}%` }}
                      />
                    </div>
                    <span className="w-28 text-right tabular-nums text-muted-foreground">
                      {item.wins_count} wins · {formatCurrency(item.total_awarded_value_net, 'EUR')}
                    </span>
                  </div>
                ))}
              </div>
            </section>

            <section aria-labelledby="winner-authorities">
              <h3 id="winner-authorities" className="text-sm font-medium">
                Top contracting authorities
              </h3>
              <ul className="mt-1 space-y-1 text-sm">
                {winner.top_authorities.map((item) => (
                  <li key={item.contracting_authority} className="flex justify-between gap-2">
                    <span className="truncate">{item.contracting_authority}</span>
                    <span className="tabular-nums text-muted-foreground">{item.wins_count}</span>
                  </li>
                ))}
              </ul>
            </section>

            <section aria-labelledby="winner-awards">
              <h3 id="winner-awards" className="text-sm font-medium">
                All awarded tenders
              </h3>
              {awards.isLoading ? (
                <div className="space-y-2">
                  <Skeleton className="h-8 w-full" />
                  <Skeleton className="h-8 w-full" />
                </div>
              ) : awards.isError ? (
                <p role="alert" className="text-sm text-destructive">
                  {apiErrorMessage(awards.error)}
                </p>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Date</TableHead>
                      <TableHead>Tender</TableHead>
                      <TableHead className="text-right">Value</TableHead>
                      {canWrite ? <TableHead className="text-right">Actions</TableHead> : null}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {rows.map((award) => (
                      <TableRow key={award.id}>
                        <TableCell className="whitespace-nowrap text-xs">
                          {award.award_date ? formatDate(award.award_date) : '—'}
                        </TableCell>
                        <TableCell className="max-w-56">
                          <span className="line-clamp-2 text-sm">{award.title ?? 'Untitled'}</span>
                          <span className="block text-xs text-muted-foreground">
                            {award.contracting_authority ?? ''}
                          </span>
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-right text-xs tabular-nums">
                          {award.awarded_value_net
                            ? formatCurrency(award.awarded_value_net, award.currency)
                            : '—'}
                        </TableCell>
                        {canWrite ? (
                          <TableCell>
                            <div className="flex items-center justify-end gap-1">
                              {canPromote ? (
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="ghost"
                                  aria-label={`Promote ${award.winner_name}`}
                                  onClick={() => onPromote(award.id)}
                                >
                                  <Building2 aria-hidden="true" />
                                  Promote
                                </Button>
                              ) : null}
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                aria-label={`Draft partnership email for ${award.winner_name}`}
                                onClick={() => onDraft(award.id)}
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
              )}
            </section>
          </div>
        )}
      </SheetContent>
    </Sheet>
  )
}
