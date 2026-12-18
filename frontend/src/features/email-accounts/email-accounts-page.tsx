import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  CheckCircle2,
  Copy,
  ExternalLink,
  Inbox,
  Loader2,
  Mail,
  MailOpen,
  Paperclip,
  RefreshCw,
  Reply,
  Send,
  ShieldCheck,
  Unplug,
} from 'lucide-react'
import { useSearchParams } from 'react-router-dom'
import { toast } from 'sonner'

import { PageHeader } from '@/components/page-header'
import { TablePagination } from '@/components/table-pagination'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { EmailAttachments } from '@/features/email-accounts/email-attachments'
import { EmailMessageReader } from '@/features/email-accounts/email-message-reader'
import { EmailQuoteCard } from '@/features/email-accounts/email-quote-card'
import { NativeEmailDialog } from '@/features/email-accounts/native-email-dialog'
import { useAutoEmailSync } from '@/features/email-accounts/use-auto-email-sync'
import { useAuth } from '@/features/auth/auth-context'
import { apiErrorMessage } from '@/lib/api-error'
import {
  authorizeZohoMail,
  disconnectEmailAccount,
  fetchEmailAccounts,
  fetchEmailMessages,
  markEmailRead,
  sendEmail,
  syncEmailAccount,
} from '@/lib/email-accounts-api'
import { cn } from '@/lib/utils'
import type {
  ConnectedEmailAccount,
  EmailMessage,
  EmailSendInput,
} from '@/types/email'

const MESSAGE_FILTERS = [
  { id: 'all', label: 'All' },
  { id: 'inbound', label: 'Inbound' },
  { id: 'supplier', label: 'Supplier replies' },
  { id: 'linked', label: 'Linked to tender' },
  { id: 'unlinked', label: 'Unlinked' },
] as const

type MessageFilter = (typeof MESSAGE_FILTERS)[number]['id']

const MAILBOX_PAGE_SIZE = 100
const ALL_ACCOUNTS_ID = '__all__'

function isMessageFilter(value: string | null): value is MessageFilter {
  return MESSAGE_FILTERS.some((item) => item.id === value)
}

const DATE_FORMAT = new Intl.DateTimeFormat('de-DE', {
  dateStyle: 'medium',
  timeStyle: 'short',
})

function formatTimestamp(value: string | null): string {
  if (!value) {
    return 'Never'
  }
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : DATE_FORMAT.format(date)
}

function accountTone(status: string): 'success' | 'warning' | 'destructive' | 'secondary' {
  if (status === 'active') return 'success'
  if (status === 'reauth_required') return 'warning'
  if (status === 'disconnected') return 'destructive'
  return 'secondary'
}

function AccountStatusBadge({ status }: { status: string }) {
  return (
    <Badge variant={accountTone(status)}>
      {status === 'reauth_required' ? 'Needs re-auth' : status === 'active' ? 'Active' : status}
    </Badge>
  )
}

