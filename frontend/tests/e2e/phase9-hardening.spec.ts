import { expect, test, type Route } from '@playwright/test'

import { fixtures, login } from './fixtures'

const TENDER_ID = '91111111-1111-4111-8111-111111111119'
const ITEM_ID = '91111111-1111-4111-8111-111111111120'
const ACCOUNT_ID = '92222222-2222-4222-8222-222222222229'
const MESSAGE_ID = '93333333-3333-4333-8333-333333333339'
const OPPORTUNITY_ID = '94444444-4444-4444-8444-444444444449'
const SUPPLIER_ID = '95555555-5555-4555-8555-555555555559'

function buildTender() {
  return {
    id: TENDER_ID,
    tender_number: 'MAN-P9-0001',
    title: 'P9 hardening tender',
    description: 'Hardening test tender',
    client_name: 'Klinik Muster GmbH',
    client_contact_email: 'einkauf@klinik-muster.de',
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
        id: ITEM_ID,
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
  }
}

function buildOfferLine(overrides: Record<string, unknown> = {}) {
  return {
    id: '96666666-6666-4666-8666-666666666661',
    offer_id: null,
    position_number: '1',
    description: 'Müllsäcke 120L',
    tender_item_id: null,
    supplier_quote_line_id: null,
    quantity: '10.0000',
    unit: 'STUECK',
    cost_unit_price_net: '10.0000',
    margin_rate: '0.1500',
    margin_mode: 'markup',
    discount_rate: '0.0000',
    unit_price_net: '11.5000',
    total_net: '115.00',
    vat_rate: '0.1900',
    ...overrides,
  }
}

function buildOffer(overrides: Record<string, unknown> = {}) {
  return {
    id: '97777777-7777-4777-8777-777777777771',
    offer_number: 'AN-P9-FREIGHT',
    version: 1,
    parent_offer_id: null,
    customer_name: 'Stadt Muster',
    customer_contact_email: 'einkauf@example.com',
    customer_reference: 'MAN-P9-0001',
    tender_id: TENDER_ID,
    supplier_id: null,
    supplier_name: null,
    supplier_email: null,
    source_email_id: null,
    source_email_subject: null,
    status: 'DRAFT',
    currency: 'EUR',
    lines: [
      buildOfferLine(),
      buildOfferLine({
        id: '96666666-6666-4666-8666-666666666662',
        position_number: 'FREIGHT',
        description: 'Fracht / Freight',
        quantity: '1.0000',
        cost_unit_price_net: '25.0000',
        margin_rate: '0.0000',
        unit_price_net: '25.0000',
        total_net: '25.00',
      }),
      buildOfferLine({
        id: '96666666-6666-4666-8666-666666666663',
        position_number: 'PALLET',
        description: 'Pallet fee',
        quantity: '2.0000',
        unit: 'PALETTE',
        cost_unit_price_net: '12.5000',
        margin_rate: '0.0000',
        unit_price_net: '12.5000',
        total_net: '25.00',
      }),
    ],
    margin_rate: '0.1500',
    total_net: '165.00',
    vat_rate: '0.1900',
    total_vat: '31.35',
    total_gross: '196.35',
    valid_until: '2026-12-31',
    payment_terms: null,
    delivery_terms: null,
    ed25519_approval_signature: null,
    approval_payload_hash: null,
    approved_by: null,
    approved_at: null,
    self_approved: false,
    rejection_reason: null,
    rejected_by: null,
    rejected_at: null,
    owner: fixtures.admin.username,
    erpnext_quotation_name: null,
    invoice_artifacts: {},
    gaeb_export_path: null,
    notes: null,
    created_at: '2026-12-12T09:00:00Z',
    updated_at: '2026-12-12T09:00:00Z',
    active_invoice_id: null,
    active_invoice_number: null,
    active_invoice_status: null,
    ...overrides,
  }
}

test('edit draft offer formats freight and pallet charges and accepts German commas', async ({
  page,
}) => {
  const offer = buildOffer()
  let patchBody: Record<string, unknown> | null = null

  await page.route('**/api/v1/offers**', async (route: Route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (request.method() === 'GET' && path === '/api/v1/offers') {
      await route.fulfill({
        status: 200,
        json: { offers: [offer], count: 1, limit: 25, offset: 0 },
      })
      return
    }
    if (request.method() === 'GET' && path === `/api/v1/offers/${offer.id}`) {
      await route.fulfill({
        status: 200,
        json: { offer, vat_breakdown: [] },
      })
      return
    }
    if (request.method() === 'PATCH' && path === `/api/v1/offers/${offer.id}`) {
      patchBody = request.postDataJSON() as Record<string, unknown>
      await route.fulfill({
        status: 200,
        json: { offer, vat_breakdown: [] },
      })
      return
    }
    await route.continue()
  })

  await login(page, fixtures.admin)
  await page.goto('/offers')
  await page.getByRole('button', { name: `Edit draft offer ${offer.offer_number}` }).click()
  const dialog = page.getByRole('dialog', { name: `Edit draft offer ${offer.offer_number}` })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByLabel('Freight (flat, net)')).toHaveValue('25.00')
  await expect(dialog.getByLabel('Pallet unit (net)')).toHaveValue('12.50')
  await expect(dialog.getByLabel('Pallet count')).toHaveValue('2')

  await dialog.getByLabel('Freight (flat, net)').fill('30,5')
  await dialog.getByLabel('Pallet unit (net)').fill('15,75')
  const quantityInput = dialog.getByLabel('Quantity for 1')
  const unitPriceInput = dialog.getByLabel('Unit price for 1')
  const vatInput = dialog.getByLabel('VAT for 1')
  await quantityInput.fill('2,5')
  await vatInput.fill('7,5')
  await unitPriceInput.fill('14,95abc')
  await dialog.getByRole('button', { name: 'Save draft' }).click()
  await expect(dialog.getByRole('alert')).toContainText('enter a non-negative unit price')
  expect(patchBody).toBeNull()
  await unitPriceInput.fill('14,95')
  await expect(dialog.getByText(/Current VAT split:/)).toContainText('7,5 %')
  await dialog.getByRole('button', { name: 'Save draft' }).click()

  await expect.poll(() => patchBody).not.toBeNull()
  expect(patchBody).toMatchObject({
    freight_flat_net: '30.50',
    pallet_unit_net: '15.75',
    pallet_count: 2,
    lines: [
      {
        position_number: '1',
        vat_rate: '0.0750',
        quantity: '2.5',
        unit_price_net: '14.9500',
      },
    ],
  })
})

