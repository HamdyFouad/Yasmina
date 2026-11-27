import * as React from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  CheckCircle2,
  Loader2,
  RefreshCw,
  ShieldAlert,
  Sparkles,
} from 'lucide-react'
import { toast } from 'sonner'

import { QualificationBadge, verdictLabel } from '@/components/qualification-badge'
import { Button } from '@/components/ui/button'
import { apiErrorMessage } from '@/lib/api-error'
import { qualifyTender } from '@/lib/tenders-api'
import type { QualificationFinding, Tender } from '@/types/domain'

function requirementValue(value: unknown): string {
  if (value === null || value === undefined || value === '' || value === false) {
    return '—'
  }
  if (Array.isArray(value)) {
    return value.length === 0 ? '—' : value.join(', ')
  }
  if (typeof value === 'boolean') {
    return value ? 'Yes' : 'No'
  }
  return String(value)
}

function Findings({
  title,
  items,
  tone,
}: {
  title: string
  items: QualificationFinding[]
  tone: 'hard' | 'soft' | 'strength'
}) {
  if (items.length === 0) {
    return null
  }
  const styles =
    tone === 'hard'
      ? 'border-destructive/30 bg-destructive/5 text-destructive'
      : tone === 'soft'
        ? 'border-warning/30 bg-warning/5 text-warning'
        : 'border-success/30 bg-success/5 text-success'
  return (
    <div className={`rounded-md border p-3 ${styles}`}>
      <div className="flex items-center gap-2 text-sm font-semibold">
        {tone === 'hard' ? (
          <ShieldAlert className="h-4 w-4" aria-hidden="true" />
        ) : tone === 'soft' ? (
          <AlertTriangle className="h-4 w-4" aria-hidden="true" />
        ) : (
          <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
        )}
        {title}
      </div>
      <ul className="mt-2 space-y-2">
        {items.map((item) => (
          <li key={`${item.code}-${item.label}`} className="text-xs">
            <p className="font-medium">{item.label}</p>
            <p className="text-muted-foreground">{item.detail}</p>
            {item.evidence !== null ? (
              <blockquote className="mt-1 border-l-2 border-current/30 pl-2 text-[11px] text-muted-foreground">
                “{item.evidence}”
              </blockquote>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  )
}

export function TenderQualificationPanel({
  tender,
  canEdit,
  onChanged,
}: {
  tender: Tender
  canEdit: boolean
  onChanged: () => void
}) {
  const queryClient = useQueryClient()
  const qualification = tender.qualification ?? null
  const [status, setStatus] = React.useState<string | null>(null)
  const evaluate = useMutation({
    mutationFn: () => qualifyTender(tender.id, { force: qualification !== null }),
    onSuccess: (result) => {
      setStatus(
        `Evaluated ${new Date(result.qualification.evaluated_at).toLocaleString('de-DE')} · ${verdictLabel(result.qualification.verdict)}`,
      )
      toast.success('Bid fit evaluated', {
        description: `${result.qualification.fit_score}/10 · ${verdictLabel(result.qualification.verdict)}`,
      })
      void queryClient.invalidateQueries({ queryKey: ['tender', tender.id] })
      void queryClient.invalidateQueries({ queryKey: ['tenders'] })
      onChanged()
    },
    onError: (error) => {
      toast.error('Bid fit evaluation failed', { description: apiErrorMessage(error) })
    },
  })

  const requirements = qualification?.extracted_requirements ?? {}
  const hard = qualification?.hard_blockers ?? []
  const soft = qualification?.soft_risks ?? []
  const strengths = qualification?.strengths ?? []

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <QualificationBadge qualification={qualification} />
          {qualification !== null ? (
            <span className="text-xs text-muted-foreground">
              profile v{qualification.profile_version} ·{' '}
              {qualification.analysis_mode === 'deepseek_llm'
                ? 'DeepSeek-assisted'
                : 'deterministic heuristic'}
            </span>
          ) : null}
        </div>
        {canEdit ? (
          <Button
            type="button"
            size="sm"
            variant={qualification === null ? 'default' : 'outline'}
            disabled={evaluate.isPending}
            onClick={() => evaluate.mutate()}
          >
            {evaluate.isPending ? (
              <Loader2 className="animate-spin" />
            ) : qualification === null ? (
              <Sparkles />
            ) : (
              <RefreshCw />
            )}
            {evaluate.isPending
              ? 'Evaluating…'
              : qualification === null
                ? 'Evaluate bid fit'
                : 'Re-evaluate'}
          </Button>
        ) : null}
      </div>

      {status !== null ? (
        <p role="status" className="text-xs text-muted-foreground">
          {status}
        </p>
      ) : null}

      {qualification === null ? (
        <p className="rounded-md border border-dashed border-border p-3 text-sm text-muted-foreground">
          This tender has not been scored yet. Evaluation extracts German eligibility criteria and
          compares them with the versioned company profile. Hard blockers force Skip.
        </p>
      ) : (
        <>
          <p className="text-sm text-foreground">{qualification.summary}</p>
          <Findings title="Hard blockers (Ausschlusskriterien)" items={hard} tone="hard" />
          <Findings title="Soft risks" items={soft} tone="soft" />
          <Findings title="Strengths" items={strengths} tone="strength" />
          <dl className="grid gap-x-4 gap-y-3 text-sm sm:grid-cols-2">
            <div>
              <dt className="text-xs uppercase tracking-wide text-muted-foreground">
                References required
              </dt>
              <dd>{requirementValue(requirements.reference_required)}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-muted-foreground">
                Minimum references
              </dt>
              <dd>{requirementValue(requirements.min_reference_count)}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-muted-foreground">
                Minimum turnover
              </dt>
              <dd>
                {requirements.min_turnover_eur !== null &&
                requirements.min_turnover_eur !== undefined
                  ? `${Number(requirements.min_turnover_eur).toLocaleString('de-DE')} EUR`
                  : '—'}
              </dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-muted-foreground">
                Required certifications
              </dt>
              <dd>{requirementValue(requirements.required_certifications)}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-muted-foreground">
                Target region
              </dt>
              <dd>{requirementValue(requirements.required_region)}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-muted-foreground">
                Matched categories
              </dt>
              <dd>{requirementValue(requirements.matched_categories)}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-muted-foreground">
                Active supplier coverage
              </dt>
              <dd>{qualification.matched_supplier_count}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-muted-foreground">
                Evaluated
              </dt>
              <dd>{new Date(qualification.evaluated_at).toLocaleString('de-DE')}</dd>
            </div>
          </dl>
          {Array.isArray(requirements.evidence) && requirements.evidence.length > 0 ? (
            <details className="rounded-md border border-border p-3">
              <summary className="cursor-pointer text-xs font-medium">
                Extracted evidence ({requirements.evidence.length})
              </summary>
              <ul className="mt-2 space-y-2">
                {requirements.evidence.map((item, index) => {
                  if (typeof item !== 'object' || item === null) {
                    return null
                  }
                  const record = item as { label?: unknown; quote?: unknown }
                  return (
                    <li key={`${String(record.label)}-${index}`} className="text-xs">
                      <span className="font-medium">{String(record.label ?? 'Evidence')}</span>
                      <blockquote className="mt-0.5 border-l-2 border-border pl-2 text-muted-foreground">
                        “{String(record.quote ?? '')}”
                      </blockquote>
                    </li>
                  )
                })}
              </ul>
            </details>
          ) : null}
        </>
      )}
    </div>
  )
}
