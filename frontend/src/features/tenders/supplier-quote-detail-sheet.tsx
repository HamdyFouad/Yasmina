import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  CheckCircle2,
  Loader2,
  Pencil,
  RefreshCw,
  Trash2,
  XCircle,
} from 'lucide-react'
import { toast } from 'sonner'

import { StatusBadge } from '@/components/status-badge'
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
import { Label } from '@/components/ui/label'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Textarea } from '@/components/ui/textarea'
import { EditSupplierQuoteDialog } from '@/features/tenders/edit-supplier-quote-dialog'
import { packagingSummary } from '@/features/tenders/packaging'
import { apiErrorMessage } from '@/lib/api-error'
import { unitLabel } from '@/lib/labels'
import {
  acceptSupplierQuote,
  deleteSupplierQuote,
  fetchSupplierQuote,
  rejectSupplierQuote,
} from '@/lib/sourcing-api'
import { formatCurrency, formatDate, formatDateTime, formatQuantity } from '@/lib/utils'
import type { SupplierQuote, TenderItem } from '@/types/domain'

const EDITABLE_STATUSES = new Set(['RECEIVED', 'NORMALIZED', 'VALIDATED'])

function sourceLabel(quote: SupplierQuote): string {
  if (quote.source === 'DASHBOARD') {
    return 'Dashboard'
  }
  if (quote.source === 'EMAIL') {
    return 'Email'
  }
  return 'n8n'
}

function DeliveryMeta({ quote }: { quote: SupplierQuote }) {
  const rejectionReason =
    typeof quote.raw_extraction.rejection_reason === 'string'
      ? quote.raw_extraction.rejection_reason
      : null
  return (
    <div className="space-y-3">
      {quote.notes ? (
        <div className="rounded-md border border-border bg-muted/30 p-3 text-sm">
          <p className="text-[11px] uppercase tracking-wide text-muted-foreground">Quote notes</p>
          <p className="mt-0.5 whitespace-pre-wrap">{quote.notes}</p>
        </div>
      ) : null}
      {quote.status === 'REJECTED' && rejectionReason ? (
        <div className="rounded-md border border-destructive/30 bg-destructive/5 p-3 text-sm">
          <p className="text-[11px] uppercase tracking-wide text-muted-foreground">
            Rejection reason
          </p>
          <p className="mt-0.5 whitespace-pre-wrap">{rejectionReason}</p>
        </div>
      ) : null}
      <dl className="grid gap-3 text-sm sm:grid-cols-2">
      <div>
        <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">Status</dt>
        <dd className="mt-0.5">
          <StatusBadge status={quote.status} />
        </dd>
      </div>
      <div>
        <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">Source</dt>
        <dd className="mt-0.5">
          <Badge variant="outline">{sourceLabel(quote)}</Badge>
        </dd>
      </div>
      <div>
        <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">Supplier</dt>
        <dd className="mt-0.5 font-medium">{quote.supplier_name}</dd>
        {quote.supplier_contact_email ? (
          <dd className="text-xs text-muted-foreground">{quote.supplier_contact_email}</dd>
        ) : null}
      </div>
      <div>
        <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">Reference</dt>
        <dd className="mt-0.5 font-mono text-xs">{quote.quote_reference}</dd>
      </div>
      <div>
        <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">Valid until</dt>
        <dd className="mt-0.5">{formatDate(quote.valid_until)}</dd>
      </div>
      <div>
        <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">Delivery</dt>
        <dd className="mt-0.5">
          {quote.incoterms ?? 'No Incoterm'} ·{' '}
          {quote.delivery_days !== null ? `${quote.delivery_days} day(s)` : 'No lead time'}
        </dd>
      </div>
      <div>
        <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">Payment terms</dt>
        <dd className="mt-0.5">{quote.payment_terms ?? '—'}</dd>
      </div>
      <div>
        <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">Total net</dt>
        <dd className="mt-0.5 font-semibold">
          {quote.total_net !== null ? formatCurrency(quote.total_net, quote.currency) : '—'}
        </dd>
      </div>
      <div>
        <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">Received</dt>
        <dd className="mt-0.5">{formatDateTime(quote.created_at)}</dd>
      </div>
      <div>
        <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">Last updated</dt>
        <dd className="mt-0.5">{formatDateTime(quote.updated_at)}</dd>
      </div>
    </dl>
    </div>
  )
}

