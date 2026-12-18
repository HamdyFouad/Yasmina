import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Landmark, Loader2, Plus, Trash2 } from 'lucide-react'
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
import { InvoiceSellerWarning } from '@/features/invoices/invoice-seller-warning'
import { apiErrorMessage } from '@/lib/api-error'
import { createStandaloneInvoice, fetchInvoiceSellerProfile } from '@/lib/invoices-api'
import { formatCurrency } from '@/lib/utils'
import type { Currency, UnitOfMeasure } from '@/types/domain'

const UNITS: UnitOfMeasure[] = [
  'STUECK',
  'PACK',
  'KARTON',
  'PALETTE',
  'ROLLE',
  'KILOGRAMM',
  'LITER',
  'METER',
  'QUADRATMETER',
  'NOT_APPLICABLE',
]

// E-invoicing output (XRechnung/ZUGFeRD) is EUR-only.
const STANDALONE_CURRENCY: Currency = 'EUR'

interface StandaloneLine {
  key: string
  description: string
  quantity: string
  unit: UnitOfMeasure
  unitPriceNet: string
  vatRate: string
}

function isoDateAfterDays(days: number): string {
  const date = new Date()
  date.setDate(date.getDate() + days)
  return date.toISOString().slice(0, 10)
}

function newLine(index: number): StandaloneLine {
  return {
    key: `line-${Date.now()}-${index}`,
    description: '',
    quantity: '1',
    unit: 'STUECK',
    unitPriceNet: '0.00',
    vatRate: '0.19',
  }
}

function parseDecimalInput(raw: string): number | null {
  const normalized = raw.trim().replace(',', '.')
  if (!/^-?\d+(\.\d+)?$/.test(normalized)) {
    return null
  }
  const value = Number(normalized)
  return Number.isFinite(value) ? value : null
}

