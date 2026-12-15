import { expect, test, type Route } from '@playwright/test'

import { fixtures, login } from './fixtures'

function makeInvoice(overrides: Record<string, unknown> = {}) {
  return {
    id: '88888888-8888-4888-8888-888888888888',
    offer_id: null,
    owner: fixtures.admin.username,
    invoice_number: 'INV-2026-0701',
    issue_date: '2026-03-15',
    due_date: '2026-03-29',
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
    ...overrides,
  }
}

function makeOffer(overrides: Record<string, unknown> = {}) {
  return {
    id: '99999999-9999-4999-8999-999999999999',
    offer_number: 'AN-P7A-APPROVED',
    version: 1,
    parent_offer_id: null,
    customer_name: 'Stadt Muster',
    customer_contact_email: 'einkauf@kunde.de',
    customer_reference: 'P7A-REF',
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
        id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
        offer_id: '99999999-9999-4999-8999-999999999999',
        position_number: '1',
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
    payment_terms: null,
    delivery_terms: null,
    ed25519_approval_signature: 'c2lnbmF0dXJl',
    approval_payload_hash: 'a'.repeat(64),
    approved_by: 'e2e-approver',
    approved_at: '2026-03-01T09:00:00Z',
    self_approved: false,
    owner: fixtures.admin.username,
    erpnext_quotation_name: null,
    invoice_artifacts: {},
    active_invoice_id: null,
    active_invoice_number: null,
    active_invoice_status: null,
    gaeb_export_path: null,
    notes: null,
    created_at: '2026-03-01T09:00:00Z',
    updated_at: '2026-03-01T09:00:00Z',
    ...overrides,
  }
}

function sellerProfile() {
  return {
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
  }
}

