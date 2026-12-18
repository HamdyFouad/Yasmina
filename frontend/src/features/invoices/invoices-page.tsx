import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  CreditCard,
  Download,
  Eye,
  FileDown,
  FilePlus2,
  Loader2,
  Play,
  ReceiptText,
  RefreshCw,
} from 'lucide-react'
import { useSearchParams } from 'react-router-dom'
import { toast } from 'sonner'

import { EmptyState } from '@/components/empty-state'
import { PageHeader } from '@/components/page-header'
import { StatusBadge } from '@/components/status-badge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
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
import { Skeleton } from '@/components/ui/skeleton'
import { useAuth } from '@/features/auth/auth-context'
import { GenerateInvoiceDialog } from '@/features/invoices/generate-invoice-dialog'
import { InvoiceDetailSheet } from '@/features/invoices/invoice-detail-sheet'
import { InvoiceSellerWarning } from '@/features/invoices/invoice-seller-warning'
import { StandaloneInvoiceDialog } from '@/features/invoices/standalone-invoice-dialog'
import { apiErrorMessage } from '@/lib/api-error'
import { invoiceOutstanding, parseMoneyInput } from '@/lib/invoice-utils'
import {
  downloadInvoiceDocument,
  fetchInvoices,
  recordInvoicePayment,
  runInvoiceDunning,
} from '@/lib/invoices-api'
import { formatCurrency, formatDate } from '@/lib/utils'
import type { Invoice, InvoiceDocumentFormat, InvoiceStatus } from '@/types/domain'

const PAGE_SIZE = 10

const STATUS_OPTIONS: { value: InvoiceStatus | 'ALL'; label: string }[] = [
  { value: 'ALL', label: 'All statuses' },
  { value: 'DRAFT', label: 'Draft' },
  { value: 'ISSUED', label: 'Issued' },
  { value: 'PARTIALLY_PAID', label: 'Partially paid' },
  { value: 'PAID', label: 'Paid' },
  { value: 'OVERDUE', label: 'Overdue' },
  { value: 'PARTIALLY_CREDITED', label: 'Partially credited' },
  { value: 'CREDITED', label: 'Credited' },
  { value: 'CANCELLED', label: 'Cancelled' },
]

function isInvoiceStatus(value: string): value is InvoiceStatus {
  return STATUS_OPTIONS.some((option) => option.value === value && option.value !== 'ALL')
}

function remainingAmount(invoice: Invoice): number {
  return invoiceOutstanding(invoice)
}

