import { useMutation, useQueryClient } from '@tanstack/react-query'
import { FileCheck2, Loader2, RefreshCw, Sparkles } from 'lucide-react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { useAuth } from '@/features/auth/auth-context'
import { apiErrorMessage } from '@/lib/api-error'
import { reparseEmailMessage } from '@/lib/email-accounts-api'
import { formatCurrency, titleCase } from '@/lib/utils'
import type { EmailMessage } from '@/types/email'

function confidenceLabel(value: number): string {
  return `${Math.round(Math.max(0, Math.min(1, value)) * 100)}% confidence`
}

export function EmailQuoteCard({ message }: { message: EmailMessage }) {
  const queryClient = useQueryClient()
  const { hasRole } = useAuth()
  const quote = message.parsed_quote
  const extracted = message.quote_parse_status === 'extracted' && quote !== null
  const canReparse = hasRole('admin', 'sales')

  const reparse = useMutation({
    mutationFn: () => reparseEmailMessage(message.id),
    onSuccess: async (result) => {
      toast.success(
        result.status === 'extracted'
          ? result.draft_offer_created
            ? 'Supplier quote extracted and draft offer created'
            : 'Supplier quote re-parsed'
          : 'No supplier quote found in this message',
      )
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['email-messages'] }),
        queryClient.invalidateQueries({ queryKey: ['email-accounts'] }),
        queryClient.invalidateQueries({ queryKey: ['offers'] }),
        queryClient.invalidateQueries({ queryKey: ['notifications'] }),
      ])
    },
    onError: (error) => {
      toast.error('Quote re-parse failed', { description: apiErrorMessage(error) })
    },
  })

  if (message.direction !== 'inbound' || message.matched_tender_id === null) {
    return null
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
        <p className="mt-2 text-xs text-muted-foreground">
          No structured supplier quotation was found in this reply. Re-run the parser after the
          message is synced again, or use the action below.
        </p>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        {message.draft_offer_id !== null ? (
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
            The quote is extracted, but no draft offer is linked yet.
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
            Re-parse &amp; Create Draft Offer
          </Button>
        ) : null}
      </div>
    </div>
  )
}
