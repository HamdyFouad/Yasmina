import * as React from 'react'
import { useQuery } from '@tanstack/react-query'
import { Download, Eye, Loader2, Paperclip } from 'lucide-react'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { apiErrorMessage } from '@/lib/api-error'
import { fetchEmailAttachment } from '@/lib/email-accounts-api'
import { cn } from '@/lib/utils'
import type {
  EmailAttachment,
  EmailAttachmentTextStatus,
  EmailMessage,
} from '@/types/email'

const TEXT_STATUS_LABELS: Record<EmailAttachmentTextStatus, string> = {
  extracted: 'Text extracted',
  no_text: 'No text layer',
  unsupported: 'Preview only',
  failed: 'Text extraction failed',
  quarantined: 'Scan blocked',
  too_large: 'Too large',
  download_failed: 'Download failed',
  not_attempted: 'Not parsed',
}

type Tone = 'default' | 'secondary' | 'success' | 'warning' | 'destructive'

function statusTone(status: EmailAttachmentTextStatus): Tone {
  if (status === 'extracted') return 'success'
  if (status === 'quarantined') return 'destructive'
  if (status === 'unsupported') return 'secondary'
  return 'warning'
}

function formatSize(bytes: number | null): string {
  if (bytes === null || !Number.isFinite(bytes)) return ''
  if (bytes < 1024) return `${bytes.toLocaleString('de-DE')} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toLocaleString('de-DE', { maximumFractionDigits: 1 })} KB`
  return `${(bytes / (1024 * 1024)).toLocaleString('de-DE', { maximumFractionDigits: 1 })} MB`
}

function fileKind(attachment: EmailAttachment): string {
  const name = attachment.filename.toLowerCase()
  if (attachment.content_type === 'application/pdf' || name.endsWith('.pdf')) return 'PDF'
  if (attachment.content_type.startsWith('image/')) return 'Image'
  if (attachment.content_type.startsWith('text/')) return 'Text'
  if (name.endsWith('.xlsx') || name.endsWith('.xls')) return 'Excel'
  if (name.endsWith('.docx')) return 'Word'
  const extension = name.includes('.') ? name.split('.').pop() : null
  return extension ? extension.toUpperCase() : 'File'
}

function isPdf(attachment: EmailAttachment): boolean {
  return attachment.content_type === 'application/pdf' || attachment.filename.toLowerCase().endsWith('.pdf')
}

function isImage(attachment: EmailAttachment): boolean {
  return attachment.content_type.startsWith('image/')
}

function textLikeContentType(contentType: string): boolean {
  return (
    contentType.startsWith('text/') ||
    contentType === 'application/json' ||
    contentType === 'application/csv'
  )
}

function isTextLike(attachment: EmailAttachment): boolean {
  return textLikeContentType(attachment.content_type)
}

