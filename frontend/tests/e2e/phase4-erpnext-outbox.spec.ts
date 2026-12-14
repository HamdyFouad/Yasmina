import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

const JOBS = [
  {
    id: '11111111-1111-4111-8111-111111111111',
    offer_id: '22222222-2222-4222-8222-222222222222',
    offer_number: 'AN-2026-0001',
    doctype: 'Sales Order',
    reference_type: 'customer_offer',
    reference_id: '22222222-2222-4222-8222-222222222222',
    document_name: 'SO-2026-0001',
    status: 'succeeded',
    attempts: 1,
    max_attempts: 6,
    available_at: '2026-02-01T12:00:00+00:00',
    quotation_name: 'SO-2026-0001',
    last_error: null,
    created_at: '2026-02-01T11:00:00+00:00',
    updated_at: '2026-02-01T12:00:00+00:00',
  },
  {
    id: '33333333-3333-4333-8333-333333333333',
    offer_id: null,
    offer_number: 'INV-2026-0007',
    doctype: 'Payment Entry',
    reference_type: 'customer_invoice',
    reference_id: '44444444-4444-4444-8444-444444444444',
    document_name: null,
    status: 'failed',
    attempts: 6,
    max_attempts: 6,
    available_at: '2026-02-01T12:00:00+00:00',
    quotation_name: null,
    last_error: 'ERPNext 503: payment gateway unavailable',
    created_at: '2026-02-01T11:00:00+00:00',
    updated_at: '2026-02-01T12:00:00+00:00',
  },
  {
    id: '55555555-5555-4555-8555-555555555555',
    offer_id: null,
    offer_number: 'PO-2026-0001',
    doctype: 'Purchase Order',
    reference_type: 'purchase_order',
    reference_id: '66666666-6666-4666-8666-666666666666',
    document_name: 'PO-ERP-0001',
    status: 'succeeded',
    attempts: 1,
    max_attempts: 6,
    available_at: '2026-02-01T12:00:00+00:00',
    quotation_name: 'PO-ERP-0001',
    last_error: null,
    created_at: '2026-02-01T11:00:00+00:00',
    updated_at: '2026-02-01T12:00:00+00:00',
  },
  {
    id: '77777777-7777-4777-8777-777777777777',
    offer_id: null,
    offer_number: 'SUP-INV-2026-0001',
    doctype: 'Purchase Invoice',
    reference_type: 'supplier_invoice',
    reference_id: '88888888-8888-4888-8888-888888888888',
    document_name: 'PINV-ERP-0001',
    status: 'succeeded',
    attempts: 1,
    max_attempts: 6,
    available_at: '2026-02-01T12:00:00+00:00',
    quotation_name: 'PINV-ERP-0001',
    last_error: null,
    created_at: '2026-02-01T11:00:00+00:00',
    updated_at: '2026-02-01T12:00:00+00:00',
  },
]

test('shows generic ERPNext documents, their names and the document filter', async ({ page }) => {
  const outboxRequests: URL[] = []

  await page.route('**/api/v1/ops/outbox?**', async (route) => {
    const url = new URL(route.request().url())
    outboxRequests.push(url)
    const doctype = url.searchParams.get('doctype')
    const status = url.searchParams.get('status')
    const jobs = JOBS.filter(
      (job) =>
        (doctype === null || job.doctype === doctype) &&
        (status === null || job.status === status),
    )
    await route.fulfill({
      status: 200,
      json: {
        jobs,
        total: jobs.length,
        limit: 25,
        offset: 0,
        doctype_counts: {
          'Sales Order': 1,
          'Payment Entry': 1,
          'Purchase Order': 1,
          'Purchase Invoice': 1,
        },
      },
    })
  })

  await login(page, fixtures.admin)
  await page.goto('/ops/outbox')

  await expect(page.getByRole('heading', { name: 'ERPNext outbox' })).toBeVisible()
  await expect(page.getByRole('columnheader', { name: 'Reference' })).toBeVisible()

  const salesOrderRow = page.getByRole('row').filter({ hasText: 'AN-2026-0001' })
  await expect(salesOrderRow).toContainText('Sales Order')
  await expect(salesOrderRow).toContainText('SO-2026-0001')

  const paymentRow = page.getByRole('row').filter({ hasText: 'INV-2026-0007' })
  await expect(paymentRow).toContainText('Payment')
  await expect(paymentRow).toContainText('ERPNext 503')
  await expect(
    paymentRow.getByRole('button', { name: /Retry Payment Entry INV-2026-0007/ }),
  ).toBeVisible()

  // Quick links deep-link offers, invoices, purchase orders and purchase invoices.
  await expect(salesOrderRow.getByRole('link', { name: /Open offer AN-2026-0001/ })).toBeVisible()
  await expect(
    paymentRow.getByRole('link', { name: /Open invoice for payment INV-2026-0007/ }),
  ).toBeVisible()
  await expect(
    page.getByRole('link', { name: /Open purchase order PO-2026-0001/ }),
  ).toBeVisible()
  await expect(
    page.getByRole('link', { name: /Open purchase invoice SUP-INV-2026-0001/ }),
  ).toBeVisible()

  const documentFilter = page.getByRole('combobox', { name: 'Document' })
  await documentFilter.click()
  await expect(page.getByRole('option', { name: 'Sales Order (1)' })).toBeVisible()
  await expect(page.getByRole('option', { name: 'Payment Entry (1)' })).toBeVisible()
  await page.getByRole('option', { name: 'Payment Entry (1)' }).click()

  await expect(page).toHaveURL(/doctype=Payment(?:\+|%20)Entry/)
  await expect(page.getByText('Payment for INV-2026-0007')).toBeVisible()
  await expect(page.getByText('AN-2026-0001')).toHaveCount(0)
  expect(outboxRequests.at(-1)?.searchParams.get('doctype')).toBe('Payment Entry')
})
