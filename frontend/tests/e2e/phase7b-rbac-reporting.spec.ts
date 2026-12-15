import { expect, test, type Route } from '@playwright/test'

import { fixtures, login } from './fixtures'

const TENDER_ID = '11111111-1111-4111-8111-111111111111'
const PO_ID = '22222222-2222-4222-8222-222222222222'
const SUPPLIER_INVOICE_ID = '33333333-3333-4333-8333-333333333333'
const CUSTOMER_INVOICE_ID = '44444444-4444-4444-8444-444444444444'

function buildTender(overrides: Record<string, unknown> = {}) {
  return {
    id: TENDER_ID,
    tender_number: 'MAN-P7B-0001',
    title: 'P7B Manual Tender',
    description: 'Manual customer inquiry',
    client_name: 'Hotel Wolfsburg GmbH',
    client_contact_email: 'einkauf@hotel-wolfsburg.de',
    procedure: 'DIRECT_AWARD',
    source_format: 'MANUAL',
    source_reference: 'MANUAL',
    owner: fixtures.sales.username,
    cpv_codes: ['19640000-4'],
    publication_date: '2026-12-12',
    submission_deadline: '2026-12-26T23:59:00Z',
    currency: 'EUR',
    status: 'PUBLISHED',
    vat_rate: '0.1900',
    items: [
      {
        id: '11111111-1111-4111-8111-111111111112',
        tender_id: TENDER_ID,
        position_number: '1',
        lot: null,
        short_text: 'Müllsäcke 120L LDPE blau',
        long_text: null,
        quantity: '100.0000',
        unit: 'KARTON',
        glove_size: 'NOT_APPLICABLE',
        material: null,
        color: null,
        thickness_mm: null,
        dimensions: null,
        pack_size: null,
        packs_per_carton: null,
        packaging_description: null,
        delivery_location: null,
        requested_delivery_date: null,
        cpv_code: '19640000-4',
        is_alternative_allowed: false,
        notes: null,
        source_reference: null,
        attributes: {},
      },
    ],
    metadata: { source_portal: 'MANUAL' },
    created_at: '2026-12-12T10:00:00Z',
    updated_at: '2026-12-12T10:00:00Z',
    document_access_status: 'not_checked',
    document_access_reason: null,
    document_count: 0,
    documents: [],
    qualification: null,
    ...overrides,
  }
}

function makePurchaseOrder() {
  return {
    id: PO_ID,
    po_number: 'PO-P7B-0001',
    supplier_id: '55555555-5555-4555-8555-555555555555',
    supplier_name: 'Hygiene Gross GmbH',
    supplier_contact_email: 'sales@hygiene.example',
    tender_id: null,
    supplier_quote_id: null,
    customer_offer_id: null,
    status: 'SENT',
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
        id: '66666666-6666-4666-8666-666666666666',
        purchase_order_id: PO_ID,
        supplier_quote_line_id: '77777777-7777-4777-8777-777777777777',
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
  }
}

function makeSupplierInvoice() {
  const po = makePurchaseOrder()
  return {
    id: SUPPLIER_INVOICE_ID,
    purchase_order_id: PO_ID,
    po_number: po.po_number,
    supplier_id: po.supplier_id,
    supplier_name: po.supplier_name,
    invoice_number: 'SUP-INV-P7B-0001',
    invoice_date: '2026-03-02',
    delivery_date: '2026-03-09',
    due_date: '2026-03-16',
    currency: 'EUR',
    total_net: '200.00',
    total_vat: '38.00',
    total_gross: '238.00',
    status: 'EXCEPTION',
    exception_codes: ['PRICE_MISMATCH'],
    variance_net: '10.00',
    match_details: {},
    matched_at: '2026-03-02T10:00:00Z',
    notes: null,
    received_by: fixtures.admin.username,
    lines: [
      {
        id: '88888888-8888-4888-8888-888888888888',
        supplier_invoice_id: SUPPLIER_INVOICE_ID,
        purchase_order_line_id: po.lines[0].id,
        description: 'Nitrilhandschuhe blau Gr. M',
        quantity: '10.0000',
        unit: 'KARTON',
        unit_price_net: '21.0000',
        total_net: '210.00',
      },
    ],
    created_at: '2026-03-02T09:00:00Z',
    updated_at: '2026-03-02T09:00:00Z',
  }
}

