import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FileText, Loader2 } from 'lucide-react'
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
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { InvoiceSellerWarning } from '@/features/invoices/invoice-seller-warning'
import {
  INVOICE_FIELD_ORDER,
  InvoiceFields,
  applyCustomerToInvoiceForm,
  emptyInvoiceForm,
  toInvoicePayload,
  validateInvoiceForm,
} from '@/features/offers/invoice-fields'
import type { InvoiceField, InvoiceFormValues } from '@/features/offers/invoice-fields'
import { apiErrorMessage } from '@/lib/api-error'
import {
  createInvoiceFromOffer,
  fetchEligibleInvoiceOffers,
  fetchInvoiceSellerProfile,
  invoiceCandidateLabel,
} from '@/lib/invoices-api'
import { fetchCustomers } from '@/lib/master-data-api'
import { formatCurrency } from '@/lib/utils'
import type { CustomerOffer } from '@/types/domain'

export interface InvoiceOfferChoice {
  id: string
  offer_number: string
  customer_name: string
  customer_contact_email: string | null
  status: string
  currency: string
  total_gross: string
}

export function GenerateInvoiceDialog({
  offer,
  onClose,
  onCreated,
}: {
  offer?: InvoiceOfferChoice
  onClose: () => void
  onCreated: (invoiceNumber: string) => void
}) {
  const queryClient = useQueryClient()
  const formRef = React.useRef<HTMLFormElement>(null)
  const [selectedOfferId, setSelectedOfferId] = React.useState(offer?.id ?? '')
  const [selectedCustomerId, setSelectedCustomerId] = React.useState('')
  const [values, setValues] = React.useState<InvoiceFormValues>(() =>
    emptyInvoiceForm(offer?.customer_contact_email ?? null),
  )
  const [touched, setTouched] = React.useState<ReadonlySet<InvoiceField>>(new Set())
  const [attempted, setAttempted] = React.useState(false)

  const candidates = useQuery({
    queryKey: ['invoices', 'eligible-offers'],
    queryFn: fetchEligibleInvoiceOffers,
    enabled: offer === undefined,
    staleTime: 30_000,
  })
  const customers = useQuery({
    queryKey: ['master-data', 'customers', { active: true, limit: 200 }],
    queryFn: () => fetchCustomers({ active: true, limit: 200 }),
    staleTime: 60_000,
  })
  const sellerProfile = useQuery({
    queryKey: ['invoices', 'seller-profile'],
    queryFn: fetchInvoiceSellerProfile,
    staleTime: 60_000,
  })
  const sellerProfileBlocked = sellerProfile.data?.complete === false
  const sellerProfileLoading = sellerProfile.isLoading

  const selectedOffer: InvoiceOfferChoice | undefined =
    offer ??
    candidates.data?.find((candidate) => candidate.id === selectedOfferId)

  const errors = validateInvoiceForm(values)

  const create = useMutation({
    mutationFn: () => {
      if (selectedOffer === undefined) {
        throw new Error('Choose an approved offer first.')
      }
      return createInvoiceFromOffer({
        offer_id: selectedOffer.id,
        ...toInvoicePayload(values),
      })
    },
    onSuccess: async (result) => {
      toast.success(`Invoice ${result.invoice.invoice_number} issued`, {
        description: `ZUGFeRD PDF and XRechnung XML generated for ${selectedOffer?.offer_number ?? 'the offer'}.`,
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['invoices'] }),
        queryClient.invalidateQueries({ queryKey: ['invoices', 'eligible-offers'] }),
        queryClient.invalidateQueries({ queryKey: ['offers'] }),
        queryClient.invalidateQueries({ queryKey: ['offer'] }),
        queryClient.invalidateQueries({ queryKey: ['ops'] }),
      ])
      onCreated(result.invoice.invoice_number)
      onClose()
    },
  })

  const handleOfferChange = (offerId: string): void => {
    setSelectedOfferId(offerId)
    const candidate = candidates.data?.find((item) => item.id === offerId)
    if (candidate !== undefined) {
      setValues(emptyInvoiceForm(candidate.customer_contact_email))
      setTouched(new Set())
      setAttempted(false)
      setSelectedCustomerId('')
    }
  }

  const handleChange = (field: InvoiceField, value: string): void => {
    setValues((current) => ({ ...current, [field]: value }))
  }

  const handleSelectCustomer = (customerId: string): void => {
    setSelectedCustomerId(customerId)
    const customer = customers.data?.customers.find((item) => item.id === customerId)
    if (customer !== undefined) {
      setValues((current) => applyCustomerToInvoiceForm(current, customer))
    }
  }

  const handleBlur = (field: InvoiceField): void => {
    setTouched((current) => {
      const next = new Set(current)
      next.add(field)
      return next
    })
  }

  const focusFirstInvalid = (): void => {
    const first = INVOICE_FIELD_ORDER.find((field) => errors[field] !== undefined)
    if (first === undefined) {
      return
    }
    formRef.current?.querySelector<HTMLElement>(`#invoice-${first}`)?.focus()
  }

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    if (create.isPending) {
      return
    }
    setAttempted(true)
    if (selectedOffer === undefined) {
      return
    }
    if (Object.keys(errors).length > 0) {
      focusFirstInvalid()
      return
    }
    create.mutate()
  }

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-2xl">
        <form ref={formRef} noValidate className="space-y-4" onSubmit={handleSubmit}>
          <DialogHeader>
            <DialogTitle>Generate e-invoice</DialogTitle>
            <DialogDescription>
              Issues a gapless invoice with a GoBD hash-chained event log, a ZUGFeRD PDF/A-3 and a
              KoSIT-validated XRechnung 3.0 XML.
            </DialogDescription>
          </DialogHeader>

          {offer === undefined ? (
            <div className="space-y-1">
              <Label htmlFor="invoice-offer">Approved offer</Label>
              <p id="invoice-offer-hint" className="text-xs text-muted-foreground">
                Only approved, sent or accepted offers without an active invoice are listed.
              </p>
              <Select value={selectedOfferId} onValueChange={handleOfferChange}>
                <SelectTrigger id="invoice-offer" aria-describedby="invoice-offer-hint">
                  <SelectValue placeholder="Choose an offer" />
                </SelectTrigger>
                <SelectContent>
                  {(candidates.data ?? []).map((candidate) => (
                    <SelectItem key={candidate.id} value={candidate.id}>
                      {invoiceCandidateLabel(candidate)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {candidates.isSuccess && (candidates.data?.length ?? 0) === 0 ? (
                <p className="text-xs text-muted-foreground">
                  No approved offers are waiting for an invoice.
                </p>
              ) : null}
            </div>
          ) : (
            <dl className="grid grid-cols-3 gap-2 rounded-md border border-border bg-muted/40 p-3 text-sm">
              <div>
                <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">
                  Offer
                </dt>
                <dd className="font-mono text-xs">{offer.offer_number}</dd>
              </div>
              <div>
                <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">
                  Customer
                </dt>
                <dd>{offer.customer_name}</dd>
              </div>
              <div>
                <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">
                  Gross
                </dt>
                <dd>{formatCurrency(offer.total_gross, offer.currency)}</dd>
              </div>
            </dl>
          )}

          {selectedOffer !== undefined ? (
            <InvoiceFields
              enabled
              collapsible={false}
              onToggle={() => undefined}
              values={values}
              errors={errors}
              touched={touched}
              attempted={attempted}
              onChange={handleChange}
              onBlur={handleBlur}
              customers={customers.data?.customers ?? []}
              selectedCustomerId={selectedCustomerId}
              onSelectCustomer={handleSelectCustomer}
            />
          ) : null}

          <InvoiceSellerWarning />

          {create.isError ? (
            <p role="alert" className="rounded-md border border-destructive/40 bg-destructive/10 p-2 text-sm text-destructive">
              {apiErrorMessage(create.error)}
            </p>
          ) : null}

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              autoFocus
              disabled={create.isPending}
              onClick={onClose}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={
                create.isPending ||
                selectedOffer === undefined ||
                sellerProfileBlocked ||
                sellerProfileLoading
              }
            >
              {create.isPending ? (
                <Loader2 className="animate-spin" aria-hidden="true" />
              ) : (
                <FileText aria-hidden="true" />
              )}
              Issue invoice
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/**
 * Adapter used by the offers workspace, which already has the full offer model.
 */
export function invoiceChoiceFromOffer(offer: CustomerOffer): InvoiceOfferChoice {
  return {
    id: offer.id,
    offer_number: offer.offer_number,
    customer_name: offer.customer_name,
    customer_contact_email: offer.customer_contact_email,
    status: offer.status,
    currency: offer.currency,
    total_gross: offer.total_gross,
  }
}
