import { expect, test, type Route } from '@playwright/test'

import { fixtures, login } from './fixtures'

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

const PO_ID = '22222222-2222-4222-8222-222222222222'
const PO_LINE_ID = '33333333-3333-4333-8333-333333333333'

function makePurchaseOrder(status = 'SENT', received = '0.0000') {
  return {
    id: PO_ID,
    po_number: 'PO-P6-0001',
    supplier_id: '44444444-4444-4444-8444-444444444444',
    supplier_name: 'Hygiene Gross GmbH',
    supplier_contact_email: 'sales@hygiene.example',
    tender_id: null,
    supplier_quote_id: null,
    customer_offer_id: null,
    status,
    currency: 'EUR',
    order_date: '2026-03-01',
    expected_delivery_date: '2026-03-10',
    sent_at: '2026-03-01T10:00:00Z',
    confirmed_at: null,
    delivered_at: null,
    cancelled_at: null,
    total_net: '200.00',
    notes: null,
    requested_by: fixtures.admin.username,
    lines: [
      {
        id: PO_LINE_ID,
        purchase_order_id: PO_ID,
        supplier_quote_line_id: '55555555-5555-4555-8555-555555555555',
        line_number: 1,
        description: 'Nitrilhandschuhe blau Gr. M',
        tender_item_id: null,
        quantity: '10.0000',
        unit: 'KARTON',
        unit_price_net: '20.0000',
        total_net: '200.00',
        received_quantity: received,
      },
    ],
    created_at: '2026-03-01T09:00:00Z',
    updated_at: '2026-03-01T09:00:00Z',
  }
}

function makeInvoice() {
  return {
    id: '66666666-6666-4666-8666-666666666666',
    offer_id: null,
    owner: fixtures.admin.username,
    invoice_number: 'INV-2026-0901',
    issue_date: '2026-03-01',
    due_date: '2026-03-15',
    status: 'ISSUED',
    currency: 'EUR',
    total_net: '100.00',
    total_vat: '19.00',
    total_gross: '119.00',
    paid_amount: '0.00',
    credited_amount: '0.00',
    paid_at: null,
    credit_note_number: null,
    dunning_level: 0,
    dunning_last_sent_at: null,
    buyer_email: 'einkauf@kunde.de',
    vat_breakdown: [{ rate: '0.1900', taxable_amount: '100.00', tax_amount: '19.00' }],
    lines: [
      {
        line_id: 1,
        name: 'Standalone Reinigungsservice',
        quantity: '1.0000',
        unit: 'STUECK',
        unit_price: '100.0000',
        line_total: '100.00',
        vat_rate: '0.1900',
      },
    ],
    artifacts: {},
  }
}

test('creates a standalone offer, downloads LV/PDF and revises into v2', async ({ page }) => {
  const customerName = `E2E Phase6 Kunde ${Date.now()}`
  await login(page, fixtures.admin)
  await page.goto('/offers')
  await expect(page.getByRole('heading', { name: 'Offers', level: 1 })).toBeVisible()

  await page.getByRole('button', { name: 'New Offer' }).click()
  const dialog = page.getByRole('dialog', { name: 'Create standalone offer' })
  await expect(dialog).toBeVisible()
  await dialog.getByLabel('Customer name').fill(customerName)
  await dialog.getByLabel('Description 1').fill('Phase 6 Nitrilhandschuhe')
  await dialog.getByLabel('Quantity 1').fill('12')
  await dialog.getByLabel('Cost 1').fill('10.00')
  await dialog.getByRole('button', { name: 'Create draft offer' }).click()

  await expect(page.getByText(new RegExp(`Offer .* created`)).first()).toBeVisible()
  const detailSheet = page.getByRole('dialog', { name: /Offer / })
  await expect(detailSheet).toBeVisible()

  const pdfDownload = page.waitForEvent('download')
  await detailSheet.getByRole('button', { name: /Preview Angebot PDF|Download Angebot PDF/ }).click()
  const pdf = await pdfDownload
  expect(pdf.suggestedFilename()).toMatch(/^Angebot-.*\.pdf$/)

  await page.keyboard.press('Escape')
  await expect(detailSheet).toBeHidden()

  const row = page.getByRole('row', { name: new RegExp(escapeRegExp(customerName)) })
  await expect(row).toBeVisible()
  const rowText = await row.locator('th').first().innerText()
  const offerNumber = rowText.split('\n')[0]?.trim() ?? ''
  expect(offerNumber.length).toBeGreaterThan(0)

  const xlsxDownload = page.waitForEvent('download')
  await row.getByRole('button', { name: `Download LV XLSX for ${offerNumber}` }).click()
  const xlsx = await xlsxDownload
  expect(xlsx.suggestedFilename()).toMatch(/^Leistungsverzeichnis-.*\.xlsx$/)

  await row.getByRole('button', { name: `Revise offer ${offerNumber}` }).click()
  await expect(
    page.getByRole('dialog', { name: new RegExp(`${escapeRegExp(offerNumber)}-V2`) }),
  ).toBeVisible()
})

