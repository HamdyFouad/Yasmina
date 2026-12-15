import * as React from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Loader2, Mail } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { apiErrorMessage } from '@/lib/api-error'
import { emailInvoice } from '@/lib/invoices-api'
import type { Invoice, InvoiceDetailResponse, InvoiceEmailResponse } from '@/types/domain'

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

function parseEmailList(value: string): string[] {
  return value
    .split(/[;,\s]+/)
    .map((item) => item.trim())
    .filter((item) => item.length > 0)
}

export function EmailInvoiceDialog({
  invoice,
  onClose,
  onSent,
}: {
  invoice: Invoice
  onClose: () => void
  onSent: (response: InvoiceEmailResponse) => void
}) {
  const queryClient = useQueryClient()
  const [recipient, setRecipient] = React.useState(invoice.buyer_email ?? '')
  const [channel, setChannel] = React.useState<'auto' | 'zoho' | 'smtp'>('auto')
  const [ccInput, setCcInput] = React.useState('')
  const [subject, setSubject] = React.useState(`Rechnung ${invoice.invoice_number}`)
  const [message, setMessage] = React.useState('')
  const [attempted, setAttempted] = React.useState(false)
  const inputRef = React.useRef<HTMLInputElement>(null)
  const ccRef = React.useRef<HTMLInputElement>(null)
  const ccEmails = parseEmailList(ccInput)
  const invalidCc = ccEmails.find((item) => !EMAIL_RE.test(item))
  const recipientError =
    attempted && recipient.trim().length > 0 && !EMAIL_RE.test(recipient.trim())
      ? 'Enter a valid e-mail address in the format name@example.com.'
      : undefined
  const ccError =
    attempted && invalidCc !== undefined
      ? `Enter valid CC e-mail addresses in the format name@example.com (invalid: ${invalidCc}).`
      : undefined

  const send = useMutation({
    mutationFn: () =>
      emailInvoice(invoice.id, {
        ...(recipient.trim() ? { recipient: recipient.trim() } : {}),
        channel,
        cc_emails: ccEmails,
        ...(subject.trim() ? { subject: subject.trim() } : {}),
        ...(message.trim() ? { message: message.trim() } : {}),
      }),
    onSuccess: async (response) => {
      toast.success('Invoice sent', {
        description: `${response.delivery.recipient}${response.delivery.channel ? ` · ${response.delivery.channel}` : ''}`,
      })
      queryClient.setQueryData<InvoiceDetailResponse>(
        ['invoices', invoice.id],
        (current) =>
          current === undefined
            ? current
            : { ...current, invoice: response.invoice, events: response.events },
      )
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['invoices'] }),
        queryClient.invalidateQueries({ queryKey: ['ops', 'summary'] }),
      ])
      onSent(response)
      onClose()
    },
  })

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    setAttempted(true)
    if (send.isPending) {
      return
    }
    if (recipientError !== undefined) {
      inputRef.current?.focus()
      return
    }
    if (ccError !== undefined) {
      ccRef.current?.focus()
      return
    }
    send.mutate()
  }

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-xl">
        <form className="space-y-4" noValidate onSubmit={handleSubmit}>
          <DialogHeader>
            <DialogTitle>Send {invoice.invoice_number} by e-mail</DialogTitle>
            <DialogDescription>
              The buyer receives the ZUGFeRD PDF and XRechnung XML as attachments. Delivery is
              recorded in the GoBD event log.
            </DialogDescription>
          </DialogHeader>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="invoice-email-recipient">Recipient e-mail</Label>
              <p id="invoice-email-hint" className="text-xs text-muted-foreground">
                Leave empty to use the buyer address on file.
              </p>
              <Input
                id="invoice-email-recipient"
                ref={inputRef}
                name="recipient"
                type="email"
                autoComplete="email"
                autoFocus
                value={recipient}
                onChange={(event) => setRecipient(event.target.value)}
                aria-invalid={recipientError !== undefined ? true : undefined}
                aria-describedby={
                  recipientError !== undefined
                    ? 'invoice-email-hint invoice-email-error'
                    : 'invoice-email-hint'
                }
                disabled={send.isPending}
              />
              {recipientError !== undefined ? (
                <p id="invoice-email-error" role="alert" className="text-xs text-destructive">
                  {recipientError}
                </p>
              ) : null}
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="invoice-email-channel">Channel</Label>
              <Select
                value={channel}
                onValueChange={(value) =>
                  setChannel(value === 'zoho' ? 'zoho' : value === 'smtp' ? 'smtp' : 'auto')
                }
              >
                <SelectTrigger id="invoice-email-channel" disabled={send.isPending}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="auto">Automatic</SelectItem>
                  <SelectItem value="zoho">Zoho Mail OAuth</SelectItem>
                  <SelectItem value="smtp">SMTP e-mail</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="invoice-email-cc">CC e-mails (optional)</Label>
            <p id="invoice-email-cc-hint" className="text-xs text-muted-foreground">
              Separate multiple addresses with commas or spaces.
            </p>
            <Input
              id="invoice-email-cc"
              ref={ccRef}
              name="cc_emails"
              type="text"
              inputMode="email"
              autoComplete="off"
              value={ccInput}
              onChange={(event) => setCcInput(event.target.value)}
              placeholder="einkauf@kunde.de, controlling@kunde.de"
              aria-invalid={ccError !== undefined ? true : undefined}
              aria-describedby={
                ccError !== undefined ? 'invoice-email-cc-hint invoice-email-cc-error' : 'invoice-email-cc-hint'
              }
              disabled={send.isPending}
            />
            {ccError !== undefined ? (
              <p id="invoice-email-cc-error" role="alert" className="text-xs text-destructive">
                {ccError}
              </p>
            ) : null}
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="invoice-email-subject">Subject</Label>
            <Input
              id="invoice-email-subject"
              name="subject"
              value={subject}
              onChange={(event) => setSubject(event.target.value)}
              maxLength={256}
              disabled={send.isPending}
            />
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="invoice-email-message">Message (optional)</Label>
            <Textarea
              id="invoice-email-message"
              name="message"
              rows={4}
              value={message}
              onChange={(event) => setMessage(event.target.value)}
              maxLength={8000}
              placeholder="Optional cover note to the buyer"
              disabled={send.isPending}
            />
          </div>

          {send.isError ? (
            <p role="alert" className="text-sm text-destructive">
              {apiErrorMessage(send.error)}
            </p>
          ) : null}

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={send.isPending}
              onClick={onClose}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={send.isPending}>
              {send.isPending ? (
                <Loader2 className="animate-spin" aria-hidden="true" />
              ) : (
                <Mail aria-hidden="true" />
              )}
              Send invoice
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
