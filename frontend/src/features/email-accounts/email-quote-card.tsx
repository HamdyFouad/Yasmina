import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FileCheck2, Link2, Loader2, RefreshCw, Sparkles } from 'lucide-react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'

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
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { useAuth } from '@/features/auth/auth-context'
import { apiErrorMessage } from '@/lib/api-error'
import { linkEmailMessage, reparseEmailMessage } from '@/lib/email-accounts-api'
import { fetchTenders } from '@/lib/tenders-api'
import { formatCurrency, titleCase } from '@/lib/utils'
import type { EmailAttachment, EmailMessage } from '@/types/email'

function confidenceLabel(value: number): string {
  return `${Math.round(Math.max(0, Math.min(1, value)) * 100)}% confidence`
}

function describeAttachment(attachment: EmailAttachment): string {
  if (attachment.text_status === 'extracted') {
    return `${attachment.text_chars.toLocaleString('de-DE')} characters of text extracted`
  }
  if (attachment.text_status === 'no_text') {
    return attachment.error ?? 'no text layer (scanned file)'
  }
  if (attachment.text_status === 'unsupported') return 'file type is not parsed for quotes'
  if (attachment.text_status === 'quarantined') return 'blocked by the malware scan'
  if (attachment.text_status === 'too_large') return 'file is too large to parse'
  if (attachment.text_status === 'download_failed') return 'download from Zoho failed'
  if (attachment.text_status === 'failed') return attachment.error ?? 'text extraction failed'
  return 'not parsed yet'
}

