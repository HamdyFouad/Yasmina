import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

type Json = Record<string, unknown>

function offer(overrides: Json): Json {
  return {
    id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    offer_number: 'AN-P3-APPROVED',
    customer_name: 'Stadt Muster',
    customer_contact_email: 'einkauf@example.com',
    customer_reference: 'P3-REF',
    tender_id: null,
    supplier_id: null,
    supplier_name: null,
    supplier_email: null,
    source_email_id: null,
    source_email_subject: null,
    status: 'APPROVED',
    currency: 'EUR',
    lines: [
      {
        id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
        offer_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
        position_number: '1.1',
        description: 'Nitrilhandschuhe blau Gr. M',
        tender_item_id: null,
        supplier_quote_line_id: null,
        quantity: '10.0000',
        unit: 'KARTON',
        cost_unit_price_net: '10.0000',
        margin_rate: '0.1500',
        unit_price_net: '11.5000',
        total_net: '115.00',
        vat_rate: '0.1900',
      },
    ],
    margin_rate: '0.1500',
    total_net: '115.00',
    vat_rate: '0.1900',
    total_vat: '21.85',
    total_gross: '136.85',
    valid_until: '2026-12-31',
    owner: fixtures.admin.username,
    approved_by: 'e2e-approver',
    approved_at: '2026-03-01T09:00:00Z',
    self_approved: false,
    ed25519_approval_signature: 'c2lnbmF0dXJl',
    approval_payload_hash: 'a'.repeat(64),
    erpnext_quotation_name: null,
    invoice_artifacts: {},
    gaeb_export_path: null,
    payment_terms: null,
    delivery_terms: null,
    notes: null,
    created_at: '2026-03-01T09:00:00Z',
    updated_at: '2026-03-01T09:00:00Z',
    ...overrides,
  }
}

async function mockInvoiceSupport(page: import('@playwright/test').Page): Promise<void> {
  await page.route('**/api/v1/customers**', async (route) => {
    await route.fulfill({
      status: 200,
      json: { customers: [], count: 0, limit: 200, offset: 0 },
    })
  })
  await page.route('**/api/v1/invoices/seller-profile', async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        complete: true,
        missing_fields: [],
        required_fields: ['COMPANY_NAME', 'COMPANY_STREET', 'COMPANY_POSTAL_CODE', 'COMPANY_CITY'],
        company_name: 'OneEuro',
        street: 'Wohltbergstr. 21',
        postal_code: '38440',
        city: 'Wolfsburg',
        country_code: 'DE',
        email: 'sales@oneeuro.net',
        phone: '+49 177 1815223',
        vat_id: 'DE123456789',
        message: null,
      },
    })
  })
}

