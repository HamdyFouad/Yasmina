import * as React from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  ChevronDown,
  Download,
  ExternalLink,
  Eye,
  FileArchive,
  FileCode,
  FileSpreadsheet,
  FileText,
  Folder,
  Globe,
  Loader2,
  RefreshCw,
  UploadCloud,
} from 'lucide-react'
import { toast } from 'sonner'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { TenderDocumentViewer } from '@/features/tenders/tender-document-viewer'
import { apiErrorMessage } from '@/lib/api-error'
import { documentCountLabel, positionCountLabel } from '@/lib/tender-readiness'
import {
  downloadAllTenderDocuments,
  downloadTenderDocumentFile,
  fetchTenderDocuments,
  uploadTenderDocuments,
} from '@/lib/tenders-api'
import { cn } from '@/lib/utils'
import type { DocumentGroup, Tender, TenderDocumentRecord } from '@/types/domain'

const ACCEPTED_DOCUMENTS = '.zip,.pdf,.xlsx,.xls,.csv,.docx,.x83,.d83,.x84'

function formatBytes(value: number): string {
  if (value < 1024) {
    return `${value} B`
  }
  if (value < 1024 * 1024) {
    return `${(value / 1024).toFixed(1)} KB`
  }
  return `${(value / (1024 * 1024)).toFixed(1)} MB`
}

function fileVisual(filename: string): { icon: typeof FileText; className: string } {
  const suffix = filename.split('.').pop()?.toLowerCase() ?? ''
  if (suffix === 'pdf') {
    return { icon: FileText, className: 'text-destructive' }
  }
  if (['xlsx', 'xls', 'csv'].includes(suffix)) {
    return { icon: FileSpreadsheet, className: 'text-success' }
  }
  if (suffix === 'zip') {
    return { icon: FileArchive, className: 'text-warning' }
  }
  if (['docx', 'x83', 'd83', 'x84', 'xml'].includes(suffix)) {
    return { icon: FileCode, className: 'text-primary' }
  }
  return { icon: FileText, className: 'text-muted-foreground' }
}

function DocumentStatus({ document }: { document: TenderDocumentRecord }) {
  if (document.clamav_status !== 'clean') {
    return <Badge variant="destructive">ClamAV {document.clamav_status}</Badge>
  }
  if (document.extraction_status === 'failed') {
    return <Badge variant="warning">Extraction failed</Badge>
  }
  if (document.extraction_status === 'unsupported') {
    return <Badge variant="outline">No text layer</Badge>
  }
  return null
}

function FolderGroup({
  group,
  label,
  documents,
  canEdit,
  onDownload,
  onView,
  downloadingId,
  viewingId,
}: {
  group: DocumentGroup
  label: string
  documents: TenderDocumentRecord[]
  canEdit: boolean
  onDownload: (document: TenderDocumentRecord) => void
  onView: (document: TenderDocumentRecord) => void
  downloadingId: string | null
  viewingId: string | null
}) {
  return (
    <details open className="group rounded-md border border-border">
      <summary className="flex cursor-pointer list-none items-center gap-2 rounded-md px-3 py-2.5 text-sm font-medium hover:bg-accent/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring [&::-webkit-details-marker]:hidden">
        <ChevronDown
          className="h-4 w-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-0 -rotate-90"
          aria-hidden="true"
        />
        <Folder className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        <span className="min-w-0 flex-1 truncate">{label}</span>
        <span className="text-xs font-normal text-muted-foreground">
          {documents.length.toLocaleString('de-DE')} file(s)
        </span>
      </summary>
      {documents.length === 0 ? (
        <p className="border-t border-border px-3 py-3 text-xs text-muted-foreground">
          No files in this group.
        </p>
      ) : (
        <ul className="max-h-80 divide-y divide-border overflow-y-auto border-t border-border">
          {documents.map((document) => {
            const visual = fileVisual(document.filename)
            const Icon = visual.icon
            return (
              <li
                key={document.id}
                className="flex flex-wrap items-center gap-2 px-3 py-2.5 sm:flex-nowrap"
                onDoubleClick={() => onView(document)}
                title="Double-click to preview this document"
              >
                <Icon className={cn('h-4 w-4 shrink-0', visual.className)} aria-hidden="true" />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium" title={document.filename}>
                    {document.filename}
                  </p>
                  <p className="text-[11px] text-muted-foreground">
                    {formatBytes(document.byte_size)} · {document.mime_type}
                  </p>
                </div>
                <DocumentStatus document={document} />
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="ml-auto"
                  disabled={viewingId === document.id}
                  aria-label={`View ${document.filename}`}
                  onClick={() => onView(document)}
                >
                  {viewingId === document.id ? (
                    <Loader2 className="animate-spin" aria-hidden="true" />
                  ) : (
                    <Eye aria-hidden="true" />
                  )}
                  <span className="sr-only sm:not-sr-only">View</span>
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={downloadingId === document.id}
                  aria-label={`Download ${document.filename}`}
                  onClick={() => onDownload(document)}
                >
                  {downloadingId === document.id ? (
                    <Loader2 className="animate-spin" aria-hidden="true" />
                  ) : (
                    <Download aria-hidden="true" />
                  )}
                  <span className="sr-only sm:not-sr-only">Download</span>
                </Button>
              </li>
            )
          })}
        </ul>
      )}
      {group === 'announcement' && canEdit && documents.length === 0 ? (
        <p className="border-t border-border px-3 py-2 text-[11px] text-muted-foreground">
          The official notice PDF has not been fetched yet.
        </p>
      ) : null}
    </details>
  )
}

