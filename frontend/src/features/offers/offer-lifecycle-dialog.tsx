import * as React from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Loader2, Mail, Send, Trophy } from 'lucide-react'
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
import {
  changeOfferStatus,
  deleteDraftOffer,
  rejectPendingOffer,
  sendOffer,
} from '@/lib/offers-api'
import { formatCurrency } from '@/lib/utils'
import type { CustomerOffer, OfferStatusRequest } from '@/types/domain'

export function DeleteOfferDialog({
  offer,
  onClose,
  onDeleted,
}: {
  offer: CustomerOffer
  onClose: () => void
  onDeleted: () => void
}) {
  const queryClient = useQueryClient()
  const [error, setError] = React.useState<string | null>(null)
  const remove = useMutation({
    mutationFn: () => deleteDraftOffer(offer.id),
    onSuccess: async () => {
      toast.success('Draft offer deleted')
      await queryClient.invalidateQueries({ queryKey: ['offers'] })
      onDeleted()
      onClose()
    },
    onError: (mutationError) => setError(apiErrorMessage(mutationError)),
  })

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Delete draft offer {offer.offer_number}?</DialogTitle>
          <DialogDescription>
            This permanently removes the DRAFT offer and its lines. Approved, sent and accepted
            offers cannot be deleted.
          </DialogDescription>
        </DialogHeader>
        {error !== null ? (
          <p role="alert" className="text-xs text-destructive">
            {error}
          </p>
        ) : null}
        <DialogFooter>
          <Button type="button" variant="outline" onClick={onClose} disabled={remove.isPending}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="destructive"
            onClick={() => remove.mutate()}
            disabled={remove.isPending}
          >
            {remove.isPending ? <Loader2 className="animate-spin" /> : null}
            Delete draft
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function SendOfferDialog({
  offer,
  onClose,
  onSent,
}: {
  offer: CustomerOffer
  onClose: () => void
  onSent: (offer: CustomerOffer) => void
}) {
  const queryClient = useQueryClient()
  const [transport, setTransport] = React.useState<'email' | 'external'>('email')
  const [channel, setChannel] = React.useState<'auto' | 'zoho' | 'smtp'>('auto')
  const [recipient, setRecipient] = React.useState(offer.customer_contact_email ?? '')
  const [subject, setSubject] = React.useState(
    `Angebot ${offer.offer_number} / Quotation ${offer.offer_number}`,
  )
  const [ccInput, setCcInput] = React.useState('')
  const [message, setMessage] = React.useState('')
  const [error, setError] = React.useState<string | null>(null)

  const send = useMutation({
    mutationFn: () =>
      sendOffer(offer.id, {
        transport,
        channel,
        to_email: transport === 'email' ? recipient.trim() || null : null,
        ...(transport === 'email'
          ? {
              cc_emails: ccInput
                .split(/[;,\s]+/)
                .map((item) => item.trim())
                .filter((item) => item.length > 0),
            }
          : {}),
        subject: subject.trim() || null,
        message: message.trim() || null,
      }),
    onSuccess: async (result) => {
      toast.success(
        result.transport === 'external' ? 'Offer marked as sent' : 'Angebot sent to the customer',
        {
          description:
            result.transport === 'external'
              ? 'Portal submission recorded. The offer is now SENT.'
              : `${result.recipient ?? ''} · ${result.channel ?? 'e-mail'}`,
        },
      )
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['offers'] }),
        queryClient.invalidateQueries({ queryKey: ['offer', offer.id] }),
      ])
      onSent(result.offer)
      onClose()
    },
    onError: (mutationError) => setError(apiErrorMessage(mutationError)),
  })

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>Send Angebot {offer.offer_number}</DialogTitle>
          <DialogDescription>
            The branded Angebot PDF {offer.gaeb_export_path ? 'and the GAEB .x84 bid ' : ''}
            will be attached. Approved offers only.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="send-offer-transport">Transport</Label>
              <Select
                value={transport}
                onValueChange={(value) => setTransport(value === 'external' ? 'external' : 'email')}
              >
                <SelectTrigger id="send-offer-transport">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="email">E-mail (Zoho / SMTP)</SelectItem>
                  <SelectItem value="external">External portal submission</SelectItem>
                </SelectContent>
              </Select>
            </div>
            {transport === 'email' ? (
              <div className="space-y-1">
                <Label htmlFor="send-offer-channel">Channel</Label>
                <Select
                  value={channel}
                  onValueChange={(value) =>
                    setChannel(value === 'zoho' ? 'zoho' : value === 'smtp' ? 'smtp' : 'auto')
                  }
                >
                  <SelectTrigger id="send-offer-channel">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="auto">Automatic</SelectItem>
                    <SelectItem value="zoho">Zoho Mail</SelectItem>
                    <SelectItem value="smtp">SMTP relay</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            ) : null}
          </div>

          {transport === 'email' ? (
            <>
              <div className="space-y-1">
                <Label htmlFor="send-offer-recipient">Customer e-mail</Label>
                <Input
                  id="send-offer-recipient"
                  type="email"
                  value={recipient}
                  onChange={(event) => setRecipient(event.target.value)}
                  placeholder="einkauf@kunde.de"
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="send-offer-cc">CC e-mails (optional)</Label>
                <Input
                  id="send-offer-cc"
                  value={ccInput}
                  onChange={(event) => setCcInput(event.target.value)}
                  placeholder="einkauf@kunde.de, controlling@kunde.de"
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="send-offer-subject">Subject</Label>
                <Input
                  id="send-offer-subject"
                  value={subject}
                  onChange={(event) => setSubject(event.target.value)}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="send-offer-message">Message (optional)</Label>
                <Textarea
                  id="send-offer-message"
                  rows={4}
                  value={message}
                  onChange={(event) => setMessage(event.target.value)}
                  placeholder="Optional cover note to the customer"
                />
              </div>
            </>
          ) : (
            <p className="rounded-md border border-warning/40 bg-warning/5 p-3 text-xs text-warning">
              Use this when the offer is submitted through a customer or tender portal. Yasmina
              records the submission and moves the offer to SENT without sending e-mail.
            </p>
          )}
          <p className="text-xs text-muted-foreground">
            Gross total: {formatCurrency(offer.total_gross, offer.currency)} · Valid until{' '}
            {offer.valid_until}
          </p>
          {error !== null ? (
            <p role="alert" className="text-xs text-destructive">
              {error}
            </p>
          ) : null}
        </div>

        <DialogFooter>
          <Button type="button" variant="outline" onClick={onClose} disabled={send.isPending}>
            Cancel
          </Button>
          <Button type="button" onClick={() => send.mutate()} disabled={send.isPending}>
            {send.isPending ? (
              <Loader2 className="animate-spin" />
            ) : transport === 'external' ? (
              <Trophy />
            ) : (
              <Send />
            )}
            {transport === 'external' ? 'Mark as sent' : 'Send Angebot'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function RejectPendingOfferDialog({
  offer,
  onClose,
  onRejected,
}: {
  offer: CustomerOffer
  onClose: () => void
  onRejected: (offer: CustomerOffer) => void
}) {
  const queryClient = useQueryClient()
  const [reason, setReason] = React.useState('')
  const [returnToDraft, setReturnToDraft] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)

  const reject = useMutation({
    mutationFn: () => {
      if (reason.trim().length < 3) {
        throw new Error('Enter a rejection reason with at least 3 characters.')
      }
      return rejectPendingOffer(offer.id, {
        reason: reason.trim(),
        return_to_draft: returnToDraft,
      })
    },
    onSuccess: async (result) => {
      toast.success(
        returnToDraft
          ? `Offer ${offer.offer_number} returned to draft`
          : `Offer ${offer.offer_number} rejected`,
      )
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['offers'] }),
        queryClient.invalidateQueries({ queryKey: ['offer', offer.id] }),
        queryClient.invalidateQueries({ queryKey: ['ops'] }),
      ])
      onRejected(result.offer)
      onClose()
    },
    onError: (mutationError) => setError(apiErrorMessage(mutationError)),
  })

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    setError(null)
    try {
      reject.mutate()
    } catch (validationError) {
      setError(
        validationError instanceof Error ? validationError.message : 'Invalid rejection.',
      )
    }
  }

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-w-lg">
        <form className="space-y-4" onSubmit={handleSubmit}>
          <DialogHeader>
            <DialogTitle>Reject pending offer {offer.offer_number}</DialogTitle>
            <DialogDescription>
              Reject this PENDING_APPROVAL offer with a reason, or send it back to DRAFT for
              revision.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <Label htmlFor="reject-offer-reason">Rejection reason</Label>
            <Textarea
              id="reject-offer-reason"
              rows={3}
              required
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              placeholder="e.g. margin below target, missing delivery date"
              disabled={reject.isPending}
            />
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={returnToDraft}
                onChange={(event) => setReturnToDraft(event.target.checked)}
                disabled={reject.isPending}
                className="h-4 w-4 rounded border-border"
              />
              Return to DRAFT instead of marking REJECTED
            </label>
          </div>
          {error !== null ? (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          ) : null}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={reject.isPending}>
              Cancel
            </Button>
            <Button type="submit" variant="destructive" disabled={reject.isPending}>
              {reject.isPending ? <Loader2 className="animate-spin" /> : null}
              {returnToDraft ? 'Return to draft' : 'Reject offer'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

export function OfferDecisionDialog({
  offer,
  status,
  onClose,
  onChanged,
}: {
  offer: CustomerOffer
  status: OfferStatusRequest['status']
  onClose: () => void
  onChanged: (offer: CustomerOffer) => void
}) {
  const queryClient = useQueryClient()
  const [note, setNote] = React.useState('')
  const [error, setError] = React.useState<string | null>(null)
  const label =
    status === 'ACCEPTED' ? 'Mark offer as Won' : status === 'REJECTED' ? 'Mark offer as Lost' : 'Mark offer as Expired'

  const change = useMutation({
    mutationFn: () => changeOfferStatus(offer.id, { status, note: note.trim() || null }),
    onSuccess: async (result) => {
      toast.success(label)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['offers'] }),
        queryClient.invalidateQueries({ queryKey: ['offer', offer.id] }),
        queryClient.invalidateQueries({ queryKey: ['reporting'] }),
        queryClient.invalidateQueries({ queryKey: ['tenders'] }),
      ])
      onChanged(result.offer)
      onClose()
    },
    onError: (mutationError) => setError(apiErrorMessage(mutationError)),
  })

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>{label}</DialogTitle>
          <DialogDescription>
            {offer.offer_number} · {offer.customer_name} ·{' '}
            {formatCurrency(offer.total_gross, offer.currency)}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-2">
          <Label htmlFor="offer-decision-note">Note (optional)</Label>
          <Textarea
            id="offer-decision-note"
            rows={3}
            value={note}
            onChange={(event) => setNote(event.target.value)}
            placeholder="e.g. customer confirmation reference, reason for loss"
          />
          {status === 'ACCEPTED' ? (
            <p className="text-xs text-muted-foreground">
              The linked tender is marked AWARDED and the reporting win metrics update.
            </p>
          ) : null}
          {error !== null ? (
            <p role="alert" className="text-xs text-destructive">
              {error}
            </p>
          ) : null}
        </div>
        <DialogFooter>
          <Button type="button" variant="outline" onClick={onClose} disabled={change.isPending}>
            Cancel
          </Button>
          <Button type="button" onClick={() => change.mutate()} disabled={change.isPending}>
            {change.isPending ? <Loader2 className="animate-spin" /> : <Mail />}
            {label}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
