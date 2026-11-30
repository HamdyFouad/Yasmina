import * as React from 'react'
import { useQuery } from '@tanstack/react-query'
import { Download, ExternalLink, Loader2, Minus, Plus, RotateCcw, X } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { PdfCanvasPreview } from '@/features/tenders/pdf-canvas-preview'
import { apiErrorMessage } from '@/lib/api-error'
import {
  downloadTenderDocumentFile,
  fetchTenderDocumentBlob,
  fetchTenderDocumentPreview,
} from '@/lib/tenders-api'
import { cn } from '@/lib/utils'
import type { TenderDocumentRecord } from '@/types/domain'

const ZOOM_STEPS = [50, 75, 100, 125, 150, 200, 300] as const

function formatBytes(value: number): string {
  if (value < 1024) {
    return `${value} B`
  }
  if (value < 1024 * 1024) {
    return `${(value / 1024).toFixed(1)} KB`
  }
  return `${(value / (1024 * 1024)).toFixed(1)} MB`
}

function nextZoom(current: number, direction: 1 | -1): number {
  if (direction === 1) {
    return ZOOM_STEPS.find((step) => step > current) ?? 300
  }
  return [...ZOOM_STEPS].reverse().find((step) => step < current) ?? 50
}

/**
 * In-app document viewer.
 *
 * The bytes are fetched with the authenticated API client and turned into a
 * blob URL, so PDFs and images render inside the dashboard instead of being
 * pushed to the download shelf. Office, spreadsheet and GAEB files fall back to
 * the text the ingestion pipeline already extracted.
 */