function PaymentDialog({
  invoice,
  onClose,
}: {
  invoice: Invoice
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const [amount, setAmount] = React.useState(() => remainingAmount(invoice).toFixed(2))
  const [reference, setReference] = React.useState('')
  const [validationError, setValidationError] = React.useState<string | null>(null)

  const payment = useMutation({
    mutationFn: (payload: { amount: string; reference?: string }) =>
      recordInvoicePayment(invoice.id, payload),
    onSuccess: async () => {
      toast.success('Payment recorded', {
        description: `${invoice.invoice_number} was updated.`,
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['invoices'] }),
        queryClient.invalidateQueries({ queryKey: ['ops', 'summary'] }),
      ])
      onClose()
    },
  })

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    const parsed = parseMoneyInput(amount)
    if (parsed === null) {
      setValidationError('Enter a positive payment amount with up to two decimal places.')
      return
    }
    const open = remainingAmount(invoice)
    if (parsed > open + 0.005) {
      setValidationError(`The open amount is ${formatCurrency(open.toFixed(2), invoice.currency)}.`)
      return
    }
    setValidationError(null)
    payment.mutate({
      amount: parsed.toFixed(2),
      ...(reference.trim().length > 0 ? { reference: reference.trim() } : {}),
    })
  }

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Mark invoice as paid</DialogTitle>
          <DialogDescription>
            {invoice.invoice_number} · open amount{' '}
            {formatCurrency(remainingAmount(invoice).toFixed(2), invoice.currency)}
          </DialogDescription>
        </DialogHeader>
        <form className="space-y-4" onSubmit={handleSubmit}>
          <div className="space-y-1.5">
            <Label htmlFor="payment-amount">Amount ({invoice.currency})</Label>
            <Input
              id="payment-amount"
              inputMode="decimal"
              value={amount}
              onChange={(event) => setAmount(event.target.value)}
              disabled={payment.isPending}
              required
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="payment-reference">Bank reference (optional)</Label>
            <Input
              id="payment-reference"
              value={reference}
              onChange={(event) => setReference(event.target.value)}
              placeholder="e.g. BANK-2026-0042"
              disabled={payment.isPending}
            />
          </div>
          {validationError !== null ? (
            <p role="alert" className="text-sm text-destructive">
              {validationError}
            </p>
          ) : null}
          {payment.isError ? (
            <p role="alert" className="text-sm text-destructive">
              {apiErrorMessage(payment.error)}
            </p>
          ) : null}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={payment.isPending}>
              Cancel
            </Button>
            <Button type="submit" disabled={payment.isPending}>
              {payment.isPending ? <Loader2 className="animate-spin" /> : <CreditCard />}
              Record payment
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function DunningDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient()
  const [dryRun, setDryRun] = React.useState(true)
  const [result, setResult] = React.useState<Awaited<ReturnType<typeof runInvoiceDunning>> | null>(
    null,
  )
  const run = useMutation({
    mutationFn: () => runInvoiceDunning({ dry_run: dryRun }),
    onSuccess: async (response) => {
      setResult(response)
      const lines = response.sent.map(
        (item) =>
          `${item.invoice_number}: level ${item.level} → ${item.recipient} (${item.amount_due}, ${item.days_overdue} day(s) overdue)`,
      )
      toast.success(
        dryRun ? 'Dunning check complete (dry run)' : 'Dunning check complete',
        {
          description:
            lines.length > 0
              ? `${lines.slice(0, 3).join(' · ')}${lines.length > 3 ? ` · +${lines.length - 3} more` : ''}`
              : `${response.candidates} candidate(s), ${response.sent_count} reminder(s)${
                  dryRun ? ' previewed' : ' sent'
                }${response.skipped > 0 ? `, ${response.skipped} skipped` : ''}.`,
        },
      )
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['invoices'] }),
        queryClient.invalidateQueries({ queryKey: ['ops'] }),
      ])
    },
  })

  const close = (): void => {
    onClose()
  }

  return (
    <Dialog open onOpenChange={(open) => (!open ? close() : undefined)}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>Run dunning check</DialogTitle>
          <DialogDescription>
            Evaluates overdue invoices and sends the next reminder level through connected Zoho Mail
            with SMTP fallback. Level 1 goes out after{' '}
            <span className="font-medium">the configured first reminder window</span>, level 2 after
            the second.
          </DialogDescription>
        </DialogHeader>
        {result === null ? (
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault()
              run.mutate()
            }}
          >
            <div className="flex items-start gap-2">
              <input
                id="dunning-dry-run"
                name="dry_run"
                type="checkbox"
                className="mt-0.5 h-4 w-4 rounded border-border"
                checked={dryRun}
                onChange={(event) => setDryRun(event.target.checked)}
                disabled={run.isPending}
              />
              <div className="space-y-1">
                <Label htmlFor="dunning-dry-run">Dry run (preview only)</Label>
                <p className="text-xs text-muted-foreground">
                  Uncheck to deliver the reminders through connected Zoho Mail or SMTP.
                </p>
              </div>
            </div>
            {run.isError ? (
              <p role="alert" className="text-sm text-destructive">
                {apiErrorMessage(run.error)}
              </p>
            ) : null}
            <DialogFooter>
              <Button type="button" variant="outline" onClick={onClose} disabled={run.isPending}>
                Cancel
              </Button>
              <Button type="submit" disabled={run.isPending}>
                {run.isPending ? <Loader2 className="animate-spin" /> : <Play />}
                Run check
              </Button>
            </DialogFooter>
          </form>
        ) : (
          <div className="space-y-4">
            <p className="text-sm text-muted-foreground">
              {result.dry_run ? 'Preview' : 'Sent'}: {result.sent_count} reminder(s) of{' '}
              {result.candidates} candidate(s)
              {result.skipped > 0 ? `, ${result.skipped} skipped` : ''}.
            </p>
            {result.sent.length === 0 ? (
              <p className="rounded-md border border-border bg-muted/30 p-3 text-sm">
                No invoice currently needs a reminder.
              </p>
            ) : (
              <ul className="max-h-64 space-y-2 overflow-y-auto" aria-label="Dunning preview list">
                {result.sent.map((item) => (
                  <li
                    key={`${item.invoice_id}-${item.level}`}
                    className="rounded-md border border-border p-2.5 text-sm"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-medium">{item.invoice_number}</span>
                      <Badge variant="warning">Level {item.level}</Badge>
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {item.recipient} · {item.amount_due} · {item.days_overdue} day(s) overdue
                    </p>
                  </li>
                ))}
              </ul>
            )}
            <DialogFooter>
              <Button type="button" onClick={close}>
                Close
              </Button>
            </DialogFooter>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}