test('reporting aging includes standalone invoice totals', async ({ page }) => {
  await page.route('**/api/v1/reporting/**', async (route: Route) => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/summary')) {
      await route.fulfill({
        status: 200,
        json: {
          kpis: {
            tenders: 2,
            offers: 3,
            pipeline_value: '100.00',
            won_offers: 1,
            win_rate: '0.5000',
            gross_invoiced: '238.00',
            outstanding: '238.00',
            overdue_amount: '238.00',
            currency: 'EUR',
          },
          pipeline: [],
          win_loss: {
            won_count: 1,
            lost_count: 1,
            won_value: '100.00',
            lost_value: '50.00',
            win_rate: '0.5000',
          },
          conversion: {
            total_tenders: 2,
            tenders_with_offers: 1,
            tenders_with_accepted_offers: 1,
            offer_conversion_rate: '0.5000',
            tender_coverage_rate: '0.5000',
            tender_win_rate: '1.0000',
          },
        },
      })
      return
    }
    if (path.endsWith('/margins')) {
      await route.fulfill({ status: 200, json: { customers: [], suppliers: [], tenders: [] } })
      return
    }
    if (path.endsWith('/aging')) {
      await route.fulfill({
        status: 200,
        json: {
          buckets: [
            {
              label: '1–30 days',
              invoice_count: 1,
              total_gross: '238.00',
              paid_amount: '0.00',
              outstanding: '238.00',
            },
          ],
          invoice_count: 1,
          paid_total: '0.00',
          overdue_total: '238.00',
          outstanding_total: '238.00',
          currency: 'EUR',
        },
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked reporting request' } })
  })

  await login(page, fixtures.admin)
  await page.goto('/reporting')
  await expect(page.getByRole('heading', { name: 'Reporting', level: 1 })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Invoice aging', level: 2 })).toBeVisible()
  await expect(page.getByText(/238,00/).first()).toBeVisible()
  await expect(page.getByText('1 invoice(s) ·')).toBeVisible()
})

test('invoice email dialog sends channel, CC, subject and custom body', async ({ page }) => {
  const invoice = makeInvoice()
  const emailBodies: Record<string, unknown>[] = []

  await page.route('**/api/v1/invoices**', async (route: Route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path.endsWith('/seller-profile')) {
      await route.fulfill({ status: 200, json: sellerProfile() })
      return
    }
    if (path.endsWith(`/${invoice.id}/email`) && request.method() === 'POST') {
      const body = request.postDataJSON() as Record<string, unknown>
      emailBodies.push(body)
      await route.fulfill({
        status: 200,
        json: {
          invoice,
          events: [],
          delivery: {
            recipient: invoice.buyer_email,
            channel: 'smtp',
            cc_emails: body['cc_emails'],
            subject: body['subject'],
            artifacts: [],
          },
        },
      })
      return
    }
    if (path.endsWith(`/${invoice.id}/credit-notes`)) {
      await route.fulfill({ status: 200, json: { invoice_id: invoice.id, credit_notes: [] } })
      return
    }
    if (path.endsWith(`/${invoice.id}`) && request.method() === 'GET') {
      await route.fulfill({
        status: 200,
        json: { invoice, events: [], event_chain_valid: true },
      })
      return
    }
    if (path === '/api/v1/invoices' && request.method() === 'GET') {
      await route.fulfill({
        status: 200,
        json: { invoices: [invoice], count: 1, limit: 10, offset: 0 },
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked invoice request' } })
  })

  await login(page, fixtures.admin)
  await page.goto('/invoices')
  const row = page.getByRole('row', { name: /INV-2026-0701/ })
  await expect(row).toBeVisible()
  await row.getByRole('button', { name: 'View invoice INV-2026-0701' }).click()

  const sheet = page.getByRole('dialog', { name: 'Invoice INV-2026-0701' })
  await expect(sheet).toBeVisible()
  await sheet.getByRole('button', { name: 'Send by e-mail' }).click()

  const dialog = page.getByRole('dialog', { name: 'Send INV-2026-0701 by e-mail' })
  await expect(dialog).toBeVisible()
  await dialog.getByLabel('Channel').click()
  await page.getByRole('option', { name: 'SMTP e-mail' }).click()
  await dialog.getByLabel('CC e-mails (optional)').fill('cc1@example.com, cc2@example.com')
  await dialog.getByLabel('Subject').fill('Rechnung März 2026')
  await dialog.getByLabel('Message (optional)').fill('Bitte prüfen Sie die Rechnung.')
  await dialog.getByRole('button', { name: 'Send invoice' }).click()

  await expect.poll(() => emailBodies.length).toBe(1)
  expect(emailBodies[0]).toMatchObject({
    recipient: 'einkauf@kunde.de',
    channel: 'smtp',
    cc_emails: ['cc1@example.com', 'cc2@example.com'],
    subject: 'Rechnung März 2026',
    message: 'Bitte prüfen Sie die Rechnung.',
  })
  await expect(page.getByText('Invoice sent')).toBeVisible()
  await expect(dialog).toBeHidden()
})

test('offers hide Generate E-Invoice when an active invoice exists and open it', async ({ page }) => {
  const invoice = makeInvoice({
    id: '77777777-7777-4777-8777-777777777777',
    offer_id: '99999999-9999-4999-8999-999999999999',
    invoice_number: 'INV-2026-0702',
  })
  let invoiced = false
  const invoiceBodies: Record<string, unknown>[] = []

  await page.route('**/api/v1/offers**', async (route: Route) => {
    const request = route.request()
    if (request.method() === 'GET') {
      const offer = makeOffer(
        invoiced
          ? {
              active_invoice_id: invoice.id,
              active_invoice_number: invoice.invoice_number,
              active_invoice_status: 'ISSUED',
            }
          : {},
      )
      await route.fulfill({
        status: 200,
        json: { offers: [offer], count: 1, limit: 25, offset: 0 },
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked offer request' } })
  })
  await page.route('**/api/v1/approvals/policy', async (route: Route) => {
    await route.fulfill({
      status: 200,
      json: {
        allow_self_approval: false,
        approval_signature_required: true,
        signing_configured: true,
      },
    })
  })
  await page.route('**/api/v1/invoices**', async (route: Route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path.endsWith('/seller-profile')) {
      await route.fulfill({ status: 200, json: sellerProfile() })
      return
    }
    if (path === '/api/v1/invoices' && request.method() === 'POST') {
      const body = request.postDataJSON() as Record<string, unknown>
      invoiceBodies.push(body)
      invoiced = true
      await route.fulfill({
        status: 201,
        json: { invoice, artifacts: {}, events: [] },
      })
      return
    }
    if (path.endsWith(`/${invoice.id}/credit-notes`)) {
      await route.fulfill({ status: 200, json: { invoice_id: invoice.id, credit_notes: [] } })
      return
    }
    if (path.endsWith(`/${invoice.id}`) && request.method() === 'GET') {
      await route.fulfill({
        status: 200,
        json: { invoice, events: [], event_chain_valid: true },
      })
      return
    }
    if (path === '/api/v1/invoices' && request.method() === 'GET') {
      await route.fulfill({
        status: 200,
        json: { invoices: [invoice], count: 1, limit: 10, offset: 0 },
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked invoice request' } })
  })
  await page.route('**/api/v1/customers**', async (route: Route) => {
    await route.fulfill({ status: 200, json: { customers: [], count: 0, limit: 200, offset: 0 } })
  })

  await login(page, fixtures.admin)
  await page.goto('/offers')
  const row = page.getByRole('row', { name: /AN-P7A-APPROVED/ })
  await expect(row).toBeVisible()
  await expect(row.getByRole('button', { name: 'Generate e-invoice for AN-P7A-APPROVED' })).toBeVisible()
  await expect(row.getByRole('link', { name: /Open invoice/ })).toHaveCount(0)

  await row.getByRole('button', { name: 'Generate e-invoice for AN-P7A-APPROVED' }).click()
  const dialog = page.getByRole('dialog', { name: 'Generate e-invoice' })
  await expect(dialog).toBeVisible()
  await dialog.getByLabel('Street and house number').fill('Rathausstr. 2')
  await dialog.getByLabel('Postal code').fill('12345')
  await dialog.getByLabel('City').fill('Musterstadt')
  await dialog.getByLabel('Buyer reference (Leitweg-ID)').fill('991-03730-19')
  await dialog.getByLabel('Issue date (optional)').fill('2026-03-15')
  await dialog.getByRole('button', { name: 'Issue invoice' }).click()

  await expect.poll(() => invoiceBodies.length).toBe(1)
  expect(invoiceBodies[0]).toMatchObject({
    offer_id: '99999999-9999-4999-8999-999999999999',
    issue_date: '2026-03-15',
  })
  await expect(dialog).toBeHidden()

  await expect(
    row.getByRole('button', { name: 'Generate e-invoice for AN-P7A-APPROVED' }),
  ).toHaveCount(0)
  await expect(row.getByText('INV-2026-0702')).toBeVisible()
  await expect(row.getByText('Issued')).toBeVisible()
  const openInvoice = row.getByRole('link', { name: 'Open invoice INV-2026-0702' })
  await expect(openInvoice).toBeVisible()
  await openInvoice.click()

  await expect(page).toHaveURL(/\/invoices\?invoice=77777777-7777-4777-8777-777777777777/)
  await expect(page.getByRole('dialog', { name: 'Invoice INV-2026-0702' })).toBeVisible()
})
