import { useState } from 'react'
import { CalendarClock } from 'lucide-react'

import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { cn } from '@/lib/utils'
import type { Tender } from '@/types/domain'

const MILESTONES = [
  { key: 'published_at', label: 'Published' },
  { key: 'questions_deadline_at', label: 'Deadline for questions' },
  { key: 'submission_deadline', label: 'Submission deadline' },
  { key: 'bid_opening_at', label: 'Bid opening' },
  { key: 'contract_start_at', label: 'Contract start' },
  { key: 'contract_end_at', label: 'Contract end' },
] as const

type MilestoneKey = (typeof MILESTONES)[number]['key']

const DATE_FORMAT = new Intl.DateTimeFormat('de-DE', {
  dateStyle: 'medium',
  timeStyle: 'short',
  timeZone: 'Europe/Berlin',
})

function parseTimestamp(value: string | null | undefined): number | null {
  if (!value) {
    return null
  }
  const parsed = Date.parse(value)
  return Number.isNaN(parsed) ? null : parsed
}

export function TenderTimelineCard({ tender }: { tender: Tender }) {
  const [now] = useState(() => Date.now())
  const entries = MILESTONES.map((milestone) => ({
    ...milestone,
    timestamp: parseTimestamp(tender[milestone.key as MilestoneKey]),
  }))
  const populated = entries.filter((entry) => entry.timestamp !== null)
  const next = populated
    .filter((entry) => entry.timestamp !== null && entry.timestamp > now)
    .sort((left, right) => (left.timestamp ?? 0) - (right.timestamp ?? 0))[0]
  const visible = populated.length > 0 ? entries : []

  return (
    <Card className="tender-timeline-shell">
      <CardHeader className="pb-3">
        <div className="flex items-center gap-2">
          <CalendarClock className="h-4 w-4 text-primary" aria-hidden="true" />
          <CardTitle>Timeline</CardTitle>
        </div>
        <p className="text-xs text-muted-foreground">All times are shown in Europe/Berlin.</p>
      </CardHeader>
      <CardContent>
        {visible.length === 0 ? (
          <p className="rounded-md border border-dashed border-border p-3 text-sm text-muted-foreground">
            No timeline dates have been extracted yet. Run <strong>Fetch from portal</strong> or
            upload the Bekanntmachung to populate the milestones.
          </p>
        ) : (
          <ol className="space-y-0" aria-label="Tender milestones">
            {visible.map((entry, index) => {
              const isNext = next?.key === entry.key
              const isPast = entry.timestamp !== null && entry.timestamp < now
              return (
                <li
                  key={entry.key}
                  aria-current={isNext ? 'step' : undefined}
                  className="relative flex gap-3 pb-5 last:pb-0"
                >
                  <div className="relative flex w-4 shrink-0 justify-center">
                    <span
                      className={cn(
                        'relative z-10 mt-1.5 h-2.5 w-2.5 rounded-full border-2',
                        isNext
                          ? 'border-primary bg-primary ring-4 ring-primary/15'
                          : isPast
                            ? 'border-muted-foreground/40 bg-muted-foreground/30'
                            : 'border-slate-400 bg-background',
                      )}
                      aria-hidden="true"
                    />
                    {index < visible.length - 1 ? (
                      <span
                        className="absolute top-4 bottom-[-1.25rem] w-px bg-border"
                        aria-hidden="true"
                      />
                    ) : null}
                  </div>
                  <div className="min-w-0 flex-1 pb-1">
                    <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                      <span
                        className={cn(
                          'text-sm font-medium',
                          isNext
                            ? 'text-primary'
                            : isPast
                              ? 'text-muted-foreground'
                              : 'text-foreground',
                        )}
                      >
                        {entry.label}
                      </span>
                      {isNext ? (
                        <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-primary">
                          Next deadline
                        </span>
                      ) : null}
                    </div>
                    <p
                      className={cn(
                        'mt-0.5 text-sm',
                        isNext
                          ? 'font-semibold text-primary'
                          : isPast
                            ? 'text-muted-foreground'
                            : 'text-foreground',
                      )}
                    >
                      {entry.timestamp !== null
                        ? DATE_FORMAT.format(new Date(entry.timestamp))
                        : 'Not specified'}
                    </p>
                  </div>
                </li>
              )
            })}
          </ol>
        )}
        {populated.length === 1 ? (
          <p className="mt-3 text-xs text-muted-foreground">
            Only one milestone is known. Missing dates appear as <strong>Not specified</strong> until
            the next portal refresh.
          </p>
        ) : null}
      </CardContent>
    </Card>
  )
}