function makeCustomerInvoice() {
  return {
    id: CUSTOMER_INVOICE_ID,
    offer_id: null,
    owner: fixtures.admin.username,
    invoice_number: 'INV-2026-0801',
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
        name: 'Standalone service',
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

test('bootstrap admin manual tender falls back to an active database owner', async ({
  page,
}) => {
  let createdPayload: Record<string, unknown> | null = null
  const tender = buildTender()

  await page.route('**/api/v1/auth/users', async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        users: [
          {
            id: 'u-sales',
            username: fixtures.sales.username,
            email: null,
            roles: ['sales'],
            is_active: true,
            mfa_enabled: false,
            failed_login_attempts: 0,
            locked_until: null,
            last_login_at: null,
          },
        ],
        count: 1,
      },
    })
  })
  await page.route('**/api/v1/tenders/cpv-categories', (route) =>
    route.fulfill({ status: 200, json: { categories: [], total_codes: 0, default_select_all: true } }),
  )
  await page.route('**/api/v1/tenders?*', (route) =>
    route.fulfill({ status: 200, json: { tenders: [], count: 0, limit: 10, offset: 0 } }),
  )
  await page.route('**/api/v1/tenders', async (route) => {
    if (route.request().method() === 'POST') {
      createdPayload = route.request().postDataJSON() as Record<string, unknown>
      await route.fulfill({ status: 201, json: { tender_id: TENDER_ID, tender } })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked tender request' } })
  })
  await page.route(`**/api/v1/tenders/${TENDER_ID}`, (route) =>
    route.fulfill({
      status: 200,
      json: { tender, document: { available: false, filename: null } },
    }),
  )
  await page.route('**/api/v1/supplier-quotes?*', (route) =>
    route.fulfill({ status: 200, json: { quotes: [], count: 0, limit: 50, offset: 0 } }),
  )
  await page.route('**/api/v1/offers?*', (route) =>
    route.fulfill({ status: 200, json: { offers: [], count: 0, limit: 200, offset: 0 } }),
  )
  await page.route('**/api/v1/email-accounts/messages?*', (route) =>
    route.fulfill({ status: 200, json: { messages: [], count: 0, limit: 100, offset: 0 } }),
  )

  await login(page, fixtures.admin)
  await page.goto('/tenders')
  await page.getByRole('button', { name: 'New Manual Tender / Inquiry' }).click()
  const dialog = page.getByRole('dialog', { name: 'New Manual Tender / Inquiry' })
  await expect(dialog.getByLabel('Owner')).toBeVisible()
  await dialog.getByLabel('Title *').fill('P7B Manual Tender')
  await dialog.getByLabel('Buyer / Customer *').fill('Hotel Wolfsburg GmbH')
  await dialog.getByLabel('Description *').fill('Müllsäcke 120L LDPE blau')
  await dialog.getByRole('button', { name: 'Create Tender' }).click()

  await expect.poll(() => createdPayload).not.toBeNull()
  expect(createdPayload?.['owner_id']).toBe(fixtures.sales.username)
  expect(createdPayload?.['owner_id']).not.toBe(fixtures.admin.username)
})

test('approver can read tender board and company profile', async ({ page }) => {
  await login(page, fixtures.approver)
  await page.goto('/tenders')
  await expect(page.getByRole('heading', { name: 'Tenders & pipeline', level: 1 })).toBeVisible()
  await expect(page.getByText('Could not load tenders')).toHaveCount(0)
  await expect(page.getByText(fixtures.tender_number).first()).toBeVisible()

  await page.goto('/company-profile')
  await expect(page.getByRole('heading', { name: 'Bid fit profile', level: 1 })).toBeVisible()
  await expect(page.getByText(/could not/i)).toHaveCount(0)
})

test('notification center hides admin and outbox alerts from non-admin roles', async ({ page }) => {
  await page.route('**/api/v1/ops/notifications', (route) =>
    route.fulfill({
      status: 200,
      json: {
        alerts: [
          {
            id: 'clamav-quarantine',
            severity: 'critical',
            title: 'ClamAV quarantines',
            message: '1 quarantined ingestion job(s) need review.',
            count: 1,
            href: '/ops/workers#ingestion-quarantine',
          },
          {
            id: 'outbox-failures',
            severity: 'warning',
            title: 'ERPNext outbox failures',
            message: '1 quotation sync job(s) failed.',
            count: 1,
            href: '/ops/outbox?status=failed',
          },
          {
            id: 'procurement-exceptions',
            severity: 'critical',
            title: 'Procurement exceptions',
            message: '1 supplier invoice(s) need review.',
            count: 1,
            href: '/procurement',
          },
          {
            id: 'supplier-replies',
            severity: 'warning',
            title: 'Supplier replies',
            message: '1 unread supplier reply/replies linked to tenders.',
            count: 1,
            href: '/email-accounts?filter=supplier',
          },
        ],
        count: 4,
        total_count: 4,
      },
    }),
  )

  await login(page, fixtures.approver)
  await page.getByRole('button', { name: 'Notifications (3)' }).click()
  await expect(page.getByRole('link', { name: /ERPNext outbox failures/ })).toBeVisible()
  await expect(page.getByRole('link', { name: /Procurement exceptions/ })).toBeVisible()
  await expect(page.getByText('ClamAV quarantines')).toHaveCount(0)
})

