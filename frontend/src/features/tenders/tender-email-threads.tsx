import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Inbox, Loader2, Mail, MailOpen, Reply, Send } from 'lucide-react'
import { toast } from 'sonner'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { useAuth } from '@/features/auth/auth-context'
import { EmailAttachments } from '@/features/email-accounts/email-attachments'
import { EmailMessageReader } from '@/features/email-accounts/email-message-reader'
import { EmailQuoteCard } from '@/features/email-accounts/email-quote-card'
import { useAutoEmailSync } from '@/features/email-accounts/use-auto-email-sync'
import { apiErrorMessage } from '@/lib/api-error'
import { fetchEmailAccounts, fetchEmailMessages, sendEmail } from '@/lib/email-accounts-api'
import type { EmailMessage } from '@/types/email'

const DATE_FORMAT = new Intl.DateTimeFormat('de-DE', {
  dateStyle: 'medium',
  timeStyle: 'short',
})

function formatTimestamp(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : DATE_FORMAT.format(date)
}

function ReplyForm({
  message,
  accountId,
  onSent,
}: {
  message: EmailMessage
  accountId: string
  onSent: () => void
}) {
  const recipient =
    message.direction === 'inbound' ? message.from_email : (message.to_emails[0] ?? '')
  const [subject, setSubject] = React.useState(
    message.subject.toLowerCase().startsWith('re:')
      ? message.subject
      : `Re: ${message.subject}`,
  )
  const [body, setBody] = React.useState('')
  const [error, setError] = React.useState<string | null>(null)
  const mutation = useMutation({
    mutationFn: () =>
      sendEmail(accountId, {
        to_emails: [recipient],
        subject,
        body_text: body,
        reply_to_message_id: message.id,
        tender_id: message.matched_tender_id ?? undefined,
      }),
    onSuccess: () => {
      setBody('')
      setError(null)
      toast.success('Reply sent via Zoho Mail')
      onSent()
    },
    onError: (mutationError) => {
      setError(apiErrorMessage(mutationError))
    },
  })

  return (
    <form
      className="mt-3 space-y-3 rounded-md border border-border bg-muted/20 p-3"
      onSubmit={(event) => {
        event.preventDefault()
        mutation.mutate()
      }}
      aria-label={`Reply to ${message.subject}`}
    >
      <div className="space-y-1.5">
        <Label htmlFor={`reply-to-${message.id}`}>To</Label>
        <Input id={`reply-to-${message.id}`} value={recipient} readOnly />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor={`reply-subject-${message.id}`}>Subject</Label>
        <Input
          id={`reply-subject-${message.id}`}
          value={subject}
          onChange={(event) => setSubject(event.target.value)}
          required
          maxLength={500}
        />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor={`reply-body-${message.id}`}>Message</Label>
        <Textarea
          id={`reply-body-${message.id}`}
          value={body}
          onChange={(event) => setBody(event.target.value)}
          required
          rows={4}
        />
      </div>
      {error !== null ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
      <div className="flex justify-end gap-2">
        <Button type="submit" size="sm" disabled={mutation.isPending}>
          {mutation.isPending ? (
            <Loader2 className="animate-spin" aria-hidden="true" />
          ) : (
            <Send aria-hidden="true" />
          )}
          Send reply
        </Button>
      </div>
    </form>
  )
}

export function TenderEmailThreads({ tenderId }: { tenderId: string }) {
  const queryClient = useQueryClient()
  const { hasRole } = useAuth()
  const canReply = hasRole('admin', 'sales')
  useAutoEmailSync(canReply)
  const query = useQuery({
    queryKey: ['email-messages', 'tender', tenderId],
    queryFn: () => fetchEmailMessages({ tenderId, limit: 50 }),
    enabled: tenderId.length > 0,
  })
  const accountsQuery = useQuery({
    queryKey: ['email-accounts'],
    queryFn: fetchEmailAccounts,
    enabled: canReply,
  })
  const accounts = accountsQuery.data?.accounts ?? []
  const activeAccount =
    accounts.find((account) => account.is_default_sender && account.status === 'active') ??
    accounts.find((account) => account.status === 'active') ??
    accounts[0]
  const messages = query.data?.messages ?? []
  const [readerMessage, setReaderMessage] = React.useState<EmailMessage | null>(null)

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="flex items-center gap-2">
            <Mail className="h-4 w-4 text-primary" aria-hidden="true" />
            Supplier email threads
          </CardTitle>
          <Badge variant="outline">{query.data?.count ?? 0} message(s)</Badge>
        </div>
      </CardHeader>
      <CardContent>
        {query.isLoading ? (
          <p className="text-sm text-muted-foreground">Loading linked messages…</p>
        ) : query.isError ? (
          <p role="alert" className="text-sm text-destructive">
            {apiErrorMessage(query.error)}
          </p>
        ) : messages.length === 0 ? (
          <p className="rounded-md border border-dashed border-border p-3 text-sm text-muted-foreground">
            <Inbox className="mb-2 h-4 w-4" aria-hidden="true" />
            No supplier email replies are linked to this tender yet. Connect Zoho Mail in Email
            Accounts and sync the mailbox; RFQs sent through Yasmina link replies automatically.
          </p>
        ) : (
          <ul className="space-y-3">
            {messages.map((message) => (
              <li key={message.id} className="rounded-md border border-border p-3">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold">{message.subject || '(no subject)'}</p>
                    <p className="truncate text-xs text-muted-foreground">
                      {message.from_name ?? message.from_email} · {message.from_email}
                    </p>
                  </div>
                  <time className="text-xs text-muted-foreground" dateTime={message.received_at}>
                    {formatTimestamp(message.received_at)}
                  </time>
                </div>
                <p className="mt-2 line-clamp-2 text-sm text-muted-foreground">{message.snippet}</p>
                <EmailAttachments message={message} className="mt-2" />
                <EmailQuoteCard message={message} />
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => setReaderMessage(message)}
                  >
                    <MailOpen aria-hidden="true" />
                    Read full message
                  </Button>
                </div>
                {canReply && (message.account_id ?? activeAccount?.id) !== undefined ? (
                  <details className="mt-3">
                    <summary className="flex cursor-pointer list-none items-center gap-1 text-xs font-medium text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring [&::-webkit-details-marker]:hidden">
                      <Reply className="h-3.5 w-3.5" aria-hidden="true" />
                      Reply via Zoho Mail
                    </summary>
                    <ReplyForm
                      message={message}
                      accountId={message.account_id ?? activeAccount?.id ?? ''}
                      onSent={() => {
                        void queryClient.invalidateQueries({
                          queryKey: ['email-messages', 'tender', tenderId],
                        })
                        void queryClient.invalidateQueries({ queryKey: ['email-messages'] })
                      }}
                    />
                  </details>
                ) : null}
              </li>
            ))}
          </ul>
        )}
        {readerMessage !== null ? (
          <EmailMessageReader
            message={readerMessage}
            onClose={() => setReaderMessage(null)}
          />
        ) : null}
      </CardContent>
    </Card>
  )
}