test('standalone invoice previews German comma decimals and normalizes them on submit', async ({
  page,
}) => {
  const invoiceBodies: Record<string, unknown>[] = []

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
    if (path === '/api/v1/invoices' && request.method() === 'GET') {
      await route.fulfill({
        status: 200,
        json: { invoices: [], count: 0, limit: 10, offset: 0 },
      })
      return
    }
    if (path === '/api/v1/invoices' && request.method() === 'POST') {
      invoiceBodies.push(request.postDataJSON() as Record<string, unknown>)
      await route.fulfill({
        status: 201,
        json: { invoice: { invoice_number: 'INV-2026-0902' }, artifacts: {}, events: [] },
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
  await dialog.getByLabel('Description 1').fill('Hygiene service')
  await dialog.getByLabel('Quantity 1').fill('2,5')
  await dialog.getByLabel('Unit price net 1').fill('10,00')
  await dialog.getByLabel('VAT 1').fill('0,19')

  const totals = dialog.locator('dl')
  await expect(totals).toContainText('25,00')
  await expect(totals).toContainText('4,75')
  await expect(totals).toContainText('29,75')

  await dialog.getByRole('button', { name: 'Issue standalone invoice' }).click()
  await expect.poll(() => invoiceBodies.length).toBe(1)
  expect(invoiceBodies[0]).toMatchObject({
    buyer_name: 'Klinik Solo GmbH',
    buyer_reference: '991-03730-19',
    currency: 'EUR',
    lines: [
      {
        description: 'Hygiene service',
        quantity: '2.5',
        unit_price_net: '10.0000',
        vat_rate: '0.1900',
      },
    ],
  })
})

function buildPurchaseOrder() {
  return {
    id: '98888888-8888-4888-8888-888888888881',
    po_number: 'PO-P9-0001',
    supplier_id: SUPPLIER_ID,
    supplier_name: 'Hygiene Gross GmbH',
    supplier_contact_email: 'sales@hygiene.example',
    tender_id: null,
    supplier_quote_id: null,
    customer_offer_id: null,
    status: 'PARTIALLY_DELIVERED',
    currency: 'EUR',
    order_date: '2026-03-01',
    expected_delivery_date: '2026-03-10',
    sent_at: '2026-03-01T10:00:00Z',
    confirmed_at: '2026-03-02T10:00:00Z',
    delivered_at: null,
    cancelled_at: null,
    total_net: '300.00',
    notes: null,
    requested_by: fixtures.admin.username,
    lines: [
      {
        id: '98888888-8888-4888-8888-888888888882',
        purchase_order_id: '98888888-8888-4888-8888-888888888881',
        supplier_quote_line_id: '98888888-8888-4888-8888-888888888883',
        line_number: 1,
        description: 'Already received item',
        tender_item_id: null,
        quantity: '10.0000',
        unit: 'KARTON',
        unit_price_net: '20.0000',
        total_net: '200.00',
        received_quantity: '10.0000',
      },
      {
        id: '98888888-8888-4888-8888-888888888884',
        purchase_order_id: '98888888-8888-4888-8888-888888888881',
        supplier_quote_line_id: '98888888-8888-4888-8888-888888888885',
        line_number: 2,
        description: 'Open item',
        tender_item_id: null,
        quantity: '10.0000',
        unit: 'KARTON',
        unit_price_net: '10.0000',
        total_net: '100.00',
        received_quantity: '4.0000',
      },
    ],
    created_at: '2026-03-01T09:00:00Z',
    updated_at: '2026-03-01T09:00:00Z',
  }
}

function buildSupplierInvoice(
  id: string,
  invoiceNumber: string,
  status: string,
  exceptionCodes: string[],
) {
  return {
    id,
    purchase_order_id: '98888888-8888-4888-8888-888888888881',
    po_number: 'PO-P9-0001',
    supplier_id: SUPPLIER_ID,
    supplier_name: 'Hygiene Gross GmbH',
    invoice_number: invoiceNumber,
    invoice_date: '2026-03-02',
    delivery_date: '2026-03-09',
    due_date: '2026-03-16',
    currency: 'EUR',
    total_net: '200.00',
    total_vat: '38.00',
    total_gross: '238.00',
    status,
    exception_codes: exceptionCodes,
    variance_net: '0.00',
    match_details: {},
    matched_at: '2026-03-02T10:00:00Z',
    notes: null,
    received_by: fixtures.admin.username,
    lines: [],
    created_at: '2026-03-02T09:00:00Z',
    updated_at: '2026-03-02T09:00:00Z',
  }
}

test('goods receipt skips fully received lines and resolved invoices hide re-match', async ({
  page,
}) => {
  const po = buildPurchaseOrder()
  let receiptBody: Record<string, unknown> | null = null
  const exception = buildSupplierInvoice(
    '99999999-9999-4999-8999-999999999991',
    'SUP-P9-EXCEPTION',
    'EXCEPTION',
    ['PRICE_MISMATCH'],
  )
  const approved = buildSupplierInvoice(
    '99999999-9999-4999-8999-999999999992',
    'SUP-P9-APPROVED',
    'APPROVED',
    [],
  )

  await page.route('**/api/v1/procurement/**', async (route: Route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path.endsWith('/health')) {
      await route.fulfill({ status: 200, json: { purchase_orders: 1, exceptions: 1 } })
      return
    }
    if (path.endsWith('/margins')) {
      await route.fulfill({ status: 200, json: { margins: [], count: 0, limit: 50, offset: 0 } })
      return
    }
    if (path.endsWith('/purchase-orders') && request.method() === 'GET') {
      await route.fulfill({
        status: 200,
        json: { purchase_orders: [po], count: 1, limit: 20, offset: 0 },
      })
      return
    }
    if (path.endsWith('/goods-receipts') && request.method() === 'POST') {
      receiptBody = request.postDataJSON() as Record<string, unknown>
      await route.fulfill({ status: 200, json: { purchase_order: po } })
      return
    }
    if (path.endsWith('/supplier-invoices') && request.method() === 'GET') {
      const url = new URL(request.url())
      const exceptionOnly = url.searchParams.get('exception_only') === 'true'
      await route.fulfill({
        status: 200,
        json: {
          supplier_invoices: exceptionOnly ? [exception] : [approved, exception],
          count: exceptionOnly ? 1 : 2,
          limit: exceptionOnly ? 10 : 20,
          offset: 0,
        },
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: `unmocked ${path}` } })
  })

  await login(page, fixtures.admin)
  await page.goto('/procurement')
  await page.getByRole('button', { name: 'Record goods receipt for PO-P9-0001' }).click()
  const dialog = page.getByRole('dialog', { name: /Record goods receipt/ })
  await expect(dialog).toBeVisible()
  const closedLine = dialog.getByLabel('Received quantity for line 1')
  const openLine = dialog.getByLabel('Received quantity for line 2')
  await expect(closedLine).toBeDisabled()
  await expect(closedLine).toHaveValue('')
  await expect(openLine).toHaveValue('6')
  await openLine.fill('2')
  await dialog.getByRole('button', { name: 'Record receipt' }).click()

  await expect.poll(() => receiptBody).not.toBeNull()
  expect(receiptBody).toMatchObject({
    lines: [
      {
        purchase_order_line_id: '98888888-8888-4888-8888-888888888884',
        received_quantity: '2',
      },
    ],
  })

  const approvedRow = page.locator(`#supplier-invoice-${approved.id}`)
  await expect(approvedRow).toBeVisible()
  await expect(
    approvedRow.getByRole('button', { name: 'Re-match supplier invoice SUP-P9-APPROVED' }),
  ).toHaveCount(0)
  const exceptionRow = page.locator(`#supplier-invoice-${exception.id}`)
  await expect(
    exceptionRow.getByRole('button', { name: 'Re-match supplier invoice SUP-P9-EXCEPTION' }),
  ).toBeVisible()
})

test('dispatch RFQ dialog searches saved suppliers and forwards supplier_id', async ({
  page,
}) => {
  const tender = buildTender()
  const supplierSearchCalls: string[] = []
  let dispatchBody: Record<string, unknown> | null = null

  await page.route('**/api/v1/tenders/cpv-categories', (route) =>
    route.fulfill({ status: 200, json: { categories: [], total_codes: 0, default_select_all: true } }),
  )
  await page.route('**/api/v1/tenders?*', (route) =>
    route.fulfill({ status: 200, json: { tenders: [tender], count: 1, limit: 10, offset: 0 } }),
  )
  await page.route(`**/api/v1/tenders/${TENDER_ID}`, (route) =>
    route.fulfill({
      status: 200,
      json: {
        tender,
        document: { available: false, filename: null, source_format: 'MANUAL' },
      },
    }),
  )
  await page.route('**/api/v1/supplier-quotes?*', (route) =>
    route.fulfill({ status: 200, json: { quotes: [], count: 0, limit: 50, offset: 0 } }),
  )
  await page.route('**/api/v1/offers?*', (route) =>
    route.fulfill({ status: 200, json: { offers: [], count: 0, limit: 200, offset: 0 } }),
  )
  await page.route('**/api/v1/email-accounts/messages?*', (route) =>
    route.fulfill({ status: 200, json: { messages: [], count: 0, limit: 50, offset: 0 } }),
  )
  await page.route('**/api/v1/email-accounts/sync-status', (route) =>
    route.fulfill({ status: 200, json: { sync_due_after_seconds: 120, accounts: [] } }),
  )
  await page.route('**/api/v1/email-accounts', (route) =>
    route.fulfill({ status: 200, json: { oauth_configured: true, accounts: [] } }),
  )
  await page.route('**/api/v1/suppliers/facets', (route) =>
    route.fulfill({ status: 200, json: { countries: [], categories: [] } }),
  )
  await page.route('**/api/v1/suppliers?*', async (route: Route) => {
    const url = new URL(route.request().url())
    const search = url.searchParams.get('search') ?? ''
    supplierSearchCalls.push(search)
    const suppliers =
      search === 'Hygiene'
        ? [
            {
              id: SUPPLIER_ID,
              name: 'Hygiene Gross GmbH',
              legal_name: 'Hygiene Gross GmbH',
              email: 'rfq@hygiene-gross.de',
              primary_contact_name: 'Erika Muster',
              primary_contact_email: 'rfq@hygiene-gross.de',
              primary_contact_phone: null,
              product_categories: ['hygiene_paper'],
              relationship_type: 'supplier',
              country_code: 'DE',
              city: 'Berlin',
              street: null,
              postal_code: null,
              website: null,
              payment_terms: null,
              delivery_days: null,
              notes: null,
              is_active: true,
              contacts: [],
              erpnext_supplier_id: null,
              created_at: '2026-01-01T09:00:00Z',
              updated_at: '2026-01-01T09:00:00Z',
            },
          ]
        : []
    await route.fulfill({
      status: 200,
      json: { suppliers, count: suppliers.length, limit: 200, offset: 0 },
    })
  })
  await page.route('**/api/v1/integrations/rfq/dispatch', async (route: Route) => {
    dispatchBody = route.request().postDataJSON() as Record<string, unknown>
    await route.fulfill({
      status: 200,
      json: {
        status: 'dispatched',
        transport: 'n8n',
        event_id: 'evt-p9',
        idempotency_key: 'rfq-p9',
        webhook_status: 202,
        replayed: false,
      },
    })
  })

  await login(page, fixtures.sales)
  await page.goto(`/tenders?tender=${TENDER_ID}`)
  const sheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(sheet).toBeVisible()
  await sheet.getByRole('button', { name: 'Dispatch RFQ' }).click()
  const dialog = page.getByRole('dialog', { name: 'Dispatch RFQ for MAN-P9-0001' })
  await expect(dialog).toBeVisible()
  await dialog.getByLabel('Search saved suppliers').fill('Hygiene')
  await expect.poll(() => supplierSearchCalls).toContain('Hygiene')
  await dialog.getByRole('combobox', { name: 'Saved supplier' }).click()
  await page.getByRole('option', { name: 'Hygiene Gross GmbH' }).click()
  await expect(dialog.getByLabel(/^Name/)).toHaveValue('Hygiene Gross GmbH')
  await expect(dialog.getByLabel(/^E-mail/)).toHaveValue('rfq@hygiene-gross.de')
  await dialog.getByRole('button', { name: 'Dispatch RFQ' }).click()

  await expect.poll(() => dispatchBody).not.toBeNull()
  expect(dispatchBody).toMatchObject({
    tender_id: TENDER_ID,
    suppliers: [
      {
        supplier_id: SUPPLIER_ID,
        name: 'Hygiene Gross GmbH',
        email: 'rfq@hygiene-gross.de',
      },
    ],
  })
})

test('tender email threads show attachments, reader and reply for account-less SMTP copies', async ({
  page,
}) => {
  const tender = buildTender()
  const account = {
    id: ACCOUNT_ID,
    provider: 'zoho_mail',
    region_domain: 'eu',
    email_address: 'sales@oneeuro.net',
    display_name: 'OneEuro Sales',
    provider_account_id: '42',
    scopes: ['ZohoMail.accounts.READ', 'ZohoMail.messages.ALL'],
    token_expires_at: '2027-01-01T00:00:00Z',
    sync_cursor: null,
    status: 'active',
    last_error: null,
    last_synced_at: null,
    is_default_sender: true,
    connected_by: fixtures.admin.username,
    created_at: '2026-01-01T09:00:00Z',
    updated_at: '2026-01-01T09:00:00Z',
    message_count: 1,
  }
  const message = {
    id: MESSAGE_ID,
    account_id: null,
    provider_message_id: 'smtp-copy-1',
    provider_thread_id: null,
    folder_id: 'sent',
    direction: 'outbound',
    from_email: 'sales@oneeuro.net',
    from_name: 'OneEuro Sales',
    to_emails: ['supplier@example.de'],
    cc_emails: [],
    subject: 'RFQ MAN-P9-0001',
    snippet: 'Please find our RFQ attached.',
    body_text: 'Please find our RFQ attached. Full SMTP copy body.',
    received_at: '2026-03-02T10:15:00Z',
    is_unread: false,
    has_attachments: true,
    attachments: [
      {
        attachment_id: 'a-1',
        filename: 'anfrage.pdf',
        content_type: 'application/pdf',
        size: 2048,
        inline: false,
        supported: true,
        scan_status: 'clean',
        text_status: 'extracted',
        text_chars: 1200,
        page_count: 2,
        table_count: 1,
        ocr_pages: 0,
        error: null,
      },
    ],
    parsed_quote: null,
    quote_parse_status: null,
    draft_offer_id: null,
    draft_offer_number: null,
    draft_offer_status: null,
    supplier_quote_id: null,
    supplier_quote_reference: null,
    supplier_quote_status: null,
    matched_supplier_id: SUPPLIER_ID,
    matched_supplier_name: 'Hygiene Gross GmbH',
    matched_tender_id: TENDER_ID,
    matched_tender_number: 'MAN-P9-0001',
    created_at: '2026-03-02T10:15:00Z',
  }
  let sentBody: Record<string, unknown> | null = null

  await page.route('**/api/v1/tenders/cpv-categories', (route) =>
    route.fulfill({ status: 200, json: { categories: [], total_codes: 0, default_select_all: true } }),
  )
  await page.route('**/api/v1/tenders?*', (route) =>
    route.fulfill({ status: 200, json: { tenders: [tender], count: 1, limit: 10, offset: 0 } }),
  )
  await page.route(`**/api/v1/tenders/${TENDER_ID}`, (route) =>
    route.fulfill({
      status: 200,
      json: {
        tender,
        document: { available: false, filename: null, source_format: 'MANUAL' },
      },
    }),
  )
  await page.route('**/api/v1/supplier-quotes?*', (route) =>
    route.fulfill({ status: 200, json: { quotes: [], count: 0, limit: 50, offset: 0 } }),
  )
  await page.route('**/api/v1/offers?*', (route) =>
    route.fulfill({ status: 200, json: { offers: [], count: 0, limit: 200, offset: 0 } }),
  )
  await page.route('**/api/v1/email-accounts/messages?*', (route) =>
    route.fulfill({
      status: 200,
      json: { messages: [message], count: 1, limit: 50, offset: 0 },
    }),
  )
  await page.route('**/api/v1/email-accounts/messages/*/attachments/*', (route) =>
    route.fulfill({
      status: 200,
      headers: {
        'Content-Type': 'application/pdf',
        'Content-Disposition': 'inline; filename="anfrage.pdf"',
      },
      body: Buffer.from('%PDF-1.4\n% E2E attachment\n%%EOF\n'),
    }),
  )
  await page.route('**/api/v1/email-accounts/sync-status', (route) =>
    route.fulfill({ status: 200, json: { sync_due_after_seconds: 120, accounts: [] } }),
  )
  await page.route('**/api/v1/email-accounts', (route) =>
    route.fulfill({
      status: 200,
      json: {
        oauth_configured: true,
        provider: 'zoho_mail',
        region_domain: 'eu',
        accounts_domain: 'https://accounts.zoho.eu',
        mail_api_base: 'https://mail.zoho.eu/api',
        redirect_uri: 'http://127.0.0.1:8000/api/v1/email-accounts/zoho/callback',
        scopes: ['ZohoMail.accounts.READ', 'ZohoMail.messages.ALL'],
        accounts: [account],
      },
    }),
  )
  await page.route(`**/api/v1/email-accounts/${ACCOUNT_ID}/send`, async (route: Route) => {
    sentBody = route.request().postDataJSON() as Record<string, unknown>
    await route.fulfill({ status: 200, json: { status: 'sent', message } })
  })

  await login(page, fixtures.sales)
  await page.goto(`/tenders?tender=${TENDER_ID}`)
  const sheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(sheet).toBeVisible()
  await expect(sheet.getByText('anfrage.pdf')).toBeVisible()
  await sheet.getByRole('button', { name: 'View anfrage.pdf' }).click()
  const viewer = page.getByRole('dialog', { name: 'anfrage.pdf' })
  await expect(viewer).toBeVisible()
  await viewer.getByRole('button', { name: 'Close preview' }).click()

  await sheet.getByRole('button', { name: 'Read full message' }).click()
  const reader = page.getByRole('dialog', { name: 'RFQ MAN-P9-0001' })
  await expect(reader).toBeVisible()
  await expect(reader.getByText('Full SMTP copy body')).toBeVisible()
  await reader.getByRole('button', { name: 'Close reader' }).click()

  await sheet.getByText('Reply via Zoho Mail', { exact: true }).click()
  await expect(sheet.getByLabel('To', { exact: true })).toHaveValue('supplier@example.de')
  await sheet.getByLabel('Message', { exact: true }).fill('Thank you for your RFQ.')
  await sheet.getByRole('button', { name: 'Send reply', exact: true }).click()

  await expect.poll(() => sentBody).not.toBeNull()
  expect(sentBody).toMatchObject({
    to_emails: ['supplier@example.de'],
    reply_to_message_id: MESSAGE_ID,
    tender_id: TENDER_ID,
  })
})

test('offer creation auto-selects only received or validated supplier quotes', async ({
  page,
}) => {
  const tender = buildTender()
  const quoteBase = {
    id: '',
    supplier_id: null,
    supplier_contact_email: null,
    quote_reference: '',
    tender_id: TENDER_ID,
    currency: 'EUR',
    valid_until: null,
    payment_terms: null,
    incoterms: null,
    delivery_days: null,
    notes: null,
    lines: [],
    total_net: null,
    accepted_at: null,
    accepted_by: null,
    source_document: null,
    raw_extraction: {},
    created_at: '2026-03-01T09:00:00Z',
    updated_at: '2026-03-01T09:00:00Z',
    source: 'DASHBOARD',
    line_count: 0,
  }
  const rejected = {
    ...quoteBase,
    id: '99999999-1111-4111-8111-111111111111',
    supplier_name: 'Rejected Supplier',
    quote_reference: 'Q-REJ',
    status: 'REJECTED',
  }
  const received = {
    ...quoteBase,
    id: '99999999-2222-4222-8222-222222222222',
    supplier_name: 'Received Supplier',
    quote_reference: 'Q-OK',
    status: 'RECEIVED',
  }

  await page.route('**/api/v1/tenders/cpv-categories', (route) =>
    route.fulfill({ status: 200, json: { categories: [], total_codes: 0, default_select_all: true } }),
  )
  await page.route('**/api/v1/tenders?*', (route) =>
    route.fulfill({ status: 200, json: { tenders: [tender], count: 1, limit: 10, offset: 0 } }),
  )
  await page.route(`**/api/v1/tenders/${TENDER_ID}`, (route) =>
    route.fulfill({
      status: 200,
      json: {
        tender,
        document: { available: false, filename: null, source_format: 'MANUAL' },
      },
    }),
  )
  await page.route('**/api/v1/supplier-quotes?*', (route) =>
    route.fulfill({
      status: 200,
      json: { quotes: [rejected, received], count: 2, limit: 50, offset: 0 },
    }),
  )
  await page.route(`**/api/v1/tenders/${TENDER_ID}/price`, (route) =>
    route.fulfill({
      status: 200,
      json: {
        offer: buildOffer({
          lines: [buildOfferLine()],
          total_net: '115.00',
          total_vat: '21.85',
          total_gross: '136.85',
        }),
        warnings: [],
        line_previews: [],
      },
    }),
  )
  await page.route('**/api/v1/offers?*', (route) =>
    route.fulfill({ status: 200, json: { offers: [], count: 0, limit: 200, offset: 0 } }),
  )
  await page.route('**/api/v1/email-accounts/messages?*', (route) =>
    route.fulfill({ status: 200, json: { messages: [], count: 0, limit: 50, offset: 0 } }),
  )
  await page.route('**/api/v1/email-accounts/sync-status', (route) =>
    route.fulfill({ status: 200, json: { sync_due_after_seconds: 120, accounts: [] } }),
  )
  await page.route('**/api/v1/email-accounts', (route) =>
    route.fulfill({ status: 200, json: { oauth_configured: true, accounts: [] } }),
  )

  await login(page, fixtures.sales)
  await page.goto(`/tenders?tender=${TENDER_ID}`)
  const sheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(sheet).toBeVisible()
  await sheet.getByRole('button', { name: 'Create offer' }).click()
  const dialog = page.getByRole('dialog', { name: /Create offer for MAN-P9-0001/ })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByRole('combobox', { name: 'Supplier quote', exact: true })).toContainText(
    'Received Supplier',
  )
  await expect(dialog.getByRole('combobox', { name: 'Supplier quote', exact: true })).not.toContainText(
    'Rejected Supplier',
  )
})

test('sales users do not see private-sector promotion actions', async ({ page }) => {
  const opportunity = {
    id: OPPORTUNITY_ID,
    record_type: 'private_rfp',
    source_domain: 'klinik-p9.de',
    source_url: 'https://klinik-p9.de/rfq',
    source_label: 'klinik-p9.de',
    company_name: 'Klinik P9 GmbH',
    company_type: 'hospitality_healthcare',
    title: 'Hygiene RFQ',
    description: 'Private RFQ',
    street: 'Musterstr. 1',
    postal_code: '80331',
    city: 'München',
    bundesland: 'Bayern',
    country: 'DE',
    contact_email: 'einkauf@klinik-p9.de',
    contact_phone: null,
    website: null,
    portal_registration_url: null,
    cpv_categories: ['waste_bags'],
    cpv_codes: ['19640000'],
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

  await page.route('**/api/v1/tenders/cpv-categories', (route) =>
    route.fulfill({ status: 200, json: { categories: [], total_codes: 0, default_select_all: true } }),
  )
  await page.route('**/api/v1/private-purchases**', async (route: Route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path.endsWith('/sources')) {
      await route.fulfill({ status: 200, json: { sources: [], count: 0, enabled: 0 } })
      return
    }
    if (path === '/api/v1/private-purchases' && request.method() === 'GET') {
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
    if (path === '/api/v1/private-purchases/cpv-categories') {
      await route.fulfill({ status: 200, json: { categories: [], total_codes: 0, default_select_all: true } })
      return
    }
    await route.fulfill({ status: 200, json: {} })
  })

  await login(page, fixtures.sales)
  await page.goto('/private-sector')
  await expect(page.getByRole('heading', { name: 'Private Sector', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: /Add to Customers/ })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /Add to Suppliers/ })).toHaveCount(0)
  await page.getByRole('button', { name: 'View details for Klinik P9 GmbH' }).click()
  const sheet = page.getByRole('dialog')
  await expect(sheet.getByText('Klinik P9 GmbH')).toBeVisible()
  await expect(sheet.getByRole('button', { name: 'Add to Customers' })).toHaveCount(0)
  await expect(sheet.getByRole('button', { name: 'Add to Suppliers' })).toHaveCount(0)
})