export function EmailAttachmentViewer({
  message,
  attachment,
  onClose,
}: {
  message: EmailMessage
  attachment: EmailAttachment
  onClose: () => void
}) {
  const attachmentQuery = useQuery({
    queryKey: ['email-attachment', message.id, attachment.attachment_id],
    queryFn: () => fetchEmailAttachment(message.id, attachment),
    retry: false,
    staleTime: 60_000,
  })
  const [textPreview, setTextPreview] = React.useState<string | null>(null)
  const blob = attachmentQuery.data?.blob ?? null
  const contentType = attachmentQuery.data?.contentType ?? attachment.content_type
  const textMode = textLikeContentType(contentType)

  const objectUrl = React.useMemo(() => {
    if (blob === null || textMode) return null
    return URL.createObjectURL(blob)
  }, [blob, textMode])

  React.useEffect(() => {
    if (objectUrl === null) return
    return () => URL.revokeObjectURL(objectUrl)
  }, [objectUrl])

  React.useEffect(() => {
    if (blob === null || !textMode) return
    let cancelled = false
    void blob.text().then((value) => {
      if (!cancelled) setTextPreview(value.slice(0, 200_000))
    })
    return () => {
      cancelled = true
    }
  }, [blob, textMode])

  const handleDownload = (): void => {
    if (attachmentQuery.data === undefined) return
    const url = URL.createObjectURL(attachmentQuery.data.blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = attachmentQuery.data.filename
    document.body.append(anchor)
    anchor.click()
    anchor.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1_000)
  }

  const previewable = isPdf(attachment) || isImage(attachment) || isTextLike(attachment)

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="sm:max-w-4xl">
        <DialogHeader>
          <DialogTitle className="break-words">{attachment.filename}</DialogTitle>
          <DialogDescription>
            {fileKind(attachment)}
            {attachment.size !== null ? ` · ${formatSize(attachment.size)}` : ''} ·{' '}
            {TEXT_STATUS_LABELS[attachment.text_status]}
            {attachment.text_chars > 0
              ? ` (${attachment.text_chars.toLocaleString('de-DE')} characters)`
              : ''}
          </DialogDescription>
        </DialogHeader>

        {attachmentQuery.isLoading ? (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            Loading attachment…
          </p>
        ) : null}

        {attachmentQuery.isError ? (
          <div role="alert" className="rounded-md border border-destructive/40 bg-destructive/5 p-3">
            <p className="text-sm font-medium text-destructive">Attachment could not be opened</p>
            <p className="mt-1 text-xs text-muted-foreground">
              {apiErrorMessage(attachmentQuery.error)}
            </p>
          </div>
        ) : null}

        {objectUrl !== null && isPdf(attachment) ? (
          <iframe
            title={`Preview of ${attachment.filename}`}
            src={objectUrl}
            className="h-[65vh] w-full rounded-md border border-border bg-background"
          />
        ) : null}

        {objectUrl !== null && isImage(attachment) ? (
          <div className="max-h-[65vh] overflow-auto rounded-md border border-border bg-muted/20 p-2">
            <img
              src={objectUrl}
              alt={`Preview of ${attachment.filename}`}
              className="mx-auto max-h-[60vh] w-auto"
            />
          </div>
        ) : null}

        {textMode && textPreview !== null ? (
          <pre className="max-h-[65vh] overflow-auto whitespace-pre-wrap break-words rounded-md border border-border bg-muted/20 p-3 text-xs">
            {textPreview || '(empty attachment)'}
          </pre>
        ) : null}

        {!previewable && attachmentQuery.isSuccess ? (
          <p className="rounded-md border border-dashed border-border p-4 text-sm text-muted-foreground">
            This file type cannot be previewed in the browser. Download it to open it with a
            desktop application.
          </p>
        ) : null}

        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            onClick={handleDownload}
            disabled={!attachmentQuery.isSuccess}
          >
            <Download aria-hidden="true" />
            Download
          </Button>
          <Button type="button" onClick={onClose}>
            Close preview
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function EmailAttachments({
  message,
  className,
}: {
  message: EmailMessage
  className?: string
}) {
  const attachments = message.attachments ?? []
  const [active, setActive] = React.useState<EmailAttachment | null>(null)
  if (attachments.length === 0) return null
  const problems = attachments.filter((attachment) => attachment.error !== null)

  return (
    <div className={cn('space-y-2', className)}>
      <ul className="flex flex-wrap gap-2" aria-label={`${attachments.length} attachment(s)`}>
        {attachments.map((attachment) => (
          <li
            key={attachment.attachment_id}
            className="flex min-w-0 flex-wrap items-center gap-2 rounded-md border border-border bg-card px-2.5 py-1.5"
          >
            <Paperclip className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
            <span className="max-w-[16rem] truncate text-xs font-medium" title={attachment.filename}>
              {attachment.filename}
            </span>
            <Badge variant="outline">{fileKind(attachment)}</Badge>
            {attachment.size !== null ? (
              <span className="text-xs text-muted-foreground">{formatSize(attachment.size)}</span>
            ) : null}
            <Badge variant={statusTone(attachment.text_status)}>
              {TEXT_STATUS_LABELS[attachment.text_status]}
              {attachment.text_chars > 0
                ? ` · ${attachment.text_chars.toLocaleString('de-DE')} chars`
                : ''}
            </Badge>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              aria-label={`View ${attachment.filename}`}
              onClick={() => setActive(attachment)}
            >
              <Eye aria-hidden="true" />
              View
            </Button>
          </li>
        ))}
      </ul>
      {problems.length > 0 ? (
        <ul className="space-y-0.5 text-xs text-muted-foreground">
          {problems.slice(0, 3).map((attachment) => (
            <li key={`${attachment.attachment_id}-error`} className="break-words">
              {attachment.error}
            </li>
          ))}
        </ul>
      ) : null}
      {active !== null ? (
        <EmailAttachmentViewer
          message={message}
          attachment={active}
          onClose={() => setActive(null)}
        />
      ) : null}
    </div>
  )
}