function LinkEmailToTenderDialog({
  messageId,
  onClose,
}: {
  messageId: string
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const [search, setSearch] = React.useState('')
  const [tenderId, setTenderId] = React.useState('')
  const tenders = useQuery({
    queryKey: ['tenders', 'email-link', search],
    queryFn: () =>
      fetchTenders({
        limit: 50,
        ...(search.trim().length > 0 ? { q: search.trim() } : {}),
      }),
  })
  const link = useMutation({
    mutationFn: () => linkEmailMessage(messageId, tenderId),
    onSuccess: async (result) => {
      toast.success(
        result.supplier_quote_created
          ? 'Email linked and supplier quote created'
          : result.status === 'extracted'
            ? 'Email linked and supplier quote updated'
            : 'Email linked to tender',
        { description: result.message.matched_tender_number ?? undefined },
      )
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['email-messages'] }),
        queryClient.invalidateQueries({ queryKey: ['email-accounts'] }),
        queryClient.invalidateQueries({ queryKey: ['supplier-quotes'] }),
        queryClient.invalidateQueries({ queryKey: ['tender'] }),
        queryClient.invalidateQueries({ queryKey: ['tenders'] }),
        queryClient.invalidateQueries({ queryKey: ['offers'] }),
        queryClient.invalidateQueries({ queryKey: ['ops', 'notifications'] }),
      ])
      onClose()
    },
    onError: (error) => {
      toast.error('Could not link the email to a tender', {
        description: apiErrorMessage(error),
      })
    },
  })
  const options = tenders.data?.tenders ?? []

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Link email to tender</DialogTitle>
          <DialogDescription>
            Choose the tender this supplier reply belongs to. Yasmina links the supplier and parses
            the message (and its attachments) into a supplier quote.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1">
            <Label htmlFor="link-email-tender-search">Search tenders</Label>
            <Input
              id="link-email-tender-search"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Tender number, title or client"
              disabled={link.isPending}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="link-email-tender">Tender</Label>
            <Select value={tenderId} onValueChange={setTenderId} disabled={link.isPending}>
              <SelectTrigger id="link-email-tender">
                <SelectValue
                  placeholder={tenders.isLoading ? 'Loading tenders…' : 'Select a tender'}
                />
              </SelectTrigger>
              <SelectContent>
                {options.map((tender) => (
                  <SelectItem key={tender.id} value={tender.id}>
                    {tender.tender_number} – {tender.title}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            {!tenders.isLoading && options.length === 0 ? (
              <p className="text-xs text-muted-foreground">No tenders match this search.</p>
            ) : null}
          </div>
          {link.isError ? (
            <p role="alert" className="text-xs text-destructive">
              {apiErrorMessage(link.error)}
            </p>
          ) : null}
        </div>
        <DialogFooter>
          <Button type="button" variant="outline" onClick={onClose} disabled={link.isPending}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={tenderId === '' || link.isPending}
            onClick={() => link.mutate()}
          >
            {link.isPending ? <Loader2 className="animate-spin" /> : <Link2 />}
            Link and parse quote
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function EmailQuoteCard({ message }: { message: EmailMessage }) {
  const queryClient = useQueryClient()
  const { hasRole } = useAuth()
  const quote = message.parsed_quote
  const extracted = message.quote_parse_status === 'extracted' && quote !== null
  const canReparse = hasRole('admin', 'sales')
  const attachments = message.attachments ?? []
  const [linkOpen, setLinkOpen] = React.useState(false)

  const reparse = useMutation({
    mutationFn: () => reparseEmailMessage(message.id),
    onSuccess: async (result) => {
      const parsedAttachments = (result.message.attachments ?? []).filter(
        (attachment) => attachment.text_status === 'extracted',
      )
      const scannedPdf = (result.message.attachments ?? []).find(
        (attachment) =>
          attachment.filename.toLowerCase().endsWith('.pdf') &&
          (attachment.text_status === 'no_text' || attachment.text_status === 'failed'),
      )
      if (result.status === 'extracted') {
        if (result.warning != null && result.warning.length > 0) {
          toast.warning('Existing extracted quote preserved', {
            description: result.warning,
          })
        } else if ((result.supplier_quote_updated ?? result.updated) === false) {
          toast.warning('Supplier quote was not overwritten', {
            description:
              result.skipped_reason ??
              'The linked supplier quote is immutable in its current status.',
          })
        } else {
          toast.success(
            result.supplier_quote_created
              ? 'Supplier quote extracted and linked to tender'
              : 'Supplier quote updated from e-mail',
            {
              description:
                parsedAttachments.length > 0
                  ? `Parsed ${parsedAttachments.map((attachment) => attachment.filename).join(', ')}`
                  : undefined,
            },
          )
        }
      } else if (scannedPdf !== undefined) {
        toast.warning('No quote found in the PDF text', {
          description: `${scannedPdf.filename}: ${scannedPdf.error ?? 'no extractable text layer'}`,
        })
      } else {
        toast.warning('No supplier quote found in this message', {
          description:
            attachments.length > 0
              ? 'The attachments did not contain a readable quotation. Open them to read the content.'
              : 'The body contains no structured quotation.',
        })
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['email-messages'] }),
        queryClient.invalidateQueries({ queryKey: ['email-accounts'] }),
        queryClient.invalidateQueries({ queryKey: ['supplier-quotes'] }),
        queryClient.invalidateQueries({ queryKey: ['tender'] }),
        queryClient.invalidateQueries({ queryKey: ['tenders'] }),
        queryClient.invalidateQueries({ queryKey: ['offers'] }),
        queryClient.invalidateQueries({ queryKey: ['ops', 'notifications'] }),
      ])
    },
    onError: (error) => {
      toast.error('Quote re-parse failed', { description: apiErrorMessage(error) })
    },
  })

  if (message.direction !== 'inbound') {
    return null
  }

  if (message.matched_tender_id === null) {
    return (
      <div className="mt-3 rounded-md border border-border bg-muted/30 p-3">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-primary" aria-hidden="true" />
            <p className="text-sm font-medium">Unlinked supplier reply</p>
          </div>
          <Badge variant="outline">No tender linked</Badge>
        </div>
        <p className="mt-2 text-xs text-muted-foreground">
          This inbound message is not linked to a tender yet. Link it to parse the supplier quote
          and file it on the tender workspace.
        </p>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {canReparse ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setLinkOpen(true)}
            >
              <Link2 aria-hidden="true" />
              Link email to tender
            </Button>
          ) : null}
        </div>
        {linkOpen ? (
          <LinkEmailToTenderDialog
            messageId={message.id}
            onClose={() => setLinkOpen(false)}
          />
        ) : null}
      </div>
    )
  }

  return (
    <div className="mt-3 rounded-md border border-border bg-muted/30 p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-primary" aria-hidden="true" />
          <p className="text-sm font-medium">Extracted supplier quote</p>
        </div>
        {extracted && quote !== null ? (
          <Badge variant="success">{confidenceLabel(quote.confidence)}</Badge>
        ) : (
          <Badge variant="outline">No quote found</Badge>
        )}
      </div>

      {extracted && quote !== null ? (
        <>
          <dl className="mt-3 grid gap-2 text-xs sm:grid-cols-2 lg:grid-cols-3">
            {quote.total_amount_net !== null ? (
              <div>
                <dt className="font-medium text-muted-foreground">Total net</dt>
                <dd>{formatCurrency(quote.total_amount_net, quote.currency || 'EUR')}</dd>
              </div>
            ) : null}
            {quote.lead_time_text !== null ? (
              <div>
                <dt className="font-medium text-muted-foreground">Lead time</dt>
                <dd>{quote.lead_time_text}</dd>
              </div>
            ) : null}
            {quote.minimum_order_quantity !== null ? (
              <div>
                <dt className="font-medium text-muted-foreground">MOQ</dt>
                <dd>{quote.minimum_order_quantity}</dd>
              </div>
            ) : null}
            {quote.payment_terms !== null ? (
              <div>
                <dt className="font-medium text-muted-foreground">Payment terms</dt>
                <dd>{quote.payment_terms}</dd>
              </div>
            ) : null}
            {quote.quotation_validity !== null ? (
              <div>
                <dt className="font-medium text-muted-foreground">Validity</dt>
                <dd>{quote.quotation_validity}</dd>
              </div>
            ) : null}
            {quote.quote_reference !== null ? (
              <div>
                <dt className="font-medium text-muted-foreground">Quote reference</dt>
                <dd>{quote.quote_reference}</dd>
              </div>
            ) : null}
            {quote.incoterms != null && quote.incoterms.length > 0 ? (
              <div>
                <dt className="font-medium text-muted-foreground">Incoterms</dt>
                <dd>{quote.incoterms}</dd>
              </div>
            ) : null}
          </dl>

          {quote.line_items.length > 0 ? (
            <ul className="mt-3 space-y-1 text-xs">
              {quote.line_items.slice(0, 4).map((line, index) => (
                <li
                  key={`${line.position_number ?? 'pos'}-${index}`}
                  className="flex flex-wrap justify-between gap-2 border-t border-border/70 pt-1"
                >
                  <span className="min-w-0">
                    {line.position_number !== null ? `Pos. ${line.position_number} · ` : ''}
                    {line.description}
                    {line.quantity !== null ? ` · ${line.quantity} ${line.unit ?? ''}` : ''}
                    {line.pack_size != null ? ` · Pack size ${line.pack_size}` : ''}
                    {line.volume_tiers != null && line.volume_tiers.length > 0
                      ? ` · Volume tiers ${line.volume_tiers
                          .map(
                            (tier) =>
                              `${tier.min_quantity}=${formatCurrency(
                                tier.unit_price_net,
                                quote.currency || 'EUR',
                              )}`,
                          )
                          .join(', ')}`
                      : ''}
                  </span>
                  <span className="font-mono">
                    {line.unit_price_net !== null
                      ? formatCurrency(line.unit_price_net, quote.currency || 'EUR')
                      : '—'}
                  </span>
                </li>
              ))}
            </ul>
          ) : null}

          {quote.source_evidence.length > 0 ? (
            <details className="mt-3 text-xs text-muted-foreground">
              <summary className="cursor-pointer font-medium text-foreground">
                Extraction evidence
              </summary>
              <ul className="mt-1 list-disc space-y-1 pl-4">
                {quote.source_evidence.slice(0, 6).map((evidence) => (
                  <li key={evidence}>{evidence}</li>
                ))}
              </ul>
            </details>
          ) : null}
        </>
      ) : (
        <>
          <p className="mt-2 text-xs text-muted-foreground">
            No structured supplier quotation was found in this reply. Re-run the parser after the
            message is synced again, or use the action below.
          </p>
          {attachments.length > 0 ? (
            <ul className="mt-2 space-y-1 text-xs text-muted-foreground">
              {attachments.map((attachment) => (
                <li key={attachment.attachment_id} className="break-words">
                  <span className="font-medium text-foreground">{attachment.filename}</span>:{' '}
                  {describeAttachment(attachment)}
                </li>
              ))}
            </ul>
          ) : null}
          {attachments.some(
            (attachment) => attachment.text_status === 'extracted' && attachment.text_preview,
          ) ? (
            <details className="mt-2 text-xs text-muted-foreground">
              <summary className="cursor-pointer font-medium text-foreground">
                Extracted text preview
              </summary>
              {attachments
                .filter(
                  (attachment) =>
                    attachment.text_status === 'extracted' && Boolean(attachment.text_preview),
                )
                .map((attachment) => (
                  <div key={attachment.attachment_id} className="mt-1 space-y-1">
                    <p className="font-medium text-foreground">{attachment.filename}</p>
                    <p className="whitespace-pre-wrap break-words">{attachment.text_preview}</p>
                  </div>
                ))}
            </details>
          ) : null}
        </>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        {message.supplier_quote_id !== undefined && message.supplier_quote_id !== null ? (
          <>
            <Button asChild size="sm">
              <Link to={`/tenders?tender=${message.matched_tender_id}`}>
                <FileCheck2 aria-hidden="true" />
                View Supplier Quote on Tender
              </Link>
            </Button>
            {message.supplier_quote_reference !== undefined &&
            message.supplier_quote_reference !== null ? (
              <Badge variant="secondary">
                {message.supplier_quote_reference}
                {message.supplier_quote_status !== undefined &&
                message.supplier_quote_status !== null
                  ? ` · ${titleCase(message.supplier_quote_status)}`
                  : ''}
              </Badge>
            ) : null}
          </>
        ) : message.draft_offer_id !== null ? (
          <>
            <Button asChild size="sm">
              <Link to={`/offers?offer=${message.draft_offer_id}`}>
                <FileCheck2 aria-hidden="true" />
                Open Draft Offer
              </Link>
            </Button>
            {message.draft_offer_number !== null ? (
              <Badge variant="secondary">
                {message.draft_offer_number}
                {message.draft_offer_status !== null
                  ? ` · ${titleCase(message.draft_offer_status)}`
                  : ''}
              </Badge>
            ) : null}
          </>
        ) : extracted ? (
          <p className="text-xs text-muted-foreground">
            The quote is extracted, but no supplier quote record is linked yet.
          </p>
        ) : null}

        {canReparse ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={reparse.isPending}
            onClick={() => reparse.mutate()}
          >
            {reparse.isPending ? (
              <Loader2 className="animate-spin" aria-hidden="true" />
            ) : (
              <RefreshCw aria-hidden="true" />
            )}
            Re-parse &amp; Sync Supplier Quote
          </Button>
        ) : null}
      </div>
    </div>
  )
}