test('dispatch RFQ shows truncation hint, supplier_id idempotency and partial recipients', async ({
  page,
}) => {
  const tender = buildTender()
  const savedSupplier = {
    id: SUPPLIER_ID,
    name: 'Hygiene Gross GmbH',
    legal_name: 'Hygiene Gross GmbH',
    email: 'rfq@hygiene-gross.de',
    primary_contact_name: 'Erika Muster',
    primary_contact_email: 'rfq@hygiene-gross.de',
    primary_contact_phone: null,
    product_categories: ['hygiene_paper'],
    relationship_type: 'supplier',
    country_code: 'DE',
    city: 'Berlin',
    street: null,
    postal_code: null,
    website: null,
    payment_terms: null,
    delivery_days: null,
    notes: null,
    is_active: true,
    contacts: [],
    erpnext_supplier_id: null,
    created_at: '2026-01-01T09:00:00Z',
    updated_at: '2026-01-01T09:00:00Z',
  }
  const keys: string[] = []
  const dispatchBodies: Record<string, unknown>[] = []

  await page.route('**/api/v1/tenders/cpv-categories', (route) =>
    route.fulfill({ status: 200, json: { categories: [], total_codes: 0, default_select_all: true } }),
  )
  await page.route('**/api/v1/tenders?*', (route) =>
    route.fulfill({ status: 200, json: { tenders: [tender], count: 1, limit: 10, offset: 0 } }),
  )
  await page.route(`**/api/v1/tenders/${TENDER_ID}`, (route) =>
    route.fulfill({
      status: 200,
      json: {
        tender,
        document: { available: false, filename: null, source_format: 'MANUAL' },
      },
    }),
  )
  await page.route('**/api/v1/supplier-quotes?*', (route) =>
    route.fulfill({ status: 200, json: { quotes: [], count: 0, limit: 50, offset: 0 } }),
  )
  await page.route('**/api/v1/offers?*', (route) =>
    route.fulfill({ status: 200, json: { offers: [], count: 0, limit: 200, offset: 0 } }),
  )
  await page.route('**/api/v1/email-accounts/messages?*', (route) =>
    route.fulfill({ status: 200, json: { messages: [], count: 0, limit: 50, offset: 0 } }),
  )
  await page.route('**/api/v1/email-accounts/sync-status', (route) =>
    route.fulfill({ status: 200, json: { sync_due_after_seconds: 120, accounts: [] } }),
  )
  await page.route('**/api/v1/email-accounts', (route) =>
    route.fulfill({ status: 200, json: { oauth_configured: true, accounts: [] } }),
  )
  await page.route('**/api/v1/suppliers/facets', (route) =>
    route.fulfill({ status: 200, json: { countries: [], categories: [] } }),
  )
  await page.route('**/api/v1/suppliers?*', (route) =>
    route.fulfill({
      status: 200,
      json: { suppliers: [savedSupplier], count: 5, limit: 200, offset: 0 },
    }),
  )
  await page.route('**/api/v1/integrations/rfq/dispatch', async (route: Route) => {
    keys.push(route.request().headers()['idempotency-key'] ?? '')
    dispatchBodies.push(route.request().postDataJSON() as Record<string, unknown>)
    await route.fulfill({
      status: 502,
      json: {
        detail: {
          message: 'SMTP RFQ dispatch failed for failed@example.org: temporary rejection',
          partial: true,
          succeeded: ['sales@example.org'],
          failed: ['failed@example.org'],
          deliveries: [
            {
              supplier_id: SUPPLIER_ID,
              name: 'Hygiene Gross GmbH',
              email: 'sales@example.org',
              status: 'sent',
            },
            {
              supplier_id: null,
              name: 'Paper Trade AG',
              email: 'failed@example.org',
              status: 'failed',
              error: 'temporary rejection',
            },
          ],
        },
      },
    })
  })

  await login(page, fixtures.sales)
  await page.goto(`/tenders?tender=${TENDER_ID}`)
  const sheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(sheet).toBeVisible()
  await sheet.getByRole('button', { name: 'Dispatch RFQ' }).click()
  const dialog = page.getByRole('dialog', { name: 'Dispatch RFQ for MAN-P9-0001' })
  await expect(dialog).toBeVisible()
  const search = dialog.getByLabel('Search saved suppliers')
  await expect(search).toHaveAttribute(
    'placeholder',
    'Search by supplier name, legal name, or e-mail',
  )
  await expect(dialog.getByText(/showing the first 1.*refine your search/i)).toBeVisible()
  await dialog.getByRole('combobox', { name: 'Saved supplier' }).click()
  await page.getByRole('option', { name: 'Hygiene Gross GmbH' }).click()
  await dialog.getByRole('button', { name: 'Dispatch RFQ' }).click()

  await expect.poll(() => keys.length).toBe(1)
  await expect(dialog.getByText('RFQ partially delivered', { exact: true })).toBeVisible()
  await expect(dialog.getByText('Succeeded: sales@example.org', { exact: true })).toBeVisible()
  await expect(dialog.getByText('Failed: failed@example.org', { exact: true })).toBeVisible()
  await expect(dialog.getByText(/Already delivered suppliers will be skipped/)).toBeVisible()

  await dialog.getByRole('combobox', { name: 'Saved supplier' }).click()
  await page.getByRole('option', { name: 'Manual entry' }).click()
  await dialog.getByRole('button', { name: 'Dispatch RFQ' }).click()
  await expect.poll(() => keys.length).toBe(2)

  expect(keys[0]).not.toBe(keys[1])
  const firstBody = dispatchBodies[0] ?? {}
  const secondBody = dispatchBodies[1] ?? {}
  const firstSupplier = (firstBody['suppliers'] as Record<string, unknown>[])[0]
  const secondSupplier = (secondBody['suppliers'] as Record<string, unknown>[])[0]
  expect(firstSupplier['supplier_id']).toBe(SUPPLIER_ID)
  expect(secondSupplier).not.toHaveProperty('supplier_id')
})

