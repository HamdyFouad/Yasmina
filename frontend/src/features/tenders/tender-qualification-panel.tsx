import * as React from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  CheckCircle2,
  FileUp,
  Loader2,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  UploadCloud,
} from 'lucide-react'
import { toast } from 'sonner'

import { QualificationBadge, verdictLabel } from '@/components/qualification-badge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { apiErrorMessage } from '@/lib/api-error'
import { qualifyTender, uploadTenderDocuments } from '@/lib/tenders-api'
import { titleCase } from '@/lib/utils'
import type {
  DocumentAccessStatus,
  QualificationFinding,
  Tender,
  TenderDocumentRecord,
} from '@/types/domain'

const ACCESS_LABELS: Record<DocumentAccessStatus, string> = {
  not_checked: 'Not checked',
  downloaded: 'Downloaded from portal',
  portal_login_required: 'Portal login required',
  no_attachments: 'No attachments',
  manual_uploaded: 'Manual upload',
  error: 'Download error',
}

const ACCEPTED_DOCUMENTS =
  '.zip,.pdf,.xlsx,.xls,.csv,.docx,.x83,.d83,.x84'

function formatBytes(value: number): string {
  if (value < 1024) {
    return `${value} B`
  }
  if (value < 1024 * 1024) {
    return `${(value / 1024).toFixed(1)} KB`
  }
  return `${(value / (1024 * 1024)).toFixed(1)} MB`
}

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

function Documents({
  tender,
  canEdit,
}: {
  tender: Tender
  canEdit: boolean
}) {
  const queryClient = useQueryClient()
  const [uploadErrors, setUploadErrors] = React.useState<string[]>([])
  const fileInput = React.useRef<HTMLInputElement>(null)
  const documents: TenderDocumentRecord[] = tender.documents ?? []
  const upload = useMutation({
    mutationFn: (files: File[]) => uploadTenderDocuments(tender.id, files),
    onSuccess: (result) => {
      setUploadErrors(result.errors.map((item) => `${item.filename}: ${item.error}`))
      if (result.uploaded.length > 0) {
        toast.success('Tender documents uploaded', {
          description: `${result.uploaded.length} document(s) scanned, stored and parsed.`,
        })
      }
      void queryClient.invalidateQueries({ queryKey: ['tender', tender.id] })
      void queryClient.invalidateQueries({ queryKey: ['tenders'] })
    },
    onError: (error) => {
      toast.error('Document upload failed', { description: apiErrorMessage(error) })
    },
  })

  const access = tender.document_access_status ?? 'not_checked'
  const needsManualUpload = access === 'portal_login_required'

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <Badge variant={needsManualUpload ? 'warning' : 'outline'}>
            {ACCESS_LABELS[access]}
          </Badge>
          <span className="text-muted-foreground">
            {documents.length} parsed document(s)
          </span>
        </div>
        {canEdit ? (
          <>
            <input
              id={`tender-documents-${tender.id}`}
              ref={fileInput}
              type="file"
              multiple
              accept={ACCEPTED_DOCUMENTS}
              className="sr-only"
              aria-label="Upload tender documents"
              disabled={upload.isPending}
              onChange={(event) => {
                const files = Array.from(event.target.files ?? [])
                event.target.value = ''
                if (files.length > 0) {
                  setUploadErrors([])
                  upload.mutate(files)
                }
              }}
            />
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={upload.isPending}
              onClick={() => fileInput.current?.click()}
            >
              {upload.isPending ? <Loader2 className="animate-spin" /> : <FileUp />}
              {upload.isPending ? 'Scanning & parsing…' : 'Upload documents'}
            </Button>
          </>
        ) : null}
      </div>

      {needsManualUpload ? (
        <div className="flex gap-2 rounded-md border border-warning/30 bg-warning/5 p-3 text-xs text-warning">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <p>
            The portal requires an authenticated login, so automated download was not attempted.
            Log in yourself and upload the ZIP/PDF/Excel/GAEB files here.
          </p>
        </div>
      ) : null}

      {documents.length === 0 ? (
        <p className="rounded-md border border-dashed border-border p-3 text-sm text-muted-foreground">
          No tender documents have been extracted yet. Upload a Leistungsverzeichnis,
          Eignungskriterien or Bewerbungsbedingungen file to improve qualification confidence.
        </p>
      ) : (
        <div className="overflow-hidden rounded-md border border-border">
          <ul className="divide-y divide-border">
            {documents.map((document) => (
              <li key={document.id} className="flex flex-wrap items-center justify-between gap-2 p-3">
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium">{document.filename}</p>
                  <p className="text-[11px] text-muted-foreground">
                    {titleCase(document.source)} · {formatBytes(document.byte_size)} ·{' '}
                    {document.has_extracted_text ? 'text extracted' : 'no text'} ·{' '}
                    {titleCase(document.extraction_status)}
                  </p>
                  {document.extraction_error !== null ? (
                    <p className="text-[11px] text-warning">{document.extraction_error}</p>
                  ) : null}
                </div>
                <div className="flex items-center gap-1">
                  <Badge variant={document.clamav_status === 'clean' ? 'success' : 'destructive'}>
                    ClamAV {document.clamav_status}
                  </Badge>
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}

      {uploadErrors.length > 0 ? (
        <div role="alert" className="rounded-md border border-warning/30 bg-warning/5 p-3 text-xs text-warning">
          <p className="font-medium">Some files were not accepted</p>
          <ul className="mt-1 list-inside list-disc">
            {uploadErrors.map((error) => (
              <li key={error}>{error}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {upload.isPending ? (
        <p role="status" className="flex items-center gap-2 text-xs text-muted-foreground">
          <UploadCloud className="h-4 w-4" aria-hidden="true" />
          ClamAV scan and parsing in progress. Large archives may take a moment.
        </p>
      ) : null}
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

      <div className="border-t border-border pt-4">
        <h4 className="mb-2 text-sm font-semibold">Tender documents</h4>
        <Documents tender={tender} canEdit={canEdit} />
      </div>
    </div>
  )
}