test('records a partial goods receipt and downloads the delivery note PDF', async ({ page }) => {
  let status = 'SENT'
  let received = '0.0000'
  let receiptBody: Record<string, unknown> | null = null
  const po = makePurchaseOrder()

  await page.route('**/api/v1/procurement/**', async (route: Route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path.endsWith('/purchase-orders/goods-receipts')) {
      // fallthrough guard (unused path)
    }
    if (path.endsWith('/goods-receipts') && request.method() === 'POST') {
      receiptBody = request.postDataJSON() as Record<string, unknown>
      status = 'PARTIALLY_DELIVERED'
      received = '4.0000'
      await route.fulfill({
        status: 200,
        json: { purchase_order: { ...po, status, lines: [{ ...po.lines[0], received_quantity: received }] } },
      })
      return
    }
    if (path.endsWith('/delivery-note/pdf')) {
      await route.fulfill({
        status: 200,
        headers: {
          'Content-Type': 'application/pdf',
          'Content-Disposition': 'attachment; filename="Lieferschein-PO-P6-0001.pdf"',
        },
        body: Buffer.from('%PDF-1.4\n% Lieferschein E2E\n%%EOF\n'),
      })
      return
    }
    if (path.endsWith('/health')) {
      await route.fulfill({ status: 200, json: { purchase_orders: 1, exceptions: 0 } })
      return
    }
    if (path.endsWith('/purchase-orders') && request.method() === 'GET') {
      await route.fulfill({
        status: 200,
        json: {
          purchase_orders: [{ ...po, status, lines: [{ ...po.lines[0], received_quantity: received }] }],
          count: 1,
          limit: 20,
          offset: 0,
        },
      })
      return
    }
    if (path.endsWith('/supplier-invoices')) {
      await route.fulfill({
        status: 200,
        json: { supplier_invoices: [], count: 0, limit: 20, offset: 0 },
      })
      return
    }
    if (path.endsWith('/margins')) {
      await route.fulfill({ status: 200, json: { margins: [], count: 0, limit: 50, offset: 0 } })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked procurement request' } })
  })

  await login(page, fixtures.admin)
  await page.goto('/procurement')
  const row = page.getByRole('row', { name: /PO-P6-0001/ })
  await expect(row).toBeVisible()

  await row.getByRole('button', { name: 'Record goods receipt for PO-P6-0001' }).click()
  const dialog = page.getByRole('dialog', { name: /Record goods receipt/ })
  await expect(dialog).toBeVisible()
  await dialog.getByLabel('Received quantity for line 1').fill('4')
  await dialog.getByRole('button', { name: 'Record receipt' }).click()
  await expect.poll(() => receiptBody).not.toBeNull()
  expect(receiptBody).toMatchObject({
    lines: [{ purchase_order_line_id: PO_LINE_ID, received_quantity: '4' }],
  })
  await expect(page.getByText('Goods receipt recorded for PO-P6-0001')).toBeVisible()
  await expect(row.getByText('Partially Delivered', { exact: true })).toBeVisible()

  const deliveryDownload = page.waitForEvent('download')
  await row.getByRole('button', { name: 'Download delivery note PDF for PO-P6-0001' }).click()
  const download = await deliveryDownload
  expect(download.suggestedFilename()).toBe('Lieferschein-PO-P6-0001.pdf')
})