export function TenderImportantLinksAndDocuments({
  tender,
  canEdit,
  onChanged,
}: {
  tender: Tender
  canEdit: boolean
  onChanged: () => void
}) {
  const queryClient = useQueryClient()
  const fileInput = React.useRef<HTMLInputElement>(null)
  const [downloadingId, setDownloadingId] = React.useState<string | null>(null)
  const [viewing, setViewing] = React.useState<TenderDocumentRecord | null>(null)
  const [viewerSession, setViewerSession] = React.useState(0)
  const openViewer = (document: TenderDocumentRecord): void => {
    setViewerSession((current) => current + 1)
    setViewing(document)
  }
  const [zipping, setZipping] = React.useState(false)
  const [uploadErrors, setUploadErrors] = React.useState<string[]>([])
  const documents = React.useMemo(() => tender.documents ?? [], [tender.documents])
  const cleanDocuments = documents.filter((document) => document.clamav_status === 'clean')
  const announcement = documents.filter((document) => document.document_group === 'announcement')
  const further = documents.filter((document) => document.document_group !== 'announcement')
  const portalUrl = tender.portal_url ?? null
  const procurementUrl = tender.documents_url ?? null
  const emptyStatus = tender.document_access_status ?? 'not_checked'

  const invalidate = (): void => {
    void queryClient.invalidateQueries({ queryKey: ['tender', tender.id] })
    void queryClient.invalidateQueries({ queryKey: ['tenders'] })
    onChanged()
  }

  const fetchDocuments = useMutation({
    mutationFn: () => fetchTenderDocuments(tender.id),
    onSuccess: (result) => {
      const detail =
        result.errors.length > 0
          ? `${result.errors[0]}${result.errors.length > 1 ? ` (+${result.errors.length - 1} more)` : ''}`
          : `${result.documents_fetched} document(s) fetched, ${result.milestones_filled} milestone(s) filled.`
      toast.success('Portal refresh completed', { description: detail })
      invalidate()
    },
    onError: (error) => {
      toast.error('Portal fetch failed', { description: apiErrorMessage(error) })
    },
  })

  const upload = useMutation({
    mutationFn: (files: File[]) => uploadTenderDocuments(tender.id, files),
    onSuccess: (result) => {
      setUploadErrors(result.errors.map((item) => `${item.filename}: ${item.error}`))
      if (result.uploaded.length > 0) {
        toast.success('Tender documents uploaded', {
          description: `${result.uploaded.length} document(s) scanned, stored and parsed.`,
        })
      }
      invalidate()
    },
    onError: (error) => {
      toast.error('Document upload failed', { description: apiErrorMessage(error) })
    },
  })

  const downloadOne = async (document: TenderDocumentRecord): Promise<void> => {
    setDownloadingId(document.id)
    try {
      await downloadTenderDocumentFile(tender.id, document.id, document.filename)
      toast.success('Document downloaded')
    } catch (error) {
      toast.error('Download failed', { description: apiErrorMessage(error) })
    } finally {
      setDownloadingId(null)
    }
  }

  const downloadAll = async (): Promise<void> => {
    setZipping(true)
    try {
      await downloadAllTenderDocuments(tender.id, `${tender.tender_number}-documents.zip`)
      toast.success('Document archive downloaded')
    } catch (error) {
      toast.error('ZIP download failed', { description: apiErrorMessage(error) })
    } finally {
      setZipping(false)
    }
  }

  return (
    <div className="tender-document-shell space-y-4">
      <Card>
        <CardHeader className="pb-3">
          <div className="flex flex-wrap items-center gap-2">
            <Globe className="h-4 w-4 text-primary" aria-hidden="true" />
            <CardTitle>Important Links &amp; Documents</CardTitle>
            <Badge variant={documents.length > 0 ? 'secondary' : 'warning'}>
              {documentCountLabel(documents.length)}
            </Badge>
            <Badge variant={tender.items.length > 0 ? 'secondary' : 'warning'}>
              {positionCountLabel(tender.items.length)}
            </Badge>
          </div>
        </CardHeader>
        <CardContent className="flex flex-wrap gap-2">
          {portalUrl ? (
            <Button asChild variant="default" size="sm">
              <a href={portalUrl} target="_blank" rel="noopener noreferrer">
                <ExternalLink aria-hidden="true" />
                View tender
              </a>
            </Button>
          ) : (
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled
              title="No portal link is stored for this tender."
            >
              <ExternalLink aria-hidden="true" />
              No portal link
            </Button>
          )}
          {procurementUrl ? (
            <Button asChild variant="outline" size="sm">
              <a href={procurementUrl} target="_blank" rel="noopener noreferrer">
                <ExternalLink aria-hidden="true" />
                Procurement documents
              </a>
            </Button>
          ) : (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled
              title="No direct procurement-documents link was found; use the portal notice or upload the files manually."
            >
              <ExternalLink aria-hidden="true" />
              No document URL
            </Button>
          )}
          {emptyStatus === 'portal_login_required' ? (
            <Badge variant="warning" className="self-center">
              Login required
            </Badge>
          ) : null}
          {emptyStatus === 'error' && tender.document_access_reason ? (
            <Badge variant="destructive" className="self-center">
              Portal fetch failed
            </Badge>
          ) : null}
          {tender.document_access_reason ? (
            <p
              data-testid="document-access-reason"
              className="w-full text-xs text-muted-foreground"
            >
              {tender.document_access_reason}
            </p>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-3">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex items-center gap-2">
              <FileText className="h-4 w-4 text-primary" aria-hidden="true" />
              <CardTitle>Tender documents ({documents.length})</CardTitle>
            </div>
            <div className="tender-document-toolbar flex flex-wrap items-center gap-2">
              {canEdit ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={fetchDocuments.isPending}
                  onClick={() => fetchDocuments.mutate()}
                >
                  {fetchDocuments.isPending ? (
                    <Loader2 className="animate-spin" aria-hidden="true" />
                  ) : (
                    <RefreshCw aria-hidden="true" />
                  )}
                  Fetch from portal
                </Button>
              ) : null}
              {canEdit ? (
                <>
                  <input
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
                    {upload.isPending ? (
                      <Loader2 className="animate-spin" aria-hidden="true" />
                    ) : (
                      <UploadCloud aria-hidden="true" />
                    )}
                    Upload
                  </Button>
                </>
              ) : null}
              <Button
                type="button"
                size="sm"
                disabled={cleanDocuments.length === 0 || zipping}
                onClick={() => void downloadAll()}
              >
                {zipping ? (
                  <Loader2 className="animate-spin" aria-hidden="true" />
                ) : (
                  <Download aria-hidden="true" />
                )}
                Download all as ZIP
              </Button>
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          {documents.length > 0 ? (
            <p className="text-[11px] text-muted-foreground">
              Double-click a file, or use <strong>View</strong>, to open it in the in-app viewer
              without downloading it.
            </p>
          ) : null}
          {documents.length === 0 ? (
            <div className="space-y-2 rounded-md border border-dashed border-border p-3 text-sm text-muted-foreground">
              {emptyStatus === 'portal_login_required' ? (
                <p>
                  The portal requires an authenticated login. Open{' '}
                  <strong>Procurement documents</strong> in the portal, download the files, and
                  upload them here.
                </p>
              ) : emptyStatus === 'no_attachments' ? (
                <p>The portal has no public tender attachments. Upload the documents manually.</p>
              ) : emptyStatus === 'error' ? (
                <p>
                  The last portal fetch did not expose public file links. Open{' '}
                  <strong>View tender</strong> or retry <strong>Fetch from portal</strong>, then
                  upload the files manually if the portal requires an account.
                </p>
              ) : (
                <p>No tender documents are available yet.</p>
              )}
              <p className="text-xs">Manual upload accepts ZIP, PDF, Excel, Word and GAEB files.</p>
            </div>
          ) : (
            <>
              <FolderGroup
                group="announcement"
                label="announcement"
                documents={announcement}
                canEdit={canEdit}
                onDownload={(document) => void downloadOne(document)}
                onView={openViewer}
                downloadingId={downloadingId}
                viewingId={viewing?.id ?? null}
              />
              <FolderGroup
                group="further_documents"
                label="Further documents"
                documents={further}
                canEdit={canEdit}
                onDownload={(document) => void downloadOne(document)}
                onView={openViewer}
                downloadingId={downloadingId}
                viewingId={viewing?.id ?? null}
              />
            </>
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
        </CardContent>
      </Card>

      <TenderDocumentViewer
        key={`viewer-${viewerSession}`}
        tenderId={tender.id}
        document={viewing}
        onClose={() => setViewing(null)}
      />
    </div>
  )
}