export function StandaloneInvoiceDialog({
  onClose,
  onCreated,
}: {
  onClose: () => void
  onCreated: (invoiceNumber: string) => void
}) {
  const queryClient = useQueryClient()
  const [buyerName, setBuyerName] = React.useState('')
  const [street, setStreet] = React.useState('')
  const [city, setCity] = React.useState('')
  const [postalCode, setPostalCode] = React.useState('')
  const [countryCode, setCountryCode] = React.useState('DE')
  const [vatId, setVatId] = React.useState('')
  const [email, setEmail] = React.useState('')
  const [buyerReference, setBuyerReference] = React.useState('')
  const [orderReference, setOrderReference] = React.useState('')
  const [dueDate, setDueDate] = React.useState(() => isoDateAfterDays(14))
  const [deliveryDate, setDeliveryDate] = React.useState('')
  const [paymentTerms, setPaymentTerms] = React.useState('Zahlbar innerhalb 14 Tagen netto.')
  const currency: Currency = STANDALONE_CURRENCY
  const [lines, setLines] = React.useState<StandaloneLine[]>(() => [newLine(1)])
  const [error, setError] = React.useState<string | null>(null)
  const sellerProfile = useQuery({
    queryKey: ['invoices', 'seller-profile'],
    queryFn: fetchInvoiceSellerProfile,
    staleTime: 60_000,
  })
  const sellerProfileBlocked = sellerProfile.data?.complete === false
  const sellerProfileLoading = sellerProfile.isLoading

  const netTotal = lines.reduce((sum, line) => {
    const quantity = parseDecimalInput(line.quantity)
    const price = parseDecimalInput(line.unitPriceNet)
    return sum + (quantity !== null && price !== null ? quantity * price : 0)
  }, 0)
  const vatTotal = lines.reduce((sum, line) => {
    const quantity = parseDecimalInput(line.quantity)
    const price = parseDecimalInput(line.unitPriceNet)
    const rate = parseDecimalInput(line.vatRate)
    return (
      sum +
      (quantity !== null && price !== null && rate !== null ? quantity * price * rate : 0)
    )
  }, 0)

  const create = useMutation({
    mutationFn: async () => {
      if (!buyerName.trim()) throw new Error('Enter the buyer name.')
      if (!street.trim()) throw new Error('Enter the buyer street.')
      if (!city.trim()) throw new Error('Enter the buyer city.')
      if (!postalCode.trim()) throw new Error('Enter the buyer postal code.')
      if (!/^[A-Za-z]{2}$/.test(countryCode.trim())) {
        throw new Error('Use a two-letter country code such as DE.')
      }
      if (!dueDate) throw new Error('Choose a due date.')
      const reference = buyerReference.trim()
      if (!reference) {
        throw new Error('Enter the buyer reference / Leitweg-ID.')
      }
      if (reference.length < 5 || reference.length > 46) {
        throw new Error('The buyer reference must be 5 to 46 characters long.')
      }
      const preparedLines = lines.map((line, index) => {
        const quantity = parseDecimalInput(line.quantity)
        const price = parseDecimalInput(line.unitPriceNet)
        const rate = parseDecimalInput(line.vatRate)
        if (!line.description.trim()) {
          throw new Error(`Line ${index + 1}: enter a description.`)
        }
        if (quantity === null || quantity <= 0) {
          throw new Error(`Line ${index + 1}: enter a positive quantity.`)
        }
        if (price === null || price < 0) {
          throw new Error(`Line ${index + 1}: enter a non-negative unit price.`)
        }
        if (rate === null || rate < 0 || rate > 1) {
          throw new Error(`Line ${index + 1}: enter a VAT rate between 0 and 1 (e.g. 0.19).`)
        }
        return {
          description: line.description.trim(),
          quantity: line.quantity.trim().replace(',', '.'),
          unit: line.unit,
          unit_price_net: price.toFixed(4),
          vat_rate: rate.toFixed(4),
        }
      })
      return createStandaloneInvoice({
        buyer_name: buyerName.trim(),
        buyer: {
          street: street.trim(),
          city: city.trim(),
          postal_code: postalCode.trim(),
          country_code: countryCode.trim().toUpperCase(),
          ...(vatId.trim() ? { vat_id: vatId.trim() } : {}),
          ...(email.trim() ? { email: email.trim() } : {}),
        },
        buyer_reference: reference,
        ...(orderReference.trim() ? { order_reference: orderReference.trim() } : {}),
        due_date: dueDate,
        ...(deliveryDate ? { delivery_date: deliveryDate } : {}),
        ...(paymentTerms.trim() ? { payment_terms: paymentTerms.trim() } : {}),
        currency,
        lines: preparedLines,
      })
    },
    onSuccess: async (result) => {
      toast.success(`Invoice ${result.invoice.invoice_number} issued`, {
        description: `Standalone invoice for ${buyerName.trim()} created.`,
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['invoices'] }),
        queryClient.invalidateQueries({ queryKey: ['ops'] }),
      ])
      onCreated(result.invoice.invoice_number)
      onClose()
    },
    onError: (mutationError) => setError(apiErrorMessage(mutationError)),
  })

  const updateLine = (key: string, patch: Partial<StandaloneLine>): void => {
    setLines((current) =>
      current.map((line) => (line.key === key ? { ...line, ...patch } : line)),
    )
  }

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    setError(null)
    create.mutate()
  }

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-3xl">
        <form className="space-y-4" onSubmit={handleSubmit}>
          <DialogHeader>
            <DialogTitle>Create standalone invoice</DialogTitle>
            <DialogDescription>
              Issue a gapless INV-YYYY-XXXX invoice with ZUGFeRD PDF, XRechnung XML and ERPNext
              outbox sync directly without a preceding customer offer.
            </DialogDescription>
          </DialogHeader>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1 sm:col-span-2">
              <Label htmlFor="standalone-buyer-name">Buyer name</Label>
              <Input
                id="standalone-buyer-name"
                value={buyerName}
                onChange={(event) => setBuyerName(event.target.value)}
                required
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="standalone-street">Street</Label>
              <Input
                id="standalone-street"
                value={street}
                onChange={(event) => setStreet(event.target.value)}
                required
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="standalone-city">City</Label>
              <Input
                id="standalone-city"
                value={city}
                onChange={(event) => setCity(event.target.value)}
                required
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="standalone-postal-code">Postal code</Label>
              <Input
                id="standalone-postal-code"
                value={postalCode}
                onChange={(event) => setPostalCode(event.target.value)}
                required
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="standalone-country-code">Country code</Label>
              <Input
                id="standalone-country-code"
                value={countryCode}
                maxLength={2}
                onChange={(event) => setCountryCode(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="standalone-vat-id">Buyer VAT ID (optional)</Label>
              <Input
                id="standalone-vat-id"
                value={vatId}
                onChange={(event) => setVatId(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="standalone-email">Buyer e-mail (optional)</Label>
              <Input
                id="standalone-email"
                type="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="standalone-buyer-reference">
                Buyer reference / Leitweg-ID <span aria-hidden="true">*</span>
              </Label>
              <Input
                id="standalone-buyer-reference"
                value={buyerReference}
                placeholder="Required, 5-46 characters"
                required
                minLength={5}
                maxLength={46}
                onChange={(event) => setBuyerReference(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="standalone-order-reference">Order reference</Label>
              <Input
                id="standalone-order-reference"
                value={orderReference}
                onChange={(event) => setOrderReference(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="standalone-due-date">Due date</Label>
              <Input
                id="standalone-due-date"
                type="date"
                value={dueDate}
                onChange={(event) => setDueDate(event.target.value)}
                required
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="standalone-delivery-date">Delivery date</Label>
              <Input
                id="standalone-delivery-date"
                type="date"
                value={deliveryDate}
                onChange={(event) => setDeliveryDate(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="standalone-currency">Currency</Label>
              <Input id="standalone-currency" value="EUR" readOnly disabled />
              <p className="text-xs text-muted-foreground">
                XRechnung and ZUGFeRD e-invoices are issued in EUR only.
              </p>
            </div>
            <div className="space-y-1 sm:col-span-2">
              <Label htmlFor="standalone-payment-terms">Payment terms</Label>
              <Input
                id="standalone-payment-terms"
                value={paymentTerms}
                onChange={(event) => setPaymentTerms(event.target.value)}
                disabled={create.isPending}
              />
            </div>
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <div>
                <h3 className="text-sm font-semibold">Invoice lines</h3>
                <p className="text-xs text-muted-foreground">
                  Enter descriptions, quantities, units, net prices and VAT rates.
                </p>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setLines((current) => [...current, newLine(current.length + 1)])}
                disabled={create.isPending}
              >
                <Plus />
                Add line
              </Button>
            </div>
            {lines.map((line, index) => (
              <div
                key={line.key}
                className="grid gap-2 rounded-md border border-border p-3 sm:grid-cols-12"
              >
                <div className="space-y-1 sm:col-span-4">
                  <Label htmlFor={`${line.key}-description`}>Description {index + 1}</Label>
                  <Input
                    id={`${line.key}-description`}
                    value={line.description}
                    onChange={(event) =>
                      updateLine(line.key, { description: event.target.value })
                    }
                    disabled={create.isPending}
                  />
                </div>
                <div className="space-y-1 sm:col-span-2">
                  <Label htmlFor={`${line.key}-quantity`}>Quantity {index + 1}</Label>
                  <Input
                    id={`${line.key}-quantity`}
                    inputMode="decimal"
                    value={line.quantity}
                    onChange={(event) => updateLine(line.key, { quantity: event.target.value })}
                    disabled={create.isPending}
                  />
                </div>
                <div className="space-y-1 sm:col-span-2">
                  <Label htmlFor={`${line.key}-unit`}>Unit {index + 1}</Label>
                  <Select
                    value={line.unit}
                    onValueChange={(value) =>
                      updateLine(line.key, { unit: value as UnitOfMeasure })
                    }
                    disabled={create.isPending}
                  >
                    <SelectTrigger id={`${line.key}-unit`}>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {UNITS.map((unit) => (
                        <SelectItem key={unit} value={unit}>
                          {unit}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-1 sm:col-span-2">
                  <Label htmlFor={`${line.key}-price`}>Unit price net {index + 1}</Label>
                  <Input
                    id={`${line.key}-price`}
                    inputMode="decimal"
                    value={line.unitPriceNet}
                    onChange={(event) => updateLine(line.key, { unitPriceNet: event.target.value })}
                    disabled={create.isPending}
                  />
                </div>
                <div className="space-y-1 sm:col-span-1">
                  <Label htmlFor={`${line.key}-vat`}>VAT {index + 1}</Label>
                  <Input
                    id={`${line.key}-vat`}
                    inputMode="decimal"
                    value={line.vatRate}
                    onChange={(event) => updateLine(line.key, { vatRate: event.target.value })}
                    disabled={create.isPending}
                  />
                </div>
                <div className="flex items-end sm:col-span-1">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    aria-label={`Remove line ${index + 1}`}
                    onClick={() =>
                      setLines((current) =>
                        current.length > 1
                          ? current.filter((item) => item.key !== line.key)
                          : current,
                      )
                    }
                    disabled={create.isPending || lines.length === 1}
                  >
                    <Trash2 />
                  </Button>
                </div>
              </div>
            ))}
          </div>

          <dl className="grid grid-cols-3 gap-2 rounded-md border border-border bg-muted/30 p-3 text-sm">
            <div>
              <dt className="text-xs text-muted-foreground">Net total</dt>
              <dd className="font-medium">{formatCurrency(netTotal.toFixed(2), currency)}</dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">VAT</dt>
              <dd className="font-medium">{formatCurrency(vatTotal.toFixed(2), currency)}</dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Gross total</dt>
              <dd className="font-medium">
                {formatCurrency((netTotal + vatTotal).toFixed(2), currency)}
              </dd>
            </div>
          </dl>

          <InvoiceSellerWarning />

          {error !== null ? (
            <p role="alert" className="rounded-md border border-destructive/40 bg-destructive/10 p-2 text-sm text-destructive">
              {error}
            </p>
          ) : null}

          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={create.isPending}>
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={
                create.isPending || sellerProfileBlocked || sellerProfileLoading
              }
            >
              {create.isPending ? <Loader2 className="animate-spin" /> : <Landmark />}
              Issue standalone invoice
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