test('issues a standalone invoice and renders the per-invoice dunning preview list', async ({
  page,
}) => {
  const invoiceBodies: Record<string, unknown>[] = []
  const dunningBodies: Record<string, unknown>[] = []

  await page.route('**/api/v1/invoices**', async (route: Route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/invoices/seller-profile') {
      await route.fulfill({
        status: 200,
        json: {
          complete: true,
          missing_fields: [],
          required_fields: ['COMPANY_NAME', 'COMPANY_STREET', 'COMPANY_POSTAL_CODE', 'COMPANY_CITY'],
          company_name: 'Yasmina GmbH',
          street: 'Hauptstr. 1',
          postal_code: '10115',
          city: 'Berlin',
          country_code: 'DE',
          email: 'sales@example.com',
          phone: '+49 30 123456',
          vat_id: 'DE123456789',
          message: null,
        },
      })
      return
    }
    if (path === '/api/v1/invoices/dunning/run') {
      dunningBodies.push(request.postDataJSON() as Record<string, unknown>)
      await route.fulfill({
        status: 200,
        json: {
          sent: [
            {
              invoice_id: '66666666-6666-4666-8666-666666666666',
              invoice_number: 'INV-2026-0901',
              level: 1,
              recipient: 'einkauf@kunde.de',
              amount_due: '119.00',
              days_overdue: 12,
            },
          ],
          sent_count: 1,
          candidates: 1,
          skipped: 0,
          dry_run: true,
        },
      })
      return
    }
    if (path === '/api/v1/invoices' && request.method() === 'POST') {
      invoiceBodies.push(request.postDataJSON() as Record<string, unknown>)
      await route.fulfill({
        status: 201,
        json: { invoice: makeInvoice(), artifacts: {}, events: [] },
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

  await login(page, fixtures.admin)
  await page.goto('/invoices')
  await page.getByRole('button', { name: 'New Standalone Invoice' }).click()
  const dialog = page.getByRole('dialog', { name: 'Create standalone invoice' })
  await expect(dialog).toBeVisible()
  await dialog.getByLabel('Buyer name').fill('Klinik Solo GmbH')
  await dialog.getByLabel('Street').fill('Klinikweg 1')
  await dialog.getByLabel('City').fill('Regensburg')
  await dialog.getByLabel('Postal code').fill('93047')
  await dialog.getByLabel(/Buyer reference \/ Leitweg-ID/).fill('991-03730-19')
  await dialog.getByLabel('Description 1').fill('Standalone Reinigungsservice')
  await dialog.getByLabel('Quantity 1').fill('1')
  await dialog.getByLabel('Unit price net 1').fill('100.00')
  await dialog.getByRole('button', { name: 'Issue standalone invoice' }).click()

  await expect.poll(() => invoiceBodies.length).toBe(1)
  expect(invoiceBodies[0]).toMatchObject({
    buyer_name: 'Klinik Solo GmbH',
    buyer: { street: 'Klinikweg 1', postal_code: '93047', city: 'Regensburg' },
    buyer_reference: '991-03730-19',
    currency: 'EUR',
    lines: [
      {
        description: 'Standalone Reinigungsservice',
        quantity: '1',
        unit_price_net: '100.0000',
      },
    ],
  })
  expect(invoiceBodies[0]).not.toHaveProperty('offer_id')
  await expect(page.getByText('Invoice INV-2026-0901 issued')).toBeVisible()

  await page.getByRole('button', { name: 'Run Dunning Check' }).click()
  const dunningDialog = page.getByRole('dialog', { name: 'Run dunning check' })
  await dunningDialog.getByRole('button', { name: 'Run check' }).click()
  await expect.poll(() => dunningBodies.length).toBe(1)
  expect(dunningBodies[0]).toEqual({ dry_run: true })
  const preview = dunningDialog.getByRole('list', { name: 'Dunning preview list' })
  await expect(preview).toContainText('INV-2026-0901')
  await expect(preview).toContainText('Level 1')
  await expect(preview).toContainText('einkauf@kunde.de')
  await expect(preview).toContainText('119.00')
  await expect(preview).toContainText('12 day(s) overdue')
  await dunningDialog.getByRole('button', { name: 'Close' }).first().click()
  await expect(dunningDialog).toBeHidden()
})

test('audit page filters by entityId and verifies the hash chain', async ({ page }) => {
  await login(page, fixtures.admin)
  await page.goto('/audit')
  await expect(page.getByRole('heading', { name: 'Audit Logs', level: 1 })).toBeVisible()
  await page.getByLabel('Entity ID').fill('phase6-no-match')
  await expect(page.getByText('No audit events match')).toBeVisible()
  await page.getByRole('button', { name: 'Verify audit hash chain' }).click()
  await expect(
    page.getByRole('status').filter({ hasText: 'Hash chain valid' }),
  ).toBeVisible()
})

test('private-sector lead dispatches a supplier RFQ without converting to a tender', async ({
  page,
}) => {
  const opportunityId = '77777777-7777-4777-8777-777777777777'
  const dispatchBodies: Record<string, unknown>[] = []
  const opportunity = {
    id: opportunityId,
    record_type: 'private_rfp',
    source_domain: 'klinik-p6.de',
    source_url: 'https://klinik-p6.de/rfq',
    source_label: 'klinik-p6.de',
    company_name: 'Klinik Phase6 GmbH',
    company_type: 'hospitality_healthcare',
    title: 'Hygiene RFQ Phase 6',
    description: 'Direct private-sector RFQ test',
    street: 'Musterstr. 1',
    postal_code: '80331',
    city: 'München',
    bundesland: 'Bayern',
    country: 'DE',
    contact_email: 'einkauf@klinik-p6.de',
    contact_phone: null,
    website: null,
    portal_registration_url: null,
    cpv_categories: ['hygiene_paper'],
    cpv_codes: ['39830000'],
    matched_keywords: ['hygiene'],
    deadline_date: null,
    estimated_volume_net: null,
    currency: 'EUR',
    status: 'new',
    qualification_score: null,
    fit_verdict: null,
    fit_reasons: [],
    risk_flags: [],
    qualification_summary: null,
    qualified_at: null,
    qualification_profile_version: null,
    linked_supplier_id: null,
    linked_customer_id: null,
    linked_tender_id: null,
    outreach_draft_json: null,
    raw_metadata: {},
    discovered_at: '2026-03-01T09:00:00Z',
    created_at: '2026-03-01T09:00:00Z',
    updated_at: '2026-03-01T09:00:00Z',
  }

  await page.route('**/api/v1/private-purchases**', async (route: Route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path.endsWith('/sources')) {
      await route.fulfill({ status: 200, json: { sources: [], count: 0, enabled: 0 } })
      return
    }
    if (path.endsWith('/private-purchases') && request.method() === 'GET') {
      await route.fulfill({
        status: 200,
        json: {
          opportunities: [opportunity],
          count: 1,
          limit: 100,
          offset: 0,
          stats: {
            total: 1,
            private_rfp: 1,
            corporate_buyer_portal: 0,
            private_supplier: 0,
            buyer_portals: 1,
            pursue: 0,
            review: 0,
            skip: 0,
            unqualified: 1,
            average_score: null,
            top_bundeslaender: [{ bundesland: 'Bayern', count: 1 }],
          },
          filters: {},
        },
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked private request' } })
  })
  await page.route('**/api/v1/integrations/rfq/dispatch', async (route: Route) => {
    dispatchBodies.push(route.request().postDataJSON() as Record<string, unknown>)
    await route.fulfill({
      status: 200,
      json: {
        status: 'sent',
        dispatch_status: 'SENT',
        transport: 'smtp',
        event_id: 'evt-p6-direct',
        idempotency_key: 'rfq-p6',
        recipient_count: 1,
        recipients: ['sales@supplier.example'],
        email_message_ids: [],
        replayed: false,
        audit_recorded: true,
      },
    })
  })

  await login(page, fixtures.admin)
  await page.goto('/private-sector')
  const row = page.getByRole('row', { name: /Klinik Phase6 GmbH/ })
  await expect(row).toBeVisible()
  await row.getByRole('button', { name: 'View details for Klinik Phase6 GmbH' }).click()
  const sheet = page.getByRole('dialog')
  await expect(sheet.getByText('Klinik Phase6 GmbH')).toBeVisible()
  await sheet.getByRole('button', { name: 'Dispatch RFQ for Klinik Phase6 GmbH' }).click()
  const rfqDialog = page.getByRole('dialog', { name: /Dispatch RFQ for Klinik Phase6 GmbH/ })
  await expect(rfqDialog).toBeVisible()
  await rfqDialog.getByLabel('Name *').fill('Lieferant P6 GmbH')
  await rfqDialog.getByLabel('E-mail *').fill('sales@supplier.example')
  await rfqDialog.getByRole('button', { name: 'Dispatch RFQ' }).click()
  await expect.poll(() => dispatchBodies.length).toBe(1)
  expect(dispatchBodies[0]).toMatchObject({
    private_purchase_id: opportunityId,
    suppliers: [{ name: 'Lieferant P6 GmbH', email: 'sales@supplier.example' }],
  })
  expect(dispatchBodies[0]).not.toHaveProperty('tender_id')
  await expect(rfqDialog.getByText('RFQ e-mails sent')).toBeVisible()
})