test('sales notification center hides outbox and admin-only alerts', async ({ page }) => {
  await page.route('**/api/v1/ops/notifications', (route) =>
    route.fulfill({
      status: 200,
      json: {
        alerts: [
          {
            id: 'outbox-failures',
            severity: 'warning',
            title: 'ERPNext outbox failures',
            message: '1 quotation sync job(s) failed.',
            count: 1,
            href: '/ops/outbox?status=failed',
          },
          {
            id: 'procurement-exceptions',
            severity: 'critical',
            title: 'Procurement exceptions',
            message: '1 supplier invoice(s) need review.',
            count: 1,
            href: '/procurement',
          },
        ],
        count: 2,
        total_count: 2,
      },
    }),
  )

  await login(page, fixtures.sales)
  await page.getByRole('button', { name: 'Notifications (1)' }).click()
  await expect(page.getByRole('link', { name: /Procurement exceptions/ })).toBeVisible()
  await expect(page.getByText('ERPNext outbox failures')).toHaveCount(0)
})

test('outbox deep-links highlight exact purchase order, supplier invoice and customer invoice', async ({
  page,
}) => {
  const po = makePurchaseOrder()
  const supplierInvoice = makeSupplierInvoice()
  const invoice = makeCustomerInvoice()
  const jobs = [
    {
      id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
      offer_id: null,
      offer_number: 'PO-P7B-0001',
      doctype: 'Purchase Order',
      reference_type: 'purchase_order',
      reference_id: PO_ID,
      document_name: 'PO-ERP-0001',
      status: 'succeeded',
      attempts: 1,
      max_attempts: 6,
      available_at: '2026-03-01T12:00:00+00:00',
      quotation_name: 'PO-ERP-0001',
      last_error: null,
      created_at: '2026-03-01T11:00:00+00:00',
      updated_at: '2026-03-01T12:00:00+00:00',
    },
    {
      id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
      offer_id: null,
      offer_number: 'SUP-INV-P7B-0001',
      doctype: 'Purchase Invoice',
      reference_type: 'supplier_invoice',
      reference_id: SUPPLIER_INVOICE_ID,
      document_name: 'PINV-ERP-0001',
      status: 'succeeded',
      attempts: 1,
      max_attempts: 6,
      available_at: '2026-03-01T12:00:00+00:00',
      quotation_name: 'PINV-ERP-0001',
      last_error: null,
      created_at: '2026-03-01T11:00:00+00:00',
      updated_at: '2026-03-01T12:00:00+00:00',
    },
    {
      id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
      offer_id: null,
      offer_number: 'INV-2026-0801',
      doctype: 'Sales Invoice',
      reference_type: 'customer_invoice',
      reference_id: CUSTOMER_INVOICE_ID,
      document_name: 'SINV-ERP-0001',
      status: 'succeeded',
      attempts: 1,
      max_attempts: 6,
      available_at: '2026-03-01T12:00:00+00:00',
      quotation_name: 'SINV-ERP-0001',
      last_error: null,
      created_at: '2026-03-01T11:00:00+00:00',
      updated_at: '2026-03-01T12:00:00+00:00',
    },
  ]

  await page.route('**/api/v1/ops/outbox?**', (route: Route) =>
    route.fulfill({
      status: 200,
      json: {
        jobs,
        total: jobs.length,
        limit: 25,
        offset: 0,
        doctype_counts: { 'Purchase Order': 1, 'Purchase Invoice': 1, 'Sales Invoice': 1 },
      },
    }),
  )
  await page.route('**/api/v1/procurement/**', async (route: Route) => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/health')) {
      await route.fulfill({ status: 200, json: { purchase_orders: 1, exceptions: 1 } })
      return
    }
    if (path.endsWith('/purchase-orders')) {
      await route.fulfill({
        status: 200,
        json: { purchase_orders: [po], count: 1, limit: 20, offset: 0 },
      })
      return
    }
    if (path.endsWith('/supplier-invoices')) {
      const url = new URL(route.request().url())
      if (url.searchParams.get('exception_only') === 'true') {
        await route.fulfill({
          status: 200,
          json: { supplier_invoices: [supplierInvoice], count: 1, limit: 10, offset: 0 },
        })
      } else {
        await route.fulfill({
          status: 200,
          json: { supplier_invoices: [supplierInvoice], count: 1, limit: 20, offset: 0 },
        })
      }
      return
    }
    if (path.endsWith('/margins')) {
      await route.fulfill({ status: 200, json: { margins: [], count: 0, limit: 50, offset: 0 } })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked procurement request' } })
  })
  await page.route('**/api/v1/invoices**', async (route: Route) => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/seller-profile')) {
      await route.fulfill({
        status: 200,
        json: {
          complete: true,
          missing_fields: [],
          required_fields: [],
          company_name: 'Yasmina GmbH',
          street: 'Hauptstr. 1',
          postal_code: '10115',
          city: 'Berlin',
          country_code: 'DE',
          email: null,
          phone: null,
          vat_id: 'DE123456789',
          message: null,
        },
      })
      return
    }
    if (path.endsWith(`/${CUSTOMER_INVOICE_ID}/credit-notes`)) {
      await route.fulfill({
        status: 200,
        json: { invoice_id: CUSTOMER_INVOICE_ID, credit_notes: [] },
      })
      return
    }
    if (path.endsWith(`/${CUSTOMER_INVOICE_ID}`)) {
      await route.fulfill({
        status: 200,
        json: { invoice, events: [], event_chain_valid: true },
      })
      return
    }
    if (path === '/api/v1/invoices') {
      await route.fulfill({
        status: 200,
        json: { invoices: [invoice], count: 1, limit: 10, offset: 0 },
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked invoice request' } })
  })

  await login(page, fixtures.admin)
  await page.goto('/ops/outbox')
  const poLink = page.getByRole('link', { name: /Open purchase order PO-P7B-0001/ })
  const piLink = page.getByRole('link', { name: /Open purchase invoice SUP-INV-P7B-0001/ })
  const invoiceLink = page.getByRole('link', { name: /Open invoice INV-2026-0801/ })
  await expect(poLink).toHaveAttribute('href', `/procurement?po=${PO_ID}`)
  await expect(piLink).toHaveAttribute('href', `/procurement?supplier_invoice=${SUPPLIER_INVOICE_ID}`)
  await expect(invoiceLink).toHaveAttribute('href', `/invoices?invoice=${CUSTOMER_INVOICE_ID}`)

  await poLink.click()
  await expect(page).toHaveURL(new RegExp(`/procurement\\?po=${PO_ID}`))
  const poRow = page.locator(`#purchase-order-${PO_ID}`)
  await expect(poRow).toHaveAttribute('data-highlighted', 'true')
  await expect(poRow).toContainText('PO-P7B-0001')

  await page.goto('/ops/outbox')
  await page.getByRole('link', { name: /Open purchase invoice SUP-INV-P7B-0001/ }).click()
  await expect(page).toHaveURL(new RegExp(`/procurement\\?supplier_invoice=${SUPPLIER_INVOICE_ID}`))
  const supplierInvoiceRow = page.locator(`#supplier-invoice-${SUPPLIER_INVOICE_ID}`)
  await expect(supplierInvoiceRow).toHaveAttribute('data-highlighted', 'true')
  await expect(supplierInvoiceRow).toContainText('SUP-INV-P7B-0001')

  await page.goto('/ops/outbox')
  await page.getByRole('link', { name: /Open invoice INV-2026-0801/ }).click()
  await expect(page).toHaveURL(new RegExp(`/invoices\\?invoice=${CUSTOMER_INVOICE_ID}`))
  await expect(page.getByRole('dialog', { name: 'Invoice INV-2026-0801' })).toBeVisible()
})

