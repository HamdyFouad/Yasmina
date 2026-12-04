import * as React from 'react'

import { Badge } from '@/components/ui/badge'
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
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import type {
  SourceRegistryEntry,
  SourceRegistryResponse,
  SourceStatus,
} from '@/types/domain'

const STATUS_LABELS: Record<SourceStatus, string> = {
  active: 'Active',
  family_compatible: 'Family compatible',
  needs_audit: 'Needs audit',
  known_disabled: 'Known disabled',
  requires_auth: 'Requires login',
  blocked: 'Blocked',
  unreachable: 'Unreachable',
  unsupported: 'Unsupported',
}

const STATUS_TONES: Record<
  SourceStatus,
  'default' | 'secondary' | 'outline' | 'success' | 'warning' | 'destructive'
> = {
  active: 'success',
  family_compatible: 'default',
  needs_audit: 'warning',
  known_disabled: 'secondary',
  requires_auth: 'warning',
  blocked: 'destructive',
  unreachable: 'destructive',
  unsupported: 'secondary',
}

function SourceStatusBadge({ status }: { status: SourceStatus }) {
  return (
    <Badge variant={STATUS_TONES[status]} className="whitespace-nowrap">
      {STATUS_LABELS[status]}
    </Badge>
  )
}

function RegistryMetric({
  label,
  value,
  hint,
}: {
  label: string
  value: number
  hint: string
}) {
  return (
    <div className="rounded-lg border border-border bg-card p-4 shadow-sm">
      <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
      <p className="mt-1 text-xs text-muted-foreground">{hint}</p>
    </div>
  )
}

export function SourceRegistryPanel({ registry }: { registry: SourceRegistryResponse }) {
  const [query, setQuery] = React.useState('')
  const [status, setStatus] = React.useState<'ALL' | SourceStatus>('ALL')
  const [group, setGroup] = React.useState('ALL')

  const groups = React.useMemo(
    () => Object.keys(registry.summary.by_group).sort((left, right) => left.localeCompare(right)),
    [registry.summary.by_group],
  )
  const statuses = React.useMemo(
    () =>
      (Object.keys(STATUS_LABELS) as SourceStatus[]).filter(
        (candidate) => (registry.summary.by_status[candidate] ?? 0) > 0,
      ),
    [registry.summary.by_status],
  )

  const filtered = React.useMemo(() => {
    const needle = query.trim().toLowerCase()
    return registry.sources.filter((source) => {
      if (status !== 'ALL' && source.status !== status) {
        return false
      }
      if (group !== 'ALL' && source.group !== group) {
        return false
      }
      if (needle === '') {
        return true
      }
      return [source.label, source.domain, source.id, source.url, source.region ?? '', source.country]
        .join(' ')
        .toLowerCase()
        .includes(needle)
    })
  }, [group, query, registry.sources, status])

  const counts = registry.summary.by_status
  const needsAccess = (counts.needs_audit ?? 0) + (counts.requires_auth ?? 0)
  const unavailable = (counts.blocked ?? 0) + (counts.unreachable ?? 0)

  return (
    <section aria-labelledby="source-registry-heading" className="space-y-3">
      <div>
        <h2 id="source-registry-heading" className="text-lg font-semibold tracking-tight">
          Procurement sources
        </h2>
        <p className="text-sm text-muted-foreground">
          The audited 101-source registry. Only active sources run in the daily scrape; a manual
          pilot can include family-compatible sources after review.
        </p>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <RegistryMetric
          label="Registered"
          value={registry.summary.total}
          hint={`${registry.summary.unique_domains} unique domains across the DACH/EU market.`}
        />
        <RegistryMetric
          label="Run by default"
          value={registry.summary.enabled}
          hint="Active sources wired to a verified portal adapter."
        />
        <RegistryMetric
          label="Family compatible"
          value={counts.family_compatible ?? 0}
          hint="Same engine family as a verified adapter; pilot before enabling."
        />
        <RegistryMetric
          label="Access or audit needed"
          value={needsAccess + unavailable}
          hint={`${needsAccess} need login/audit, ${unavailable} are blocked or unreachable.`}
        />
      </div>

      <details className="group rounded-lg border border-border bg-card shadow-sm">
        <summary className="flex cursor-pointer items-center gap-2 rounded-lg px-4 py-3 text-sm font-medium">
          <span
            aria-hidden="true"
            className="inline-block text-muted-foreground transition-transform group-open:rotate-90"
          >
            ▶
          </span>
          Browse sources, adapters and coverage
        </summary>
        <div className="space-y-4 border-t border-border p-4">
          <search
            aria-label="Filter registered procurement sources"
            className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_11rem_11rem]"
          >
            <div className="space-y-1">
              <Label htmlFor="source-search">Search</Label>
              <Input
                id="source-search"
                type="search"
                placeholder="Name, domain or country"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="source-status">Status</Label>
              <Select
                value={status}
                onValueChange={(value) => setStatus(value as 'ALL' | SourceStatus)}
              >
                <SelectTrigger id="source-status">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="ALL">All statuses</SelectItem>
                  {statuses.map((candidate) => (
                    <SelectItem key={candidate} value={candidate}>
                      {STATUS_LABELS[candidate]} ({counts[candidate] ?? 0})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label htmlFor="source-group">Group</Label>
              <Select value={group} onValueChange={setGroup}>
                <SelectTrigger id="source-group">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="ALL">All groups</SelectItem>
                  {groups.map((candidate) => (
                    <SelectItem key={candidate} value={candidate}>
                      {candidate} ({registry.summary.by_group[candidate]})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </search>

          <p className="text-xs text-muted-foreground" aria-live="polite">
            Showing {filtered.length} of {registry.total} sources.
          </p>

          <div className="max-h-[26rem] overflow-auto rounded-md border border-border">
            <Table>
              <TableCaption className="sr-only">
                Registered procurement sources with status, adapter and group.
              </TableCaption>
              <TableHeader className="sticky top-0 z-10 bg-card">
                <TableRow>
                  <TableHead className="w-12">#</TableHead>
                  <TableHead>Source</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Adapter</TableHead>
                  <TableHead>Group</TableHead>
                  <TableHead>Default run</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filtered.map((source: SourceRegistryEntry) => (
                  <TableRow key={source.id}>
                    <TableCell className="tabular-nums text-muted-foreground">
                      {source.index}
                    </TableCell>
                    <TableCell>
                      <span className="block font-medium">{source.label}</span>
                      <span className="block text-xs text-muted-foreground">
                        {source.domain} · {source.country}
                      </span>
                    </TableCell>
                    <TableCell>
                      <SourceStatusBadge status={source.status} />
                    </TableCell>
                    <TableCell className="text-xs uppercase tracking-wide text-muted-foreground">
                      {source.adapter === 'unsupported' ? 'No adapter' : source.adapter}
                    </TableCell>
                    <TableCell className="text-xs text-muted-foreground">{source.group}</TableCell>
                    <TableCell>
                      {source.enabled ? (
                        <Badge variant="outline">Yes</Badge>
                      ) : (
                        <span className="text-xs text-muted-foreground">No</span>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>

          {filtered.length === 0 ? (
            <p className="text-sm text-muted-foreground">No source matches these filters.</p>
          ) : null}

          <p className="text-xs text-muted-foreground">
            Sources marked “Requires login”, “Blocked” or “Unreachable” stay in the registry for
            tracking but never start a scraper. A “Family compatible” pilot can be triggered with
            the manual scrape dialog and its Include unverified option.
          </p>
        </div>
      </details>
    </section>
  )
}