export function SupplierQuoteDetailSheet({
  quoteId,
  tenderId,
  tenderItems,
  canEdit,
  onClose,
}: {
  quoteId: string | null
  tenderId: string
  tenderItems: TenderItem[]
  canEdit: boolean
  onClose: () => void
}) {
  const tenderItemById = React.useMemo(
    () => new Map(tenderItems.map((item) => [item.id, item] as const)),
    [tenderItems],
  )
  const queryClient = useQueryClient()
  const [editOpen, setEditOpen] = React.useState(false)
  const [rejectOpen, setRejectOpen] = React.useState(false)
  const [deleteOpen, setDeleteOpen] = React.useState(false)
  const [rejectReason, setRejectReason] = React.useState('')

  const quoteQuery = useQuery({
    queryKey: ['supplier-quote', quoteId],
    queryFn: () => fetchSupplierQuote(quoteId ?? ''),
    enabled: quoteId !== null,
  })

  const refreshQuoteQueries = async (id: string): Promise<void> => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['supplier-quotes', tenderId] }),
      queryClient.invalidateQueries({ queryKey: ['supplier-quote', id] }),
      queryClient.invalidateQueries({ queryKey: ['procurement', 'accepted-quotes'] }),
      queryClient.invalidateQueries({ queryKey: ['procurement', 'purchase-orders'] }),
    ])
  }

  const accept = useMutation({
    mutationFn: (id: string) => acceptSupplierQuote(id),
    onSuccess: async (result, id) => {
      toast.success(`Supplier quote ${result.quote.quote_reference} accepted`, {
        description: 'Create the purchase order from the Procurement workspace.',
      })
      await refreshQuoteQueries(id)
    },
  })

  const reject = useMutation({
    mutationFn: ({ id, reason }: { id: string; reason: string }) => rejectSupplierQuote(id, reason),
    onSuccess: async (result, { id }) => {
      toast.success(`Supplier quote ${result.quote.quote_reference} rejected`, {
        description: result.quote.supplier_name,
      })
      setRejectOpen(false)
      setRejectReason('')
      await refreshQuoteQueries(id)
    },
  })

  const remove = useMutation({
    mutationFn: (id: string) => deleteSupplierQuote(id),
    onSuccess: async (_result, id) => {
      toast.success('Supplier quote deleted')
      setDeleteOpen(false)
      await refreshQuoteQueries(id)
      onClose()
    },
  })

  if (quoteId === null) {
    return null
  }

  const quote = quoteQuery.data?.quote
  const status = quote?.status ?? null
  const canEditLines = canEdit && status !== null && EDITABLE_STATUSES.has(status)
  const canAccept = canEdit && canEditLines
  const canReject = canEdit && canEditLines
  const canDelete = canEdit && status !== null && status !== 'ACCEPTED'
  const mutationPending =
    accept.isPending || reject.isPending || remove.isPending || quoteQuery.isFetching

  return (
    <>
      <Sheet open onOpenChange={(open) => (!open ? onClose() : undefined)}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-3xl">
          <SheetHeader>
            <SheetTitle className="flex flex-wrap items-center gap-2">
              <span>Supplier quote</span>
              {quote ? (
                <>
                  <span className="font-mono text-sm">{quote.quote_reference}</span>
                  <StatusBadge status={quote.status} />
                </>
              ) : null}
            </SheetTitle>
            <SheetDescription>
              {quote
                ? `${quote.supplier_name} · ${quote.line_count} line(s)`
                : 'Loading supplier quotation details…'}
            </SheetDescription>
          </SheetHeader>

          <div className="flex-1 space-y-5 overflow-y-auto px-5 py-5">
            {quoteQuery.isLoading ? (
              <div className="space-y-3">
                <Skeleton className="h-16 w-full" />
                <Skeleton className="h-40 w-full" />
              </div>
            ) : quoteQuery.isError ? (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/5 p-3"
              >
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" aria-hidden="true" />
                <div>
                  <p className="text-sm font-medium text-destructive">Could not load supplier quote</p>
                  <p className="text-xs text-muted-foreground">{apiErrorMessage(quoteQuery.error)}</p>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="mt-2"
                    onClick={() => void quoteQuery.refetch()}
                  >
                    <RefreshCw />
                    Try again
                  </Button>
                </div>
              </div>
            ) : quote ? (
              <>
                <DeliveryMeta quote={quote} />

                {accept.isError ? (
                  <p role="alert" className="text-xs text-destructive">
                    {apiErrorMessage(accept.error)}
                  </p>
                ) : null}
                {reject.isError ? (
                  <p role="alert" className="text-xs text-destructive">
                    {apiErrorMessage(reject.error)}
                  </p>
                ) : null}
                {remove.isError ? (
                  <p role="alert" className="text-xs text-destructive">
                    {apiErrorMessage(remove.error)}
                  </p>
                ) : null}

                <section className="space-y-2">
                  <h3 className="text-sm font-semibold">Lines</h3>
                  <div className="overflow-x-auto rounded-md border border-border">
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Pos.</TableHead>
                          <TableHead>Description</TableHead>
                          <TableHead className="text-right">Quantity</TableHead>
                          <TableHead className="text-right">Unit price</TableHead>
                          <TableHead className="text-right">Line total</TableHead>
                          <TableHead>MOQ / Pack</TableHead>
                          <TableHead>Packaging conversion</TableHead>
                          <TableHead>Delivery</TableHead>
                          <TableHead>Tiers / notes</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {quote.lines.map((line) => {
                          const mappedItem =
                            line.tender_item_id !== null
                              ? tenderItemById.get(line.tender_item_id)
                              : undefined
                          const unmapped = mappedItem === undefined
                          return (
                          <TableRow
                            key={line.id}
                            className={unmapped ? 'bg-warning/5' : undefined}
                          >
                            <TableCell className="font-mono text-xs">{line.line_number}</TableCell>
                            <TableCell className="min-w-48 align-top">
                              <span className="block font-medium">{line.description}</span>
                              {mappedItem !== undefined ? (
                                <span className="mt-1 block text-[11px] text-muted-foreground">
                                  <Badge variant="secondary">
                                    Pos. {mappedItem.position_number}
                                  </Badge>{' '}
                                  {mappedItem.short_text}
                                </span>
                              ) : (
                                <span className="mt-1 flex flex-wrap items-center gap-1">
                                  <Badge variant="warning">Unmapped</Badge>
                                  <span className="text-[11px] text-muted-foreground">
                                    Not linked to a tender position
                                  </span>
                                </span>
                              )}
                            </TableCell>
                            <TableCell className="whitespace-nowrap text-right align-top text-xs">
                              {formatQuantity(line.quantity)} {unitLabel(line.unit)}
                            </TableCell>
                            <TableCell className="whitespace-nowrap text-right align-top">
                              {formatCurrency(line.unit_price_net, quote.currency)}
                            </TableCell>
                            <TableCell className="whitespace-nowrap text-right align-top font-medium">
                              {formatCurrency(
                                (
                                  Number.parseFloat(line.quantity) *
                                  Number.parseFloat(line.unit_price_net)
                                ).toFixed(2),
                                quote.currency,
                              )}
                            </TableCell>
                            <TableCell className="whitespace-nowrap align-top text-xs">
                              {line.moq !== null ? `MOQ ${formatQuantity(line.moq)}` : '—'}
                              {line.pack_size !== null ? ` · ${line.pack_size} / pack` : ''}
                            </TableCell>
                            <TableCell className="min-w-40 align-top text-xs">
                              {packagingSummary(line.attributes)}
                            </TableCell>
                            <TableCell className="whitespace-nowrap align-top text-xs">
                              {line.delivery_days !== null ? `${line.delivery_days} day(s)` : '—'}
                            </TableCell>
                            <TableCell className="min-w-40 align-top text-xs">
                              {line.tiers.length > 0 ? (
                                <span className="block">
                                  {line.tiers
                                    .map(
                                      (tier) =>
                                        `${formatQuantity(tier.min_quantity)} → ${formatCurrency(
                                          tier.unit_price_net,
                                          quote.currency,
                                        )}`,
                                    )
                                    .join(', ')}
                                </span>
                              ) : null}
                              {line.notes ? (
                                <span className="block text-muted-foreground">{line.notes}</span>
                              ) : null}
                              {line.tiers.length === 0 && !line.notes ? '—' : null}
                            </TableCell>
                          </TableRow>
                          )
                        })}
                      </TableBody>
                    </Table>
                  </div>
                </section>
              </>
            ) : null}
          </div>

          <SheetFooter className="flex flex-wrap gap-2 border-t border-border p-4">
            <Button type="button" variant="outline" onClick={onClose}>
              Close
            </Button>
            {quote ? (
              <>
                {canAccept ? (
                  <Button
                    type="button"
                    variant="outline"
                    disabled={mutationPending}
                    onClick={() => accept.mutate(quote.id)}
                  >
                    {accept.isPending ? (
                      <Loader2 className="animate-spin" />
                    ) : (
                      <CheckCircle2 />
                    )}
                    Accept quote
                  </Button>
                ) : null}
                {canEditLines ? (
                  <Button
                    type="button"
                    variant="outline"
                    disabled={mutationPending}
                    onClick={() => setEditOpen(true)}
                  >
                    <Pencil />
                    Edit quote
                  </Button>
                ) : null}
                {canReject ? (
                  <Button
                    type="button"
                    variant="outline"
                    disabled={mutationPending}
                    onClick={() => setRejectOpen(true)}
                  >
                    <XCircle />
                    Reject quote
                  </Button>
                ) : null}
                {canDelete ? (
                  <Button
                    type="button"
                    variant="ghost"
                    className="text-destructive"
                    disabled={mutationPending}
                    onClick={() => setDeleteOpen(true)}
                  >
                    <Trash2 />
                    Delete quote
                  </Button>
                ) : null}
              </>
            ) : null}
          </SheetFooter>
        </SheetContent>
      </Sheet>

      {editOpen && quote ? (
        <EditSupplierQuoteDialog
          quote={quote}
          tenderId={tenderId}
          tenderItems={tenderItems}
          onClose={() => setEditOpen(false)}
        />
      ) : null}

      {rejectOpen && quote ? (
        <Dialog open onOpenChange={(open) => (!open ? setRejectOpen(false) : undefined)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Reject supplier quote</DialogTitle>
              <DialogDescription>
                Reject {quote.quote_reference} from {quote.supplier_name}. Rejected quotes stay in
                history but cannot be accepted for procurement.
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-1">
              <Label htmlFor="reject-supplier-quote-reason">Rejection reason (optional)</Label>
              <Textarea
                id="reject-supplier-quote-reason"
                rows={3}
                value={rejectReason}
                onChange={(event) => setRejectReason(event.target.value)}
                disabled={reject.isPending}
              />
            </div>
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => setRejectOpen(false)}
                disabled={reject.isPending}
              >
                Cancel
              </Button>
              <Button
                type="button"
                variant="destructive"
                disabled={reject.isPending}
                onClick={() => reject.mutate({ id: quote.id, reason: rejectReason })}
              >
                {reject.isPending ? <Loader2 className="animate-spin" /> : <XCircle />}
                Confirm rejection
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      ) : null}

      {deleteOpen && quote ? (
        <Dialog open onOpenChange={(open) => (!open ? setDeleteOpen(false) : undefined)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Delete supplier quote</DialogTitle>
              <DialogDescription>
                Permanently delete {quote.quote_reference} from {quote.supplier_name} and its{' '}
                {quote.lines.length} line(s)? This cannot be undone.
              </DialogDescription>
            </DialogHeader>
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => setDeleteOpen(false)}
                disabled={remove.isPending}
              >
                Cancel
              </Button>
              <Button
                type="button"
                variant="destructive"
                disabled={remove.isPending}
                onClick={() => remove.mutate(quote.id)}
              >
                {remove.isPending ? <Loader2 className="animate-spin" /> : <Trash2 />}
                Confirm deletion
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      ) : null}
    </>
  )
}