export function TenderDocumentViewer({
  tenderId,
  document,
  onClose,
}: {
  tenderId: string
  document: TenderDocumentRecord | null
  onClose: () => void
}) {
  const dialogRef = React.useRef<HTMLDialogElement>(null)
  const titleId = React.useId()
  const [zoom, setZoom] = React.useState(100)
  const [page, setPage] = React.useState(1)
  const [pdfPageCount, setPdfPageCount] = React.useState<number | null>(null)
  const [downloading, setDownloading] = React.useState(false)
  const nativePdfViewer = React.useMemo(
    () => typeof navigator !== 'undefined' && navigator.pdfViewerEnabled === true,
    [],
  )

  const preview = useQuery({
    queryKey: ['tender-document-preview', tenderId, document?.id ?? ''],
    queryFn: () => fetchTenderDocumentPreview(tenderId, document?.id ?? ''),
    enabled: document !== null,
  })
  const kind = preview.data?.kind
  const binary = useQuery({
    queryKey: ['tender-document-blob', tenderId, document?.id ?? ''],
    queryFn: () => fetchTenderDocumentBlob(tenderId, document?.id ?? ''),
    enabled: document !== null && (kind === 'pdf' || kind === 'image'),
    staleTime: 5 * 60 * 1000,
  })

  const objectUrl = React.useMemo(() => {
    if (binary.data === undefined) {
      return null
    }
    return URL.createObjectURL(binary.data)
  }, [binary.data])
  React.useEffect(
    () => () => {
      if (objectUrl !== null) {
        URL.revokeObjectURL(objectUrl)
      }
    },
    [objectUrl],
  )

  React.useEffect(() => {
    const dialog = dialogRef.current
    if (dialog === null) {
      return
    }
    if (document !== null && !dialog.open) {
      dialog.showModal()
    } else if (document === null && dialog.open) {
      dialog.close()
    }
  }, [document])

  const handleDownload = async (): Promise<void> => {
    if (document === null) {
      return
    }
    setDownloading(true)
    try {
      await downloadTenderDocumentFile(tenderId, document.id, document.filename)
    } finally {
      setDownloading(false)
    }
  }

  const openInNewTab = (): void => {
    if (objectUrl === null) {
      return
    }
    window.open(objectUrl, '_blank', 'noopener,noreferrer')
  }

  const renderBody = (): React.ReactNode => {
    if (preview.isLoading) {
      return (
        <div className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="animate-spin" aria-hidden="true" />
          Preparing preview…
        </div>
      )
    }
    if (preview.isError) {
      return (
        <div role="alert" className="space-y-1 p-6 text-sm">
          <p className="font-medium">The file could not be prepared for viewing</p>
          <p className="text-xs text-muted-foreground">{apiErrorMessage(preview.error)}</p>
        </div>
      )
    }
    if (kind === 'pdf' || kind === 'image') {
      if (binary.isLoading) {
        return (
          <div className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="animate-spin" aria-hidden="true" />
            Loading file…
          </div>
        )
      }
      if (binary.isError) {
        return (
          <div role="alert" className="space-y-1 p-6 text-sm">
            <p className="font-medium">The file could not be loaded</p>
            <p className="text-xs text-muted-foreground">{apiErrorMessage(binary.error)}</p>
          </div>
        )
      }
      if (binary.data === undefined) {
        return (
          <p className="p-6 text-sm text-muted-foreground">This file cannot be rendered in place.</p>
        )
      }
      if (kind === 'pdf') {
        if (nativePdfViewer) {
          return (
            <iframe
              title={`${preview.data?.filename ?? 'Document'} preview`}
              src={`${objectUrl}#page=${page}&zoom=${zoom}`}
              className="h-full w-full border-0 bg-white"
            />
          )
        }
        return (
          <PdfCanvasPreview
            data={binary.data}
            page={page}
            zoom={zoom}
            onPageCount={setPdfPageCount}
          />
        )
      }
      if (objectUrl === null) {
        return (
          <p className="p-6 text-sm text-muted-foreground">This image cannot be rendered in place.</p>
        )
      }
      return (
        <div className="h-full overflow-auto bg-muted/30 p-4">
          <img
            src={objectUrl}
            alt={preview.data?.filename ?? 'Tender document'}
            className="mx-auto origin-top-left rounded-sm bg-white shadow-sm"
            style={{ transform: `scale(${zoom / 100})` }}
          />
        </div>
      )
    }
    if (kind === 'text') {
      return (
        <div className="flex h-full flex-col">
          <div className="flex-1 overflow-auto bg-muted/30 p-4">
            <pre className="whitespace-pre-wrap break-words font-mono text-xs leading-relaxed">
              {preview.data?.text}
            </pre>
          </div>
          {preview.data?.text_truncated === true ? (
            <p className="border-t border-border px-4 py-2 text-xs text-muted-foreground">
              Extracted text is truncated for preview. Download the file to read it in full.
            </p>
          ) : null}
        </div>
      )
    }
    return (
      <div className="space-y-1 p-6 text-sm">
        <p className="font-medium">No in-app preview is available for this file type</p>
        <p className="text-xs text-muted-foreground">
          Download the file, or open it in its native application.
        </p>
      </div>
    )
  }

  const showPdfControls = kind === 'pdf' && objectUrl !== null
  const showZoomControls = (kind === 'pdf' || kind === 'image') && objectUrl !== null

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      onClose={onClose}
      className="h-[min(92vh,60rem)] w-[min(96vw,72rem)] max-w-none rounded-lg border border-border bg-card p-0 text-card-foreground shadow-2xl backdrop:bg-slate-950/60"
    >
      <div className="flex h-full flex-col">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border p-4">
          <div className="min-w-0">
            <h1 id={titleId} className="truncate text-base font-semibold tracking-tight">
              {document?.filename ?? 'Tender document'}
            </h1>
            {preview.data !== undefined ? (
              <p className="text-[11px] text-muted-foreground">
                {formatBytes(preview.data.document.byte_size)} · {preview.data.mime_type} ·{' '}
                {preview.data.kind} preview
              </p>
            ) : null}
          </div>
          <div className="flex flex-wrap items-center gap-1">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={objectUrl === null}
              onClick={openInNewTab}
            >
              <ExternalLink aria-hidden="true" />
              Open in new tab
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={downloading}
              onClick={() => void handleDownload()}
            >
              {downloading ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Download aria-hidden="true" />}
              Download
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              autoFocus
              aria-label="Close document viewer"
              onClick={() => dialogRef.current?.close()}
            >
              <X aria-hidden="true" />
            </Button>
          </div>
        </div>

        {showZoomControls ? (
          <div className="flex flex-wrap items-center gap-1 border-b border-border px-4 py-1.5 text-xs">
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label="Zoom out"
              onClick={() => setZoom((current) => nextZoom(current, -1))}
            >
              <Minus aria-hidden="true" />
            </Button>
            <span className="w-12 text-center tabular-nums" aria-live="polite">
              {zoom}%
            </span>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label="Zoom in"
              onClick={() => setZoom((current) => nextZoom(current, 1))}
            >
              <Plus aria-hidden="true" />
            </Button>
            {zoom !== 100 ? (
              <Button type="button" variant="ghost" size="sm" onClick={() => setZoom(100)}>
                <RotateCcw aria-hidden="true" />
                Reset
              </Button>
            ) : null}
            {showPdfControls ? (
              <div className="ml-auto flex items-center gap-1">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={page <= 1}
                  onClick={() => setPage((current) => Math.max(1, current - 1))}
                >
                  Previous page
                </Button>
                <span className="text-muted-foreground">
                  Page {pdfPageCount !== null ? `of ${pdfPageCount}` : ''}
                </span>
                <input
                  type="number"
                  min={1}
                  max={pdfPageCount ?? undefined}
                  value={page}
                  onChange={(event) => setPage(Math.max(1, Number(event.target.value) || 1))}
                  aria-label="Page number"
                  className="h-7 w-16 rounded-md border border-input bg-transparent px-2 text-center tabular-nums"
                />
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={pdfPageCount !== null && page >= pdfPageCount}
                  onClick={() => setPage((current) => current + 1)}
                >
                  Next page
                </Button>
              </div>
            ) : null}
          </div>
        ) : null}

        <div className={cn('min-h-0 flex-1', kind === 'text' ? 'flex' : '')}>{renderBody()}</div>
      </div>
    </dialog>
  )
}