test('read-only viewer hides unexported x84 button in offer detail and tender workspace', async ({
  page,
  request,
}) => {
  const username = `e2e-viewer-p91-${Date.now().toString(36)}`
  const password = 'E2E-Viewer-2026!'
  const adminLogin = await request.post('/api/v1/auth/token', { data: fixtures.admin })
  expect(adminLogin.status()).toBe(200)
  const adminToken = (await adminLogin.json()).access_token as string
  const created = await request.post('/api/v1/auth/users', {
    headers: { Authorization: `Bearer ${adminToken}` },
    data: {
      username,
      password,
      email: `${username}@musterstadt.de`,
      roles: ['viewer'],
    },
  })
  expect(created.status()).toBe(201)

  const tender = buildTender()
  const unexported = buildOffer({
    id: '97777777-7777-4777-8777-777777777781',
    offer_number: 'AN-P9-UNEXPORTED',
    status: 'APPROVED',
    gaeb_export_path: null,
  })
  const exported = buildOffer({
    id: '97777777-7777-4777-8777-777777777782',
    offer_number: 'AN-P9-EXPORTED',
    status: 'APPROVED',
    gaeb_export_path: 'gaeb-exports/AN-P9-EXPORTED.x84',
  })

  await page.route('**/api/v1/offers?*', async (route: Route) => {
    const tenderId = new URL(route.request().url()).searchParams.get('tender_id')
    const offers = tenderId === TENDER_ID ? [unexported] : [unexported, exported]
    await route.fulfill({
      status: 200,
      json: { offers, count: offers.length, limit: 25, offset: 0 },
    })
  })
  await page.route(`**/api/v1/offers/${unexported.id}`, (route) =>
    route.fulfill({ status: 200, json: { offer: unexported, vat_breakdown: [] } }),
  )
  await page.route(`**/api/v1/offers/${exported.id}`, (route) =>
    route.fulfill({ status: 200, json: { offer: exported, vat_breakdown: [] } }),
  )
  await page.route('**/api/v1/tenders/cpv-categories', (route) =>
    route.fulfill({ status: 200, json: { categories: [], total_codes: 0, default_select_all: true } }),
  )
  await page.route('**/api/v1/tenders?*', (route) =>
    route.fulfill({ status: 200, json: { tenders: [tender], count: 1, limit: 10, offset: 0 } }),
  )
  await page.route(`**/api/v1/tenders/${TENDER_ID}`, (route) =>
    route.fulfill({
      status: 200,
      json: {
        tender,
        document: { available: false, filename: null, source_format: 'MANUAL' },
      },
    }),
  )
  await page.route('**/api/v1/supplier-quotes?*', (route) =>
    route.fulfill({ status: 200, json: { quotes: [], count: 0, limit: 50, offset: 0 } }),
  )
  await page.route('**/api/v1/email-accounts/messages?*', (route) =>
    route.fulfill({ status: 200, json: { messages: [], count: 0, limit: 50, offset: 0 } }),
  )
  await page.route('**/api/v1/email-accounts/sync-status', (route) =>
    route.fulfill({ status: 200, json: { sync_due_after_seconds: 120, accounts: [] } }),
  )
  await page.route('**/api/v1/email-accounts', (route) =>
    route.fulfill({ status: 200, json: { oauth_configured: true, accounts: [] } }),
  )

  await login(page, { username, password })
  await page.goto('/offers')
  await expect(page.getByRole('heading', { name: 'Offers', level: 1 })).toBeVisible()
  await page
    .getByRole('row')
    .filter({ hasText: 'AN-P9-UNEXPORTED' })
    .getByRole('button', { name: 'View details for AN-P9-UNEXPORTED' })
    .click()
  const unexportedSheet = page.getByRole('dialog', { name: /Offer AN-P9-UNEXPORTED/ })
  await expect(unexportedSheet).toBeVisible()
  await expect(unexportedSheet.getByRole('button', { name: 'Download .x84 bid' })).toHaveCount(0)
  await unexportedSheet.getByRole('button', { name: 'Close' }).click()
  await expect(unexportedSheet).toBeHidden()

  await page
    .getByRole('row')
    .filter({ hasText: 'AN-P9-EXPORTED' })
    .getByRole('button', { name: 'View details for AN-P9-EXPORTED' })
    .click()
  const exportedSheet = page.getByRole('dialog', { name: /Offer AN-P9-EXPORTED/ })
  await expect(exportedSheet).toBeVisible()
  await expect(exportedSheet.getByRole('button', { name: 'Download .x84 bid' })).toBeVisible()
  await exportedSheet.getByRole('button', { name: 'Close' }).click()
  await expect(exportedSheet).toBeHidden()

  await page.goto(`/tenders?tender=${TENDER_ID}`)
  const workspace = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(workspace).toBeVisible()
  const summary = workspace.locator('summary').filter({ hasText: 'AN-P9-UNEXPORTED' })
  await expect(summary).toBeVisible()
  await summary.click()
  await expect(workspace.getByRole('button', { name: 'Download .x84 bid' })).toHaveCount(0)
})
