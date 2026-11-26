import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'
import type { QualificationVerdict, TenderQualification } from '@/types/domain'

const VERDICT_LABELS: Record<QualificationVerdict, string> = {
  RECOMMENDED: 'Recommended',
  CONSIDER: 'Consider',
  SKIP: 'Skip',
  NEEDS_DOCUMENTS: 'Needs docs',
}

const VERDICT_VARIANTS: Record<
  QualificationVerdict,
  'success' | 'default' | 'destructive' | 'warning'
> = {
  RECOMMENDED: 'success',
  CONSIDER: 'default',
  SKIP: 'destructive',
  NEEDS_DOCUMENTS: 'warning',
}

export function verdictLabel(verdict: QualificationVerdict): string {
  return VERDICT_LABELS[verdict]
}

export function QualificationBadge({
  qualification,
  className,
}: {
  qualification: TenderQualification | null | undefined
  className?: string
}) {
  if (qualification === null || qualification === undefined) {
    return (
      <Badge variant="outline" className={cn('font-normal text-muted-foreground', className)}>
        Unscored
      </Badge>
    )
  }
  return (
    <Badge
      variant={VERDICT_VARIANTS[qualification.verdict]}
      className={className}
    >
      <span className="font-semibold tabular-nums">{qualification.fit_score}/10</span>
      <span aria-hidden="true" className="px-1">
        ·
      </span>
      {verdictLabel(qualification.verdict)}
    </Badge>
  )
}