export function InvoicesPage() {
  const { hasRole } = useAuth()
  const captionId = React.useId()
  const [searchParams, setSearchParams] = useSearchParams()
  const linkedInvoiceId = searchParams.get('invoice')
  const [status, setStatus] = React.useState<InvoiceStatus | null>(null)
  const [page, setPage] = React.useState(0)
  const [downloading, setDownloading] = React.useState<string | null>(null)
  const [payingInvoice, setPayingInvoice] = React.useState<Invoice | null>(null)
  const [creatingInvoice, setCreatingInvoice] = React.useState(false)
  const [standaloneOpen, setStandaloneOpen] = React.useState(false)
  const [dunningOpen, setDunningOpen] = React.useState(false)
  const [detailInvoice, setDetailInvoice] = React.useState<{
    id: string
    number: string
  } | null>(null)

  const canMarkPaid = hasRole('admin')
  const canCreateInvoice = hasRole('sales', 'admin')
  const offset = page * PAGE_SIZE
  const invoices = useQuery({
    queryKey: ['invoices', { status, offset }],
    queryFn: () =>
      fetchInvoices({
        limit: PAGE_SIZE,
        offset,
        ...(status !== null ? { status } : {}),
      }),
  })

  const total = invoices.data?.count ?? 0
  const rows = invoices.data?.invoices ?? []
  const linkedInvoice = rows.find((invoice) => invoice.id === linkedInvoiceId) ?? null
  const detailInvoiceId = detailInvoice?.id ?? linkedInvoiceId
  const detailInvoiceNumber = detailInvoice?.number ?? linkedInvoice?.invoice_number ?? null
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const rangeStart = total === 0 ? 0 : offset + 1
  const rangeEnd = offset + rows.length

  const handleStatusChange = (value: string): void => {
    setStatus(isInvoiceStatus(value) ? value : null)
    setPage(0)
  }

  const handleDownload = async (
    invoice: Invoice,
    format: InvoiceDocumentFormat,
  ): Promise<void> => {
    const key = `${invoice.id}:${format}`
    setDownloading(key)
    try {
      await downloadInvoiceDocument(
        invoice.id,
        format,
        `${invoice.invoice_number}.${format === 'zugferd' ? 'pdf' : 'xml'}`,
      )
      toast.success('Invoice document downloaded')
    } catch (error) {
      toast.error('Download failed', { description: apiErrorMessage(error) })
    } finally {
      setDownloading(null)
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Invoices & billing"
        description="Paginated invoices with GoBD status, totals and compliant document downloads."
        actions={
          <div className="flex flex-wrap gap-2">
            {canCreateInvoice ? (
              <>
                <Button type="button" size="sm" onClick={() => setCreatingInvoice(true)}>
                  <FilePlus2 />
                  Create Invoice from Offer
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => setStandaloneOpen(true)}
                >
                  <FilePlus2 />
                  New Standalone Invoice
                </Button>
              </>
            ) : null}
            {canMarkPaid ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setDunningOpen(true)}
              >
                <Play />
                Run Dunning Check
              </Button>
            ) : null}
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={invoices.isFetching}
              onClick={() => void invoices.refetch()}
            >
              {invoices.isFetching ? <Loader2 className="animate-spin" /> : <RefreshCw />}
              Refresh
            </Button>
          </div>
        }
      />

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <label htmlFor="invoice-status" className="text-sm text-muted-foreground">
            Status
          </label>
          <Select value={status ?? 'ALL'} onValueChange={handleStatusChange}>
            <SelectTrigger id="invoice-status" className="w-48">
              <SelectValue placeholder="All statuses" />
            </SelectTrigger>
            <SelectContent>
              {STATUS_OPTIONS.map((option) => (
                <SelectItem key={option.value} value={option.value}>
                  {option.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <p className="text-xs text-muted-foreground">
          {total.toLocaleString('de-DE')} invoice(s) visible to your role
        </p>
      </div>

      <InvoiceSellerWarning />

      {invoices.isLoading ? (
        <Card>
          <CardContent className="space-y-3 p-5">
            {Array.from({ length: 5 }, (_, index) => (
              <Skeleton key={index} className="h-10 w-full" />
            ))}
          </CardContent>
        </Card>
      ) : invoices.isError ? (
        <Card>
          <CardContent className="flex flex-col items-center gap-3 p-10 text-center">
            <AlertTriangle className="h-6 w-6 text-destructive" />
            <div>
              <p className="text-sm font-medium">Could not load invoices</p>
              <p className="text-xs text-muted-foreground">{apiErrorMessage(invoices.error)}</p>
            </div>
            <Button variant="outline" size="sm" onClick={() => void invoices.refetch()}>
              <RefreshCw />
              Retry
            </Button>
          </CardContent>
        </Card>
      ) : rows.length === 0 ? (
        <EmptyState
          icon={ReceiptText}
          title="No invoices found"
          description={
            status === null
              ? 'Create an invoice directly or from an approved customer offer to issue the first invoice.'
              : 'No invoices match the selected status filter.'
          }
          hint="Every invoice carries a gapless number and a hash-chained event log."
        />
      ) : (
        <Card>
          <div
            role="region"
            aria-labelledby={captionId}
            aria-busy={invoices.isFetching}
            tabIndex={0}
            className="stacked-table max-h-[70vh] overflow-auto focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
          >
            <table className="w-full min-w-[1120px] border-collapse text-sm">
              <caption id={captionId} className="sr-only">
                Invoices with status, totals, documents and billing actions
              </caption>
              <thead className="sticky top-0 z-10 bg-card shadow-sm">
                <tr className="border-b border-border">
                  <th
                    scope="col"
                    className="h-10 px-3 text-left align-middle text-xs font-medium uppercase tracking-wide text-muted-foreground"
                  >
                    Invoice
                  </th>
                  <th
                    scope="col"
                    className="h-10 px-3 text-left align-middle text-xs font-medium uppercase tracking-wide text-muted-foreground"
                  >
                    Issued / due
                  </th>
                  <th
                    scope="col"
                    className="h-10 px-3 text-left align-middle text-xs font-medium uppercase tracking-wide text-muted-foreground"
                  >
                    Status
                  </th>
                  <th
                    scope="col"
                    className="h-10 px-3 text-left align-middle text-xs font-medium uppercase tracking-wide text-muted-foreground"
                  >
                    Dunning
                  </th>
                  <th
                    scope="col"
                    className="h-10 px-3 text-right align-middle text-xs font-medium uppercase tracking-wide text-muted-foreground"
                  >
                    Net
                  </th>
                  <th
                    scope="col"
                    className="h-10 px-3 text-right align-middle text-xs font-medium uppercase tracking-wide text-muted-foreground"
                  >
                    VAT
                  </th>
                  <th
                    scope="col"
                    className="h-10 px-3 text-right align-middle text-xs font-medium uppercase tracking-wide text-muted-foreground"
                  >
                    Gross
                  </th>
                  <th
                    scope="col"
                    className="h-10 px-3 text-right align-middle text-xs font-medium uppercase tracking-wide text-muted-foreground"
                  >
                    Paid
                  </th>
                  <th
                    scope="col"
                    className="h-10 px-3 text-left align-middle text-xs font-medium uppercase tracking-wide text-muted-foreground"
                  >
                    Documents
                  </th>
                  <th
                    scope="col"
                    className="h-10 px-3 text-right align-middle text-xs font-medium uppercase tracking-wide text-muted-foreground"
                  >
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((invoice) => {
                  const open = remainingAmount(invoice)
                  const paidUp =
                    invoice.status === 'PAID' ||
                    invoice.status === 'CREDITED' ||
                    invoice.status === 'CANCELLED'
                  return (
                    <tr
                      key={invoice.id}
                      className="border-b border-border transition-colors last:border-0 hover:bg-muted/50"
                    >
                      <th
                        scope="row"
                        className="px-3 py-3 text-left align-top font-mono text-sm font-medium"
                      >
                        {invoice.invoice_number}
                        <span className="block font-sans text-xs font-normal text-muted-foreground">
                          {invoice.vat_breakdown.length} VAT rate(s)
                        </span>
                      </th>
                      <td
                        data-label="Issued / due"
                        className="whitespace-nowrap px-3 py-3 align-top text-sm"
                      >
                        <div>{formatDate(invoice.issue_date)}</div>
                        <div className="text-xs text-muted-foreground">
                          {formatDate(invoice.due_date)}
                        </div>
                      </td>
                      <td data-label="Status" className="px-3 py-3 align-top">
                        <StatusBadge status={invoice.status} />
                      </td>
                      <td data-label="Dunning" className="px-3 py-3 align-top">
                        {invoice.dunning_level > 0 ? (
                          <div className="space-y-1">
                            <Badge variant="warning">Level {invoice.dunning_level}</Badge>
                            {invoice.dunning_last_sent_at !== null ? (
                              <p className="text-xs text-muted-foreground">
                                {formatDate(invoice.dunning_last_sent_at)}
                              </p>
                            ) : null}
                          </div>
                        ) : (
                          <span className="text-xs text-muted-foreground">—</span>
                        )}
                      </td>
                      <td
                        data-label="Net"
                        className="whitespace-nowrap px-3 py-3 text-right align-top"
                      >
                        {formatCurrency(invoice.total_net, invoice.currency)}
                      </td>
                      <td
                        data-label="VAT"
                        className="whitespace-nowrap px-3 py-3 text-right align-top"
                      >
                        {formatCurrency(invoice.total_vat, invoice.currency)}
                      </td>
                      <td
                        data-label="Gross"
                        className="whitespace-nowrap px-3 py-3 text-right align-top font-medium"
                      >
                        {formatCurrency(invoice.total_gross, invoice.currency)}
                      </td>
                      <td
                        data-label="Paid"
                        className="whitespace-nowrap px-3 py-3 text-right align-top"
                      >
                        {formatCurrency(invoice.paid_amount, invoice.currency)}
                      </td>
                      <td data-label="Documents" className="px-3 py-3 align-top">
                        <div className="flex flex-wrap items-center gap-1">
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            title="Download ZUGFeRD PDF/A-3"
                            aria-label={`Download ZUGFeRD PDF for ${invoice.invoice_number}`}
                            disabled={downloading !== null}
                            onClick={() => void handleDownload(invoice, 'zugferd')}
                          >
                            {downloading === `${invoice.id}:zugferd` ? (
                              <Loader2 className="animate-spin" aria-hidden="true" />
                            ) : (
                              <Download aria-hidden="true" />
                            )}
                            PDF
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            title="Download XRechnung XML"
                            aria-label={`Download XRechnung XML for ${invoice.invoice_number}`}
                            disabled={downloading !== null}
                            onClick={() => void handleDownload(invoice, 'xrechnung')}
                          >
                            {downloading === `${invoice.id}:xrechnung` ? (
                              <Loader2 className="animate-spin" aria-hidden="true" />
                            ) : (
                              <FileDown aria-hidden="true" />
                            )}
                            XML
                          </Button>
                        </div>
                      </td>
                      <td data-label="Actions" className="px-3 py-3 align-top">
                        <div className="flex flex-wrap items-center justify-end gap-1">
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            aria-label={`View invoice ${invoice.invoice_number}`}
                            onClick={() =>
                              setDetailInvoice({
                                id: invoice.id,
                                number: invoice.invoice_number,
                              })
                            }
                          >
                            <Eye aria-hidden="true" />
                            Details
                          </Button>
                          {canMarkPaid && !paidUp && open > 0 ? (
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              onClick={() => setPayingInvoice(invoice)}
                            >
                              <CreditCard aria-hidden="true" />
                              Mark as paid
                            </Button>
                          ) : null}
                        </div>
                        {!canMarkPaid && !paidUp && open > 0 ? (
                          <span className="mt-1 block text-right text-xs text-muted-foreground">
                            Admin only
                          </span>
                        ) : null}
                        {paidUp ? (
                          <span className="mt-1 block text-right text-xs text-muted-foreground">
                            Closed
                          </span>
                        ) : null}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-xs text-muted-foreground">
          {total === 0 ? 'No results' : `Showing ${rangeStart}–${rangeEnd} of ${total}`}
        </p>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={page === 0 || invoices.isFetching}
            onClick={() => setPage((current) => Math.max(0, current - 1))}
          >
            <ChevronLeft />
            Previous
          </Button>
          <span className="text-xs text-muted-foreground">
            Page {page + 1} of {pageCount}
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={page + 1 >= pageCount || invoices.isFetching}
            onClick={() => setPage((current) => current + 1)}
          >
            Next
            <ChevronRight />
          </Button>
        </div>
      </div>

      {payingInvoice !== null ? (
        <PaymentDialog
          key={payingInvoice.id}
          invoice={payingInvoice}
          onClose={() => setPayingInvoice(null)}
        />
      ) : null}

      {creatingInvoice ? (
        <GenerateInvoiceDialog
          onClose={() => setCreatingInvoice(false)}
          onCreated={() => setCreatingInvoice(false)}
        />
      ) : null}

      {standaloneOpen ? (
        <StandaloneInvoiceDialog
          onClose={() => setStandaloneOpen(false)}
          onCreated={() => setStandaloneOpen(false)}
        />
      ) : null}

      {dunningOpen ? <DunningDialog onClose={() => setDunningOpen(false)} /> : null}

      <InvoiceDetailSheet
        invoiceId={detailInvoiceId}
        invoiceNumber={detailInvoiceNumber}
        onOpenChange={(open) => {
          if (!open) {
            setDetailInvoice(null)
            if (linkedInvoiceId !== null) {
              const next = new URLSearchParams(searchParams)
              next.delete('invoice')
              setSearchParams(next, { replace: true })
            }
          }
        }}
      />
    </div>
  )
}