function SendEmailDialog({
  open,
  account,
  replyMessage,
  tenderId,
  onClose,
}: {
  open: boolean
  account: ConnectedEmailAccount | undefined
  replyMessage: EmailMessage | null
  tenderId?: string
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const initialTo =
    replyMessage !== null
      ? replyMessage.direction === 'inbound'
        ? replyMessage.from_email
        : replyMessage.to_emails[0] ?? ''
      : account?.email_address ?? ''
  const [to, setTo] = React.useState(initialTo)
  const [cc, setCc] = React.useState('')
  const [subject, setSubject] = React.useState(
    replyMessage !== null
      ? replyMessage.subject.toLowerCase().startsWith('re:')
        ? replyMessage.subject
        : `Re: ${replyMessage.subject}`
      : 'Yasmina Zoho Mail test',
  )
  const [body, setBody] = React.useState(
    replyMessage !== null
      ? ''
      : 'This is a test email sent from Yasmina through the connected Zoho Mail account.',
  )
  const [error, setError] = React.useState<string | null>(null)

  const mutation = useMutation({
    mutationFn: async (input: EmailSendInput) => {
      if (account === undefined) {
        throw new Error('No connected account is selected')
      }
      return sendEmail(account.id, input)
    },
    onSuccess: () => {
      toast.success(replyMessage ? 'Reply sent' : 'Email sent')
      void queryClient.invalidateQueries({ queryKey: ['email-messages'] })
      onClose()
    },
    onError: (mutationError) => {
      setError(apiErrorMessage(mutationError))
    },
  })

  const submit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    setError(null)
    const toEmails = to
      .split(',')
      .map((value) => value.trim())
      .filter(Boolean)
    const ccEmails = cc
      .split(',')
      .map((value) => value.trim())
      .filter(Boolean)
    if (toEmails.length === 0) {
      setError('At least one recipient is required.')
      return
    }
    mutation.mutate({
      to_emails: toEmails,
      cc_emails: ccEmails,
      subject,
      body_text: body,
      reply_to_message_id: replyMessage?.id,
      tender_id: replyMessage?.matched_tender_id ?? tenderId,
    })
  }

  return (
    <NativeEmailDialog
      open={open}
      title={replyMessage ? 'Reply via Zoho Mail' : 'Send test email'}
      onClose={onClose}
    >
      <form className="space-y-4" onSubmit={submit} aria-label="Send email">
        <div className="space-y-1.5">
          <Label htmlFor="email-to">To</Label>
          <Input
            id="email-to"
            name="to"
            type="text"
            autoComplete="off"
            spellCheck={false}
            required
            value={to}
            onChange={(event) => setTo(event.target.value)}
            placeholder="supplier@example.com"
            autoFocus
            aria-describedby={error ? 'email-send-error' : undefined}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="email-cc">CC (optional)</Label>
          <Input
            id="email-cc"
            name="cc"
            type="text"
            autoComplete="off"
            spellCheck={false}
            value={cc}
            onChange={(event) => setCc(event.target.value)}
            placeholder="Copy recipients separated by commas"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="email-subject">Subject</Label>
          <Input
            id="email-subject"
            name="subject"
            required
            maxLength={500}
            value={subject}
            onChange={(event) => setSubject(event.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="email-body">Message</Label>
          <Textarea
            id="email-body"
            name="body"
            required
            rows={7}
            value={body}
            onChange={(event) => setBody(event.target.value)}
          />
        </div>
        {error !== null ? (
          <p id="email-send-error" role="alert" className="text-sm text-destructive">
            {error}
          </p>
        ) : null}
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={mutation.isPending}>
            {mutation.isPending ? (
              <Loader2 className="animate-spin" aria-hidden="true" />
            ) : (
              <Send aria-hidden="true" />
            )}
            Send email
          </Button>
        </div>
      </form>
    </NativeEmailDialog>
  )
}

function DisconnectDialog({
  open,
  account,
  onClose,
}: {
  open: boolean
  account: ConnectedEmailAccount | undefined
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const mutation = useMutation({
    mutationFn: async () => {
      if (account === undefined) {
        throw new Error('No account selected')
      }
      return disconnectEmailAccount(account.id)
    },
    onSuccess: () => {
      toast.success('Zoho Mail disconnected')
      void queryClient.invalidateQueries({ queryKey: ['email-accounts'] })
      void queryClient.invalidateQueries({ queryKey: ['email-messages'] })
      onClose()
    },
    onError: (error) => {
      toast.error('Disconnect failed', { description: apiErrorMessage(error) })
    },
  })

  return (
    <NativeEmailDialog open={open} title="Disconnect Zoho Mail?" onClose={onClose}>
      <div className="space-y-4">
        <p className="text-sm text-muted-foreground">
          Yasmina will revoke the Zoho token where possible and delete the connected account and its
          synced message cache. Existing tender/email links are removed with the messages.
        </p>
        {account !== undefined ? (
          <p className="rounded-md border border-border bg-muted/40 px-3 py-2 text-sm">
            {account.email_address}
          </p>
        ) : null}
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button type="button" variant="outline" autoFocus onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="destructive"
            disabled={mutation.isPending}
            onClick={() => mutation.mutate()}
          >
            {mutation.isPending ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Unplug aria-hidden="true" />}
            Disconnect account
          </Button>
        </div>
      </div>
    </NativeEmailDialog>
  )
}

function SetupGuide({ redirectUri }: { redirectUri: string }) {
  const copyRedirect = async (): Promise<void> => {
    try {
      await navigator.clipboard.writeText(redirectUri)
      toast.success('Redirect URI copied')
    } catch {
      toast.error('Could not copy the redirect URI')
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <ShieldCheck className="h-4 w-4 text-primary" aria-hidden="true" />
          Connect Zoho Mail (EU)
        </CardTitle>
        <CardDescription>
          Yasmina uses Zoho OAuth2. You authorize on Zoho&apos;s official screen; no mailbox password
          is ever entered into Yasmina.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        <ol className="list-decimal space-y-2 pl-5 text-muted-foreground">
          <li>
            Open{' '}
            <a
              className="font-medium text-primary underline underline-offset-2"
              href="https://api-console.zoho.eu"
              target="_blank"
              rel="noopener noreferrer"
            >
              api-console.zoho.eu
            </a>{' '}
            and create a Server-based Application.
          </li>
          <li>
            Add this exact redirect URI:{' '}
            <code className="rounded bg-muted px-1.5 py-0.5 text-xs">{redirectUri}</code>
          </li>
          <li>
            Copy the Client ID and Client Secret into <code>ZOHO_OAUTH_CLIENT_ID</code> and{' '}
            <code>ZOHO_OAUTH_CLIENT_SECRET</code>, then restart the API.
          </li>
          <li>Return here and click “Connect Zoho Mail (EU)”.</li>
        </ol>
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="outline" size="sm" onClick={() => void copyRedirect()}>
            <Copy aria-hidden="true" />
            Copy redirect URI
          </Button>
          <Button asChild variant="outline" size="sm">
            <a href="https://api-console.zoho.eu" target="_blank" rel="noopener noreferrer">
              <ExternalLink aria-hidden="true" />
              Open Zoho API Console
            </a>
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

function AccountCard({
  account,
  onSync,
  onSendTest,
  onDisconnect,
  syncing,
  canManage,
  canSend,
}: {
  account: ConnectedEmailAccount
  onSync: () => void
  onSendTest: () => void
  onDisconnect: () => void
  syncing: boolean
  canManage: boolean
  canSend: boolean
}) {
  return (
    <Card>
      <CardContent className="space-y-4 p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <Mail className="h-4 w-4 text-primary" aria-hidden="true" />
              <h2 className="truncate text-base font-semibold">{account.email_address}</h2>
              <Badge variant="outline">Zoho {account.region_domain.toUpperCase()}</Badge>
              <AccountStatusBadge status={account.status} />
              {account.is_default_sender ? <Badge variant="secondary">Default sender</Badge> : null}
            </div>
            <p className="mt-1 text-xs text-muted-foreground">
              {account.display_name ?? 'Connected Zoho mailbox'} · Last sync{' '}
              {formatTimestamp(account.last_synced_at)}
            </p>
          </div>
          <div className="text-right text-xs text-muted-foreground">
            <p>{account.message_count.toLocaleString('de-DE')} synced message(s)</p>
            <p>Connected by {account.connected_by}</p>
          </div>
        </div>

        {account.last_error !== null ? (
          <p role="alert" className="rounded-md border border-warning/30 bg-warning/5 p-3 text-xs text-warning">
            {account.last_error}
          </p>
        ) : null}

        <div className="flex flex-wrap gap-2">
          {canSend ? (
            <>
              <Button type="button" variant="outline" size="sm" onClick={onSync} disabled={syncing}>
                {syncing ? (
                  <Loader2 className="animate-spin" aria-hidden="true" />
                ) : (
                  <RefreshCw aria-hidden="true" />
                )}
                Sync now
              </Button>
              <Button type="button" variant="outline" size="sm" onClick={onSendTest}>
                <Send aria-hidden="true" />
                Send test email
              </Button>
            </>
          ) : null}
          {canManage ? (
            <Button type="button" variant="ghost" size="sm" className="text-destructive" onClick={onDisconnect}>
              <Unplug aria-hidden="true" />
              Disconnect
            </Button>
          ) : null}
        </div>
        <p className="text-[11px] text-muted-foreground">
          Permissions: {account.scopes.join(', ')}
        </p>
      </CardContent>
    </Card>
  )
}

function MessageList({
  messages,
  count,
  filter,
  canReply,
  onFilter,
  onReply,
  onRead,
  highlightId,
  onMarkRead,
  markingId,
}: {
  messages: EmailMessage[]
  count: number
  filter: MessageFilter
  canReply: boolean
  onFilter: (filter: MessageFilter) => void
  onReply: (message: EmailMessage) => void
  onRead: (message: EmailMessage) => void
  highlightId?: string | null
  onMarkRead?: (message: EmailMessage) => void
  markingId?: string | null
}) {
  return (
    <Card>
      <CardHeader className="gap-3">
        <div>
          <CardTitle>Synced messages & supplier replies</CardTitle>
          <CardDescription>{count.toLocaleString('de-DE')} matching message(s)</CardDescription>
        </div>
        <fieldset>
          <legend className="sr-only">Filter synced messages</legend>
          <div className="flex flex-wrap gap-1.5">
            {MESSAGE_FILTERS.map((item) => (
              <label
                key={item.id}
                className={cn(
                  'cursor-pointer rounded-full border px-3 py-1.5 text-xs font-medium transition-colors',
                  filter === item.id
                    ? 'border-primary bg-primary/10 text-primary'
                    : 'border-border text-muted-foreground hover:bg-accent',
                )}
              >
                <input
                  type="radio"
                  name="message-filter"
                  value={item.id}
                  checked={filter === item.id}
                  onChange={() => onFilter(item.id)}
                  className="sr-only"
                />
                {item.label}
              </label>
            ))}
          </div>
        </fieldset>
      </CardHeader>
      <CardContent>
        {messages.length === 0 ? (
          <div className="rounded-md border border-dashed border-border p-5 text-sm text-muted-foreground">
            <Inbox className="mb-2 h-5 w-5" aria-hidden="true" />
            No messages match this filter yet. Run <strong>Sync now</strong> after connecting Zoho
            Mail.
          </div>
        ) : (
          <ul className="space-y-3">
            {messages.map((message) => {
              const sender = message.from_name ?? message.from_email
              const highlighted = highlightId === message.id
              return (
                <li
                  key={message.id}
                  id={`email-message-${message.id}`}
                  className={cn(
                    'scroll-mt-24 rounded-lg border border-border p-4',
                    highlighted && 'border-primary bg-primary/5 ring-2 ring-primary/40',
                  )}
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-semibold" title={message.subject}>
                        {message.subject || '(no subject)'}
                      </p>
                      <p className="mt-0.5 truncate text-xs text-muted-foreground">
                        {sender} · {message.from_email}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                      {message.is_unread ? <Badge variant="warning">Unread</Badge> : null}
                      {message.has_attachments ? (
                        <span className="inline-flex items-center gap-1">
                          <Paperclip className="h-3.5 w-3.5" aria-hidden="true" />
                          {(message.attachments ?? []).length > 0
                            ? `${(message.attachments ?? []).length} attachment(s)`
                            : 'Attachment'}
                        </span>
                      ) : null}
                      <time dateTime={message.received_at}>{formatTimestamp(message.received_at)}</time>
                    </div>
                  </div>
                  <p className="mt-2 line-clamp-2 text-sm text-muted-foreground">
                    {message.snippet || '(no preview)'}
                  </p>
                  <div className="mt-1 flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => onRead(message)}
                    >
                      <MailOpen aria-hidden="true" />
                      Read full message
                    </Button>
                    <span className="text-xs text-muted-foreground">
                      {(message.body_text ?? message.snippet ?? '').length.toLocaleString('de-DE')}{' '}
                      characters
                    </span>
                  </div>
                  <EmailAttachments message={message} className="mt-2" />
                  <EmailQuoteCard message={message} />
                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    <Badge variant={message.direction === 'inbound' ? 'default' : 'secondary'}>
                      {message.direction === 'inbound' ? 'Inbound' : 'Outbound'}
                    </Badge>
                    {message.matched_supplier_name !== null ? (
                      <Badge variant="success">Supplier: {message.matched_supplier_name}</Badge>
                    ) : null}
                    {message.matched_tender_number !== null ? (
                      <Badge variant="outline">Tender: {message.matched_tender_number}</Badge>
                    ) : null}
                    <div className="ml-auto flex flex-wrap items-center gap-1">
                      {message.is_unread && onMarkRead !== undefined ? (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={markingId === message.id}
                          aria-busy={markingId === message.id}
                          onClick={() => onMarkRead(message)}
                        >
                          {markingId === message.id ? (
                            <Loader2 className="animate-spin" aria-hidden="true" />
                          ) : (
                            <CheckCircle2 aria-hidden="true" />
                          )}
                          Mark read
                        </Button>
                      ) : null}
                      {canReply ? (
                        <Button type="button" variant="ghost" size="sm" onClick={() => onReply(message)}>
                          <Reply aria-hidden="true" />
                          Reply
                        </Button>
                      ) : null}
                    </div>
                  </div>
                </li>
              )
            })}
          </ul>
        )}
      </CardContent>
    </Card>
  )
}

export function EmailAccountsPage() {
  const { hasRole } = useAuth()
  const canManage = hasRole('admin')
  const canSend = hasRole('admin', 'sales')
  const [searchParams] = useSearchParams()
  const queryClient = useQueryClient()
  useAutoEmailSync(canSend)
  const deepLinkMessageId = searchParams.get('message')
  const accountParam = searchParams.get('account')
  const filterParam = searchParams.get('filter')
  const [selectedAccountId, setSelectedAccountId] = React.useState<string | null>(accountParam)
  const [filter, setFilter] = React.useState<MessageFilter>(
    isMessageFilter(filterParam) ? filterParam : 'all',
  )
  const [messagePage, setMessagePage] = React.useState(0)
  const [sendOpen, setSendOpen] = React.useState(false)

  React.useEffect(() => {
    setSelectedAccountId(accountParam)
    setMessagePage(0)
  }, [accountParam])

  React.useEffect(() => {
    setFilter(isMessageFilter(filterParam) ? filterParam : 'all')
    setMessagePage(0)
  }, [filterParam])
  const [disconnectOpen, setDisconnectOpen] = React.useState(false)
  const [replyMessage, setReplyMessage] = React.useState<EmailMessage | null>(null)
  const [readerMessage, setReaderMessage] = React.useState<EmailMessage | null>(null)
  const [markingId, setMarkingId] = React.useState<string | null>(null)
  const autoMarkedRef = React.useRef<string | null>(null)

  const accountsQuery = useQuery({
    queryKey: ['email-accounts'],
    queryFn: fetchEmailAccounts,
  })

  const accounts = accountsQuery.data?.accounts ?? []
  const showAllMessages = selectedAccountId === ALL_ACCOUNTS_ID
  const selectedAccount = showAllMessages
    ? undefined
    : (accounts.find((account) => account.id === selectedAccountId) ?? accounts[0])
  const activeAccount =
    accounts.find((account) => account.is_default_sender && account.status === 'active') ??
    accounts.find((account) => account.status === 'active') ??
    accounts[0]
  const replyAccount =
    replyMessage?.account_id != null
      ? (accounts.find((account) => account.id === replyMessage.account_id) ?? activeAccount)
      : activeAccount
  const testEmailAccount = selectedAccount ?? activeAccount
  const sendDialogAccount = replyMessage !== null ? replyAccount : testEmailAccount

  const messageQuery = useQuery({
    queryKey: [
      'email-messages',
      showAllMessages ? 'all' : (selectedAccount?.id ?? 'all'),
      filter,
      messagePage,
    ],
    queryFn: () =>
      fetchEmailMessages({
        accountId: showAllMessages ? undefined : selectedAccount?.id,
        direction: filter === 'inbound' || filter === 'unlinked' ? 'inbound' : undefined,
        supplierReplies: filter === 'supplier',
        linked: filter === 'linked',
        unlinked: filter === 'unlinked',
        limit: MAILBOX_PAGE_SIZE,
        offset: messagePage * MAILBOX_PAGE_SIZE,
      }),
    enabled: accountsQuery.isSuccess,
  })

  const markRead = useMutation({
    mutationFn: (message: EmailMessage) => markEmailRead(message.id),
    onMutate: (message) => setMarkingId(message.id),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['email-messages'] }),
        queryClient.invalidateQueries({ queryKey: ['ops', 'notifications'] }),
      ])
    },
    onError: (error) => {
      toast.error('Could not mark the reply as read', { description: apiErrorMessage(error) })
    },
    onSettled: () => setMarkingId(null),
  })

  React.useEffect(() => {
    if (deepLinkMessageId === null || autoMarkedRef.current === deepLinkMessageId) {
      return
    }
    const message = messageQuery.data?.messages.find((item) => item.id === deepLinkMessageId)
    if (message === undefined || !message.is_unread) {
      return
    }
    autoMarkedRef.current = deepLinkMessageId
    markRead.mutate(message)
  }, [deepLinkMessageId, markRead, messageQuery.data])

  React.useEffect(() => {
    if (deepLinkMessageId === null || messageQuery.isLoading) {
      return
    }
    const element = document.getElementById(`email-message-${deepLinkMessageId}`)
    if (element !== null) {
      element.scrollIntoView({ block: 'center' })
    }
  }, [deepLinkMessageId, messageQuery.data, messageQuery.isLoading])

  const authorize = useMutation({
    mutationFn: authorizeZohoMail,
    onSuccess: (result) => {
      window.location.assign(result.authorization_url)
    },
    onError: (error) => {
      toast.error('Could not start Zoho authorization', { description: apiErrorMessage(error) })
    },
  })

  const sync = useMutation({
    mutationFn: (accountId: string) => syncEmailAccount(accountId),
    onSuccess: (result) => {
      toast.success('Mailbox synced', {
        description: `${result.stored} message(s) stored, ${result.tender_linked} linked to a tender.`,
      })
      void queryClient.invalidateQueries({ queryKey: ['email-accounts'] })
      void queryClient.invalidateQueries({ queryKey: ['email-messages'] })
      void queryClient.invalidateQueries({ queryKey: ['supplier-quotes'] })
      void queryClient.invalidateQueries({ queryKey: ['offers'] })
      void queryClient.invalidateQueries({ queryKey: ['ops', 'notifications'] })
    },
    onError: (error) => {
      toast.error('Mailbox sync failed', { description: apiErrorMessage(error) })
    },
  })

  if (accountsQuery.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-20 w-full" />
        <Skeleton className="h-56 w-full" />
      </div>
    )
  }

  if (accountsQuery.isError) {
    return (
      <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/5 p-4 text-sm text-destructive">
        {apiErrorMessage(accountsQuery.error)}
      </p>
    )
  }

  const data = accountsQuery.data
  const connected = searchParams.get('connected') === '1'
  const oauthError = searchParams.get('error')

  return (
    <div className="space-y-5">
      <PageHeader
        title="Connected Email Accounts"
        description="Connect Zoho Mail with OAuth, sync supplier replies and keep tender threads in one place. No mailbox password is stored in Yasmina."
        actions={
          canManage && data?.oauth_configured === true ? (
            <Button
              type="button"
              onClick={() => authorize.mutate()}
              disabled={authorize.isPending}
            >
              {authorize.isPending ? (
                <Loader2 className="animate-spin" aria-hidden="true" />
              ) : (
                <Mail aria-hidden="true" />
              )}
              Connect Zoho Mail (EU)
            </Button>
          ) : undefined
        }
      />

      {connected ? (
        <div role="status" className="flex items-center gap-2 rounded-md border border-success/30 bg-success/5 p-3 text-sm text-success">
          <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
          Zoho Mail connected. Sync the mailbox to load supplier replies.
        </div>
      ) : null}
      {oauthError !== null ? (
        <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
          Zoho authorization did not complete: {oauthError}
        </p>
      ) : null}

      {data?.oauth_configured !== true ? (
        <SetupGuide redirectUri={data?.redirect_uri ?? 'http://127.0.0.1:8000/api/v1/email-accounts/zoho/callback'} />
      ) : null}

      {accounts.length === 0 ? (
        <Card>
          <CardContent className="p-6 text-sm text-muted-foreground">
            <Mail className="mb-2 h-5 w-5" aria-hidden="true" />
            No mailbox is connected yet. Click <strong>Connect Zoho Mail (EU)</strong> to authorize
            the Zoho consent screen.
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-3">
          {accounts.length > 0 ? (
            <div className="flex justify-end">
              <label className="flex items-center gap-2 text-xs text-muted-foreground">
                <input
                  type="radio"
                  name="selected-email-account"
                  checked={showAllMessages}
                  onChange={() => {
                    setSelectedAccountId(ALL_ACCOUNTS_ID)
                    setMessagePage(0)
                  }}
                  aria-label="Show all messages including direct SMTP copies"
                />
                All messages (including SMTP copies)
              </label>
            </div>
          ) : null}
          {accounts.map((account) => (
            <div key={account.id}>
              <div className="mb-2 flex justify-end">
                <label className="flex items-center gap-2 text-xs text-muted-foreground">
                  <span className="sr-only">Select account for messages</span>
                  <input
                    type="radio"
                    name="selected-email-account"
                    checked={!showAllMessages && selectedAccount?.id === account.id}
                    onChange={() => {
                      setSelectedAccountId(account.id)
                      setMessagePage(0)
                    }}
                    aria-label={`Use ${account.email_address} for the message list`}
                  />
                  Show messages
                </label>
              </div>
              <AccountCard
                account={account}
                syncing={sync.isPending}
                canManage={canManage}
                canSend={canSend}
                onSync={() => {
                  setSelectedAccountId(account.id)
                  sync.mutate(account.id)
                }}
                onSendTest={() => {
                  setSelectedAccountId(account.id)
                  setReplyMessage(null)
                  setSendOpen(true)
                }}
                onDisconnect={() => {
                  setSelectedAccountId(account.id)
                  setDisconnectOpen(true)
                }}
              />
            </div>
          ))}
        </div>
      )}

      {messageQuery.isLoading ? (
        <Skeleton className="h-64 w-full" />
      ) : messageQuery.isError ? (
        <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/5 p-4 text-sm text-destructive">
          {apiErrorMessage(messageQuery.error)}
        </p>
      ) : (
        <>
          <MessageList
            messages={messageQuery.data?.messages ?? []}
            count={messageQuery.data?.count ?? 0}
            filter={filter}
            canReply={canSend && activeAccount !== undefined}
            onFilter={(nextFilter) => {
              setFilter(nextFilter)
              setMessagePage(0)
            }}
            highlightId={deepLinkMessageId}
            onMarkRead={(message) => markRead.mutate(message)}
            markingId={markingId}
            onReply={(message) => {
              setReplyMessage(message)
              setSendOpen(true)
            }}
            onRead={(message) => setReaderMessage(message)}
          />
          <TablePagination
            label="email messages"
            total={messageQuery.data?.count ?? 0}
            page={messagePage}
            pageSize={MAILBOX_PAGE_SIZE}
            shown={messageQuery.data?.messages.length ?? 0}
            isFetching={messageQuery.isFetching}
            onPageChange={setMessagePage}
          />
        </>
      )}

      {readerMessage !== null ? (
        <EmailMessageReader
          message={readerMessage}
          onClose={() => setReaderMessage(null)}
        />
      ) : null}

      <SendEmailDialog
        key={
          sendOpen
            ? `${sendDialogAccount?.id ?? 'none'}:${replyMessage?.id ?? 'new'}`
            : 'closed'
        }
        open={sendOpen}
        account={sendDialogAccount}
        replyMessage={replyMessage}
        onClose={() => {
          setSendOpen(false)
          setReplyMessage(null)
        }}
      />
      <DisconnectDialog
        open={disconnectOpen}
        account={selectedAccount ?? activeAccount}
        onClose={() => setDisconnectOpen(false)}
      />
    </div>
  )
}
