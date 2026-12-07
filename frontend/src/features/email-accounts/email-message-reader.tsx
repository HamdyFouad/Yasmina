import { MailOpen } from 'lucide-react'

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
import { EmailAttachments } from '@/features/email-accounts/email-attachments'
import type { EmailMessage } from '@/types/email'

function formatTimestamp(value: string | null): string {
  if (value === null) return '—'
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return value
  return parsed.toLocaleString('de-DE', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function addressList(value: string[]): string {
  return value.length > 0 ? value.join(', ') : '—'
}

export function EmailMessageReader({
  message,
  onClose,
}: {
  message: EmailMessage
  onClose: () => void
}) {
  const body = (message.body_text ?? '').trim() || message.snippet || '(no message body)'
  const attachments = message.attachments ?? []
  const quoteExtracted = message.quote_parse_status === 'extracted'

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle className="break-words">
            {message.subject || '(no subject)'}
          </DialogTitle>
          <DialogDescription>
            {message.direction === 'inbound' ? 'Inbound' : 'Outbound'} ·{' '}
            {formatTimestamp(message.received_at)} ·{' '}
            {body.length.toLocaleString('de-DE')} characters
            {attachments.length > 0
              ? ` · ${attachments.length.toLocaleString('de-DE')} attachment(s)`
              : ''}
          </DialogDescription>
        </DialogHeader>

        <dl className="grid gap-2 rounded-md border border-border bg-muted/20 p-3 text-xs sm:grid-cols-2">
          <div className="min-w-0">
            <dt className="font-medium text-muted-foreground">From</dt>
            <dd className="break-words">
              {message.from_name !== null ? `${message.from_name} · ` : ''}
              {message.from_email}
            </dd>
          </div>
          <div className="min-w-0">
            <dt className="font-medium text-muted-foreground">To</dt>
            <dd className="break-words">{addressList(message.to_emails)}</dd>
          </div>
          {message.cc_emails.length > 0 ? (
            <div className="min-w-0 sm:col-span-2">
              <dt className="font-medium text-muted-foreground">Cc</dt>
              <dd className="break-words">{addressList(message.cc_emails)}</dd>
            </div>
          ) : null}
          <div className="flex flex-wrap items-center gap-1.5 sm:col-span-2">
            {message.matched_supplier_name !== null ? (
              <Badge variant="success">Supplier: {message.matched_supplier_name}</Badge>
            ) : null}
            {message.matched_tender_number !== null ? (
              <Badge variant="outline">Tender: {message.matched_tender_number}</Badge>
            ) : null}
            <Badge variant={quoteExtracted ? 'success' : 'outline'}>
              {quoteExtracted ? 'Quote extracted' : 'No quote found'}
            </Badge>
          </div>
        </dl>

        <section
          aria-label="Full message body"
          tabIndex={0}
          className="max-h-[50vh] overflow-y-auto rounded-md border border-border bg-card p-4 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <p className="whitespace-pre-wrap break-words text-sm">{body}</p>
        </section>

        <EmailAttachments message={message} />

        <DialogFooter>
          <Button type="button" onClick={onClose}>
            <MailOpen aria-hidden="true" />
            Close reader
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
