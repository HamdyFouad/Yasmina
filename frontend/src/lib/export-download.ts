import { api } from '@/lib/api-client'
import { LONG_RUNNING_REQUEST_TIMEOUT_MS } from '@/lib/env'

export type ExportFormat = 'xlsx' | 'pdf'

const FALLBACK_EXTENSIONS: Record<ExportFormat, string> = {
  xlsx: 'xlsx',
  pdf: 'pdf',
}

function fallbackFilename(base: string, format: ExportFormat): string {
  const today = new Date().toISOString().slice(0, 10)
  return `${base}-${today}.${FALLBACK_EXTENSIONS[format]}`
}

function filenameFromDisposition(
  disposition: string | undefined,
  base: string,
  format: ExportFormat,
): string {
  if (disposition === undefined) return fallbackFilename(base, format)
  const match = /filename="?([^";]+)"?/i.exec(disposition)
  return match?.[1] ?? fallbackFilename(base, format)
}

/**
 * Download a server-generated export as a Blob.
 *
 * The API sets Content-Disposition; the server filename is preferred so the
 * date in the download matches the export metadata.
 */
export async function downloadExport(
  path: string,
  params: Record<string, string | number | boolean | string[] | undefined>,
  format: ExportFormat,
  baseFilename: string,
): Promise<void> {
  const response = await api.get<Blob>(path, {
    params: { ...params, format },
    responseType: 'blob',
    timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS,
  })
  const blob = response.data
  const filename = filenameFromDisposition(
    response.headers['content-disposition'],
    baseFilename,
    format,
  )
  const objectUrl = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = objectUrl
  anchor.download = filename
  anchor.rel = 'noopener'
  document.body.append(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1_000)
}
