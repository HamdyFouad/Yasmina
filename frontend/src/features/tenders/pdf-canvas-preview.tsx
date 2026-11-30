import * as React from 'react'
import type { PDFDocumentProxy } from 'pdfjs-dist'

/**
 * PDF renderer for browsers without a built-in PDF viewer.
 *
 * Chromium/Electron/headless environments expose `navigator.pdfViewerEnabled`
 * as false; pointing an <iframe> at a PDF there *downloads* the file instead of
 * previewing it. Rendering the PDF page to a canvas keeps the preview inside the
 * dialog and powers the same zoom/page controls everywhere.
 */
export function PdfCanvasPreview({
  data,
  page,
  zoom,
  onPageCount,
}: {
  data: Blob
  page: number
  zoom: number
  onPageCount: (count: number) => void
}) {
  const canvasRef = React.useRef<HTMLCanvasElement>(null)
  const [document, setDocument] = React.useState<PDFDocumentProxy | null>(null)
  const [error, setError] = React.useState<string | null>(null)

  React.useEffect(() => {
    let cancelled = false
    let loaded: PDFDocumentProxy | null = null
    void (async () => {
      try {
        const pdfjs = await import('pdfjs-dist')
        const worker = await import('pdfjs-dist/build/pdf.worker.min.mjs?url')
        pdfjs.GlobalWorkerOptions.workerSrc = worker.default
        const bytes = new Uint8Array(await data.arrayBuffer())
        const task = pdfjs.getDocument({ data: bytes })
        loaded = await task.promise
        if (cancelled) {
          await loaded.destroy()
          return
        }
        onPageCount(loaded.numPages)
        setDocument(loaded)
      } catch {
        if (!cancelled) {
          setError('The PDF could not be rendered for preview.')
        }
      }
    })()
    return () => {
      cancelled = true
      setDocument(null)
      void loaded?.destroy()
    }
  }, [data, onPageCount])

  React.useEffect(() => {
    const pdf = document
    const canvas = canvasRef.current
    if (pdf === null || canvas === null) {
      return
    }
    let cancelled = false
    void (async () => {
      try {
        const pdfPage = await pdf.getPage(Math.min(Math.max(page, 1), pdf.numPages))
        if (cancelled) {
          return
        }
        const ratio = window.devicePixelRatio || 1
        const viewport = pdfPage.getViewport({ scale: (zoom / 100) * ratio })
        const context = canvas.getContext('2d')
        if (context === null) {
          return
        }
        canvas.width = Math.floor(viewport.width)
        canvas.height = Math.floor(viewport.height)
        canvas.style.width = `${Math.floor(viewport.width / ratio)}px`
        canvas.style.height = `${Math.floor(viewport.height / ratio)}px`
        await pdfPage.render({ canvasContext: context, viewport, canvas }).promise
      } catch {
        if (!cancelled) {
          setError('The PDF page could not be rendered.')
        }
      }
    })()
    return () => {
      cancelled = true
    }
  }, [document, page, zoom])

  if (error !== null) {
    return (
      <p role="alert" className="p-6 text-sm text-muted-foreground">
        {error}
      </p>
    )
  }

  return (
    <div className="h-full overflow-auto bg-muted/30 p-4">
      <canvas
        ref={canvasRef}
        aria-label={`PDF page ${page}`}
        role="img"
        className="mx-auto block max-w-none bg-white shadow-sm"
      />
    </div>
  )
}