test('numeric score filters are forwarded on tenders and private sector', async ({ page }) => {
  const tenderRequests: URL[] = []
  const privateRequests: URL[] = []

  await page.route('**/api/v1/tenders/cpv-categories', (route) =>
    route.fulfill({ status: 200, json: { categories: [], total_codes: 0, default_select_all: true } }),
  )
  await page.route('**/api/v1/tenders?*', async (route: Route) => {
    tenderRequests.push(new URL(route.request().url()))
    await route.fulfill({ status: 200, json: { tenders: [], count: 0, limit: 10, offset: 0 } })
  })
  await page.route('**/api/v1/private-purchases?*', async (route: Route) => {
    privateRequests.push(new URL(route.request().url()))
    await route.fulfill({
      status: 200,
      json: {
        opportunities: [],
        count: 0,
        limit: 100,
        offset: 0,
        stats: {
          total: 0,
          private_rfp: 0,
          corporate_buyer_portal: 0,
          private_supplier: 0,
          buyer_portals: 0,
          pursue: 0,
          review: 0,
          skip: 0,
          unqualified: 0,
          average_score: null,
          top_bundeslaender: [],
        },
        filters: {},
      },
    })
  })
  await page.route('**/api/v1/private-purchases/sources', (route) =>
    route.fulfill({ status: 200, json: { sources: [], count: 0, enabled: 0 } }),
  )

  await login(page, fixtures.admin)
  await page.goto('/tenders')
  await page.getByLabel('Min score').fill('7')
  await page.getByLabel('Max score').fill('9')
  await expect
    .poll(() => {
      const last = tenderRequests.at(-1)
      return last === undefined
        ? null
        : [last.searchParams.get('min_score'), last.searchParams.get('max_score')]
    })
    .toEqual(['7', '9'])

  await page.goto('/private-sector')
  await page.getByLabel('Min score').fill('8')
  await page.getByLabel('Max score').fill('10')
  await expect
    .poll(() => {
      const last = privateRequests.at(-1)
      return last === undefined
        ? null
        : [last.searchParams.get('min_score'), last.searchParams.get('max_score')]
    })
    .toEqual(['8', '10'])
})

