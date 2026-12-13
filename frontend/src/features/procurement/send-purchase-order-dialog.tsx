import * as React from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Loader2, Send, Truck } from 'lucide-react'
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
import { sendPurchaseOrder } from '@/lib/procurement-api'
import { formatCurrency, formatDate } from '@/lib/utils'
import type { PurchaseOrder } from '@/types/domain'

export function SendPurchaseOrderDialog({
  purchaseOrder,
  onClose,
  onSent,
}: {
  purchaseOrder: PurchaseOrder
  onClose: () => void
  onSent: (purchaseOrder: PurchaseOrder) => void
}) {
  const queryClient = useQueryClient()
  const [transport, setTransport] = React.useState<'email' | 'external'>('email')
  const [channel, setChannel] = React.useState<'auto' | 'zoho' | 'smtp'>('auto')
  const [recipient, setRecipient] = React.useState(
    purchaseOrder.supplier_contact_email ?? '',
  )
  const [subject, setSubject] = React.useState(
    `Bestellung ${purchaseOrder.po_number} / Purchase Order ${purchaseOrder.po_number}`,
  )
  const [message, setMessage] = React.useState('')
  const [error, setError] = React.useState<string | null>(null)

  const send = useMutation({
    mutationFn: () =>
      sendPurchaseOrder(purchaseOrder.id, {
        transport,
        channel,
        to_email: transport === 'email' ? recipient.trim() || null : null,
        subject: subject.trim() || null,
        message: message.trim() || null,
      }),
    onSuccess: async (result) => {
      toast.success(
        result.transport === 'external'
          ? 'Purchase order marked as sent'
          : 'Bestellung sent to the supplier',
        {
          description:
            result.transport === 'external'
              ? 'External dispatch recorded. The PO is now SENT.'
              : `${result.recipient ?? ''} · ${result.channel ?? 'e-mail'}`,
        },
      )
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['procurement'] }),
        queryClient.invalidateQueries({ queryKey: ['ops'] }),
      ])
      onSent(result.purchase_order)
      onClose()
    },
    onError: (mutationError) => setError(apiErrorMessage(mutationError)),
  })

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>Send Bestellung {purchaseOrder.po_number}</DialogTitle>
          <DialogDescription>
            {purchaseOrder.supplier_name} · {formatCurrency(purchaseOrder.total_net, purchaseOrder.currency)}{' '}
            net · expected {formatDate(purchaseOrder.expected_delivery_date)}. The branded Purchase
            Order PDF is attached to e-mail dispatches.
          </DialogDescription>
        </DialogHeader>

        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault()
            setError(null)
            send.mutate()
          }}
        >
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="send-po-transport">Transport</Label>
              <Select
                value={transport}
                onValueChange={(value) =>
                  setTransport(value === 'external' ? 'external' : 'email')
                }
              >
                <SelectTrigger id="send-po-transport">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="email">E-mail (Zoho / SMTP)</SelectItem>
                  <SelectItem value="external">External supplier portal</SelectItem>
                </SelectContent>
              </Select>
            </div>
            {transport === 'email' ? (
              <div className="space-y-1">
                <Label htmlFor="send-po-channel">Channel</Label>
                <Select
                  value={channel}
                  onValueChange={(value) =>
                    setChannel(value === 'zoho' ? 'zoho' : value === 'smtp' ? 'smtp' : 'auto')
                  }
                >
                  <SelectTrigger id="send-po-channel">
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
                <Label htmlFor="send-po-recipient">Supplier e-mail</Label>
                <Input
                  id="send-po-recipient"
                  type="email"
                  autoComplete="email"
                  value={recipient}
                  onChange={(event) => setRecipient(event.target.value)}
                  placeholder="einkauf@lieferant.de"
                  required
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="send-po-subject">Subject</Label>
                <Input
                  id="send-po-subject"
                  value={subject}
                  onChange={(event) => setSubject(event.target.value)}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="send-po-message">Message (optional)</Label>
                <Textarea
                  id="send-po-message"
                  rows={3}
                  value={message}
                  onChange={(event) => setMessage(event.target.value)}
                  placeholder="Optional cover note to the supplier"
                />
              </div>
            </>
          ) : (
            <p className="rounded-md border border-warning/40 bg-warning/5 p-3 text-xs text-warning">
              Use this when the order is placed through a supplier or procurement portal. Yasmina
              records the submission and moves the PO to SENT without sending e-mail.
            </p>
          )}

          {error !== null ? (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          ) : null}

          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={send.isPending}>
              Cancel
            </Button>
            <Button type="submit" disabled={send.isPending}>
              {send.isPending ? (
                <Loader2 className="animate-spin" />
              ) : transport === 'external' ? (
                <Truck />
              ) : (
                <Send />
              )}
              {transport === 'external' ? 'Mark as sent' : 'Send Bestellung'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