test('offers show four-eyes policy, opt-in self approval and generate an invoice later', async ({
  page,
}) => {
  let selfApprovalAllowed = false
  const approved = offer({})
  const pending = offer({
    id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
    offer_number: 'AN-P3-PENDING',
    status: 'PENDING_APPROVAL',
    approved_by: null,
    approved_at: null,
    ed25519_approval_signature: null,
    approval_payload_hash: null,
  })
  const invoiceBodies: Json[] = []

  await page.route('**/api/v1/approvals/policy', async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        allow_self_approval: selfApprovalAllowed,
        approval_signature_required: true,
        signing_configured: true,
      },
    })
  })
  await page.route('**/api/v1/offers**', async (route) => {
    const request = route.request()
    if (request.method() === 'GET') {
      await route.fulfill({
        status: 200,
        json: { offers: [pending, approved], count: 2, limit: 25, offset: 0 },
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked offer request' } })
  })
  await page.route('**/api/v1/invoices', async (route) => {
    if (route.request().method() === 'POST') {
      invoiceBodies.push(route.request().postDataJSON() as Json)
      await route.fulfill({
        status: 201,
        json: {
          invoice: {
            id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
            offer_id: approved['id'],
            invoice_number: 'INV-2026-0007',
            status: 'ISSUED',
            total_gross: '136.85',
          },
          artifacts: {},
          events: [],
        },
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked invoice request' } })
  })
  await mockInvoiceSupport(page)

  await login(page, fixtures.admin)
  await page.goto('/offers')

  const pendingRow = page.getByRole('row', { name: /AN-P3-PENDING/ })
  await pendingRow.getByRole('button', { name: 'Approve offer AN-P3-PENDING' }).click()
  const approvalDialog = page.getByRole('dialog', { name: 'Approve offer AN-P3-PENDING?' })
  await expect(approvalDialog.getByText(/four-eyes policy will reject/)).toBeVisible()
  await approvalDialog.getByRole('button', { name: 'Cancel' }).click()

  selfApprovalAllowed = true
  await page.reload()
  const reloadedPendingRow = page.getByRole('row', { name: /AN-P3-PENDING/ })
  await reloadedPendingRow
    .getByRole('button', { name: 'Approve offer AN-P3-PENDING' })
    .click()
  await expect(approvalDialog.getByText(/Solo-operator mode is enabled/)).toBeVisible()
  await approvalDialog.getByRole('button', { name: 'Cancel' }).click()

  const approvedRow = page.getByRole('row', { name: /AN-P3-APPROVED/ })
  await approvedRow.getByRole('button', { name: 'Generate e-invoice for AN-P3-APPROVED' }).click()
  const invoiceDialog = page.getByRole('dialog', { name: 'Generate e-invoice' })
  await expect(invoiceDialog).toBeVisible()
  await invoiceDialog.getByLabel('Street and house number').fill('Rathausstr. 2')
  await invoiceDialog.getByLabel('Postal code').fill('12345')
  await invoiceDialog.getByLabel('City').fill('Musterstadt')
  await invoiceDialog.getByLabel('Buyer reference (Leitweg-ID)').fill('991-03730-19')
  await invoiceDialog.getByRole('button', { name: 'Issue invoice' }).click()

  await expect.poll(() => invoiceBodies.length).toBe(1)
  expect(invoiceBodies[0]).toMatchObject({
    offer_id: approved['id'],
    buyer_reference: '991-03730-19',
    buyer: { street: 'Rathausstr. 2', postal_code: '12345', city: 'Musterstadt' },
  })
  await expect(page.getByText('Invoice INV-2026-0007 issued')).toBeVisible()
  await expect(invoiceDialog).toBeHidden()
})

test('invoices page creates from an offer and runs a dunning check', async ({ page }) => {
  const candidate = offer({
    id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
    offer_number: 'AN-P3-CANDIDATE',
    customer_name: 'Klinik Beispiel',
    customer_contact_email: 'einkauf@klinik.example',
  })
  const invoiceBodies: Json[] = []
  let dunningBody: Json | null = null

  await page.route('**/api/v1/invoices/eligible-offers', async (route) => {
    await route.fulfill({ status: 200, json: { offers: [candidate], count: 1 } })
  })
  await page.route('**/api/v1/invoices/dunning/run', async (route) => {
    dunningBody = route.request().postDataJSON() as Json
    await route.fulfill({
      status: 200,
      json: {
        sent: [],
        sent_count: 0,
        candidates: 2,
        skipped: 0,
        dry_run: true,
      },
    })
  })
  await page.route('**/api/v1/invoices', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/invoices' && request.method() === 'POST') {
      invoiceBodies.push(request.postDataJSON() as Json)
      await route.fulfill({
        status: 201,
        json: {
          invoice: {
            id: 'ffffffff-ffff-4fff-8fff-ffffffffffff',
            offer_id: candidate['id'],
            invoice_number: 'INV-2026-0008',
            status: 'ISSUED',
            total_gross: '136.85',
          },
          artifacts: {},
          events: [],
        },
      })
      return
    }
    if (path === '/api/v1/invoices' && request.method() === 'GET') {
      await route.fulfill({
        status: 200,
        json: { invoices: [], count: 0, limit: 10, offset: 0 },
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked invoice request' } })
  })
  await mockInvoiceSupport(page)

  await login(page, fixtures.admin)
  await page.goto('/invoices')

  await page.getByRole('button', { name: 'Create Invoice from Offer' }).click()
  const dialog = page.getByRole('dialog', { name: 'Generate e-invoice' })
  await expect(dialog).toBeVisible()
  await dialog.getByRole('combobox', { name: 'Approved offer' }).click()
  await page.getByRole('option', { name: /AN-P3-CANDIDATE/ }).click()
  await dialog.getByLabel('Street and house number').fill('Klinikweg 1')
  await dialog.getByLabel('Postal code').fill('93047')
  await dialog.getByLabel('City').fill('Regensburg')
  await dialog.getByLabel('Buyer reference (Leitweg-ID)').fill('991-03730-19')
  await dialog.getByRole('button', { name: 'Issue invoice' }).click()

  await expect.poll(() => invoiceBodies.length).toBe(1)
  expect(invoiceBodies[0]).toMatchObject({
    offer_id: candidate['id'],
    buyer: { street: 'Klinikweg 1', postal_code: '93047', city: 'Regensburg' },
  })
  await expect(page.getByText('Invoice INV-2026-0008 issued')).toBeVisible()

  await page.getByRole('button', { name: 'Run Dunning Check' }).click()
  const dunningDialog = page.getByRole('dialog', { name: 'Run dunning check' })
  await expect(dunningDialog).toBeVisible()
  await expect(dunningDialog.getByLabel('Dry run (preview only)')).toBeChecked()
  await dunningDialog.getByRole('button', { name: 'Run check' }).click()
  await expect.poll(() => dunningBody).not.toBeNull()
  expect(dunningBody).toEqual({ dry_run: true })
  await expect(page.getByText('Dunning check complete (dry run)')).toBeVisible()
})

test('procurement downloads and sends a PO PDF and resolves an invoice variance', async ({
  page,
}) => {
  let poStatus = 'DRAFT'
  let exceptions = [
    {
      id: '11111111-1111-4111-8111-111111111111',
      purchase_order_id: '22222222-2222-4222-8222-222222222222',
      po_number: `PO-P3-${fixtures.admin.username}`,
      supplier_id: '33333333-3333-4333-8333-333333333333',
      supplier_name: 'Hygiene Gross GmbH',
      invoice_number: 'SUP-INV-77',
      invoice_date: '2026-03-02',
      delivery_date: '2026-03-04',
      due_date: '2026-03-20',
      currency: 'EUR',
      total_net: '210.00',
      total_vat: '39.90',
      total_gross: '249.90',
      status: 'EXCEPTION',
      exception_codes: ['PRICE_MISMATCH', 'TOTAL_MISMATCH'],
      variance_net: '10.00',
      match_details: {},
      matched_at: '2026-03-04T10:00:00Z',
      notes: null,
      received_by: 'admin',
      lines: [],
      created_at: '2026-03-04T10:00:00Z',
      updated_at: '2026-03-04T10:00:00Z',
    },
  ]
  const invoiceBodies: Json[] = []
  let sentBody: Json | null = null
  let resolutionBody: Json | null = null

  const po = () => ({
    id: '22222222-2222-4222-8222-222222222222',
    po_number: `PO-P3-${fixtures.admin.username}`,
    supplier_id: '33333333-3333-4333-8333-333333333333',
    supplier_name: 'Hygiene Gross GmbH',
    supplier_contact_email: 'rfq@hygiene-gross.de',
    tender_id: null,
    supplier_quote_id: null,
    customer_offer_id: null,
    status: poStatus,
    currency: 'EUR',
    order_date: '2026-03-01',
    expected_delivery_date: '2026-03-10',
    sent_at: poStatus === 'SENT' ? '2026-03-02T09:00:00Z' : null,
    confirmed_at: null,
    delivered_at: null,
    cancelled_at: null,
    total_net: '200.00',
    notes: 'Call before delivery',
    requested_by: 'admin',
    lines: [
      {
        id: '44444444-4444-4444-8444-444444444444',
        purchase_order_id: '22222222-2222-4222-8222-222222222222',
        supplier_quote_line_id: '55555555-5555-4555-8555-555555555555',
        line_number: 1,
        description: 'Nitrilhandschuhe blau Gr. M',
        tender_item_id: null,
        quantity: '10.0000',
        unit: 'KARTON',
        unit_price_net: '20.0000',
        total_net: '200.00',
        received_quantity: '0.0000',
      },
    ],
    created_at: '2026-03-01T09:00:00Z',
    updated_at: '2026-03-01T09:00:00Z',
  })

  await page.route('**/api/v1/procurement/**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path.endsWith('/health')) {
      await route.fulfill({
        status: 200,
        json: {
          purchase_orders: 1,
          exceptions: exceptions.length,
          today: '2026-03-05',
        },
      })
      return
    }
    if (path.endsWith('/purchase-orders') && request.method() === 'GET') {
      await route.fulfill({
        status: 200,
        json: { purchase_orders: [po()], count: 1, limit: 20, offset: 0 },
      })
      return
    }
    if (path.endsWith('/pdf')) {
      await route.fulfill({
        status: 200,
        headers: {
          'Content-Type': 'application/pdf',
          'Content-Disposition': `attachment; filename="Bestellung-${po().po_number}.pdf"`,
        },
        body: Buffer.from('%PDF-1.4\n% Bestellung E2E\n%%EOF\n'),
      })
      return
    }
    if (path.endsWith('/send') && request.method() === 'POST') {
      sentBody = request.postDataJSON() as Json
      poStatus = 'SENT'
      await route.fulfill({
        status: 200,
        json: {
          purchase_order: po(),
          transport: 'external',
          channel: 'external',
          recipient: null,
        },
      })
      return
    }
    if (path.endsWith('/supplier-invoices') && request.method() === 'GET') {
      await route.fulfill({
        status: 200,
        json: {
          supplier_invoices: exceptions,
          count: exceptions.length,
          limit: 20,
          offset: 0,
        },
      })
      return
    }
    if (/\/supplier-invoices\/[^/]+\/approve$/.test(path) && request.method() === 'POST') {
      resolutionBody = request.postDataJSON() as Json
      const approved = {
        ...exceptions[0],
        status: 'APPROVED',
        exception_codes: [],
        variance_net: '0.00',
      }
      exceptions = []
      await route.fulfill({ status: 200, json: { supplier_invoice: approved } })
      return
    }
    if (path.endsWith('/margins')) {
      await route.fulfill({ status: 200, json: { margins: [], count: 0, limit: 50, offset: 0 } })
      return
    }
    if (path.endsWith('/accepted-quotes')) {
      await route.fulfill({ status: 200, json: { quotes: [], count: 0 } })
      return
    }
    await route.fulfill({ status: 404, json: { detail: `unmocked ${path}` } })
  })

  await login(page, fixtures.admin)
  await page.goto('/procurement')

  const pdfDownload = page.waitForEvent('download')
  await page.getByRole('button', { name: `Download PO PDF for ${po().po_number}` }).click()
  const download = await pdfDownload
  expect(download.suggestedFilename()).toBe(`Bestellung-${po().po_number}.pdf`)

  await page.getByRole('button', { name: `Send purchase order ${po().po_number}` }).click()
  const sendDialog = page.getByRole('dialog', { name: `Send Bestellung ${po().po_number}` })
  await expect(sendDialog).toBeVisible()
  await sendDialog.getByRole('combobox', { name: 'Transport' }).click()
  await page.getByRole('option', { name: 'External supplier portal' }).click()
  await sendDialog.getByRole('button', { name: 'Mark as sent' }).click()
  await expect.poll(() => sentBody).not.toBeNull()
  expect(sentBody).toMatchObject({ transport: 'external' })
  await expect(page.getByText('Purchase order marked as sent')).toBeVisible()
  await expect(
    page.getByRole('row', { name: new RegExp(po().po_number) }).getByText('Sent', { exact: true }),
  ).toBeVisible()

  await page
    .getByRole('button', { name: 'Approve variance for SUP-INV-77' })
    .first()
    .click()
  const resolutionDialog = page.getByRole('dialog', {
    name: 'Approve supplier invoice SUP-INV-77?',
  })
  await expect(resolutionDialog).toBeVisible()
  await resolutionDialog.getByLabel('Resolution note').fill('Supplier confirmed the new price.')
  await resolutionDialog.getByRole('button', { name: 'Approve variance' }).click()
  await expect.poll(() => resolutionBody).not.toBeNull()
  expect(resolutionBody).toEqual({ note: 'Supplier confirmed the new price.' })
  await expect(page.getByText('Supplier invoice SUP-INV-77 approved')).toBeVisible()
  await expect(page.getByText('No supplier-invoice exceptions are waiting for review.')).toBeVisible()
  expect(invoiceBodies).toEqual([])
})