test('reporting surfaces actual vs quoted margin totals and variance', async ({ page }) => {
  await page.route('**/api/v1/reporting/**', async (route: Route) => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/summary')) {
      await route.fulfill({
        status: 200,
        json: {
          kpis: {
            tenders: 1,
            offers: 1,
            pipeline_value: '0.00',
            won_offers: 1,
            win_rate: '1.0000',
            gross_invoiced: '0.00',
            outstanding: '0.00',
            overdue_amount: '0.00',
            currency: 'EUR',
          },
          pipeline: [],
          win_loss: {
            won_count: 1,
            lost_count: 0,
            won_value: '1000.00',
            lost_value: '0.00',
            win_rate: '1.0000',
          },
          conversion: {
            total_tenders: 1,
            tenders_with_offers: 1,
            tenders_with_accepted_offers: 1,
            offer_conversion_rate: '1.0000',
            tender_coverage_rate: '1.0000',
            tender_win_rate: '1.0000',
          },
        },
      })
      return
    }
    if (path.endsWith('/margins')) {
      await route.fulfill({
        status: 200,
        json: {
          customers: [],
          suppliers: [],
          tenders: [],
          actual_vs_quoted: {
            offer_count: 1,
            realized_offer_count: 1,
            quoted_revenue_net: '1000.00',
            quoted_cost_net: '600.00',
            quoted_margin_net: '400.00',
            quoted_margin_rate: '0.4000',
            actual_cost_net: '700.00',
            actual_margin_net: '300.00',
            actual_margin_rate: '0.3000',
            margin_variance_net: '-100.00',
            margin_variance_rate: '-0.1000',
            invoice_count: 1,
            exception_count: 0,
            currency: 'EUR',
          },
        },
      })
      return
    }
    if (path.endsWith('/aging')) {
      await route.fulfill({
        status: 200,
        json: {
          buckets: [],
          invoice_count: 0,
          paid_total: '0.00',
          overdue_total: '0.00',
          outstanding_total: '0.00',
          currency: 'EUR',
        },
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked reporting request' } })
  })

  await login(page, fixtures.admin)
  await page.goto('/reporting')
  await expect(
    page.getByRole('heading', { name: 'Actual vs quoted margin', level: 2 }),
  ).toBeVisible()
  await expect(page.getByText(/400,00/).first()).toBeVisible()
  await expect(page.getByText(/300,00/).first()).toBeVisible()
  await expect(page.getByText(/-100,00/).first()).toBeVisible()
  await expect(page.getByText('1 / 1')).toBeVisible()
})
