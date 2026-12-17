import { expect, test, type Route } from '@playwright/test'

import { fixtures, login } from './fixtures'

const TENDER_ID = '91111111-1111-4111-8111-111111111111'
const ITEM_ID = '91111111-1111-4111-8111-111111111112'
const BEYOND_PO_ID = '92222222-2222-4222-8222-222222222221'
const BEYOND_INVOICE_ID = '93333333-3333-4333-8333-333333333331'
const PARTIAL_PO_ID = '94444444-4444-4444-8444-444444444441'
const PARTIAL_LINE_1 = '94444444-4444-4444-8444-444444444442'
const PARTIAL_LINE_2 = '94444444-4444-4444-8444-444444444443'
const EMAIL_ACCOUNT_ID = '95555555-5555-4555-8555-555555555551'
const UNLINKED_1 = '96666666-6666-4666-8666-666666666661'
const UNLINKED_2 = '96666666-6666-4666-8666-666666666662'

function buildProfile(overrides: Record<string, unknown> = {}) {
  return {
    id: '91111111-1111-4111-8111-111111111110',
    version: 3,
    company_stage: 'growing',
    years_in_operation: 3,
    annual_revenue_eur: '1500000.00',
    max_contract_value_eur: '750000.00',
    has_public_sector_references: true,
    reference_count: 3,
    max_single_reference_eur: null,
    certifications: ['ISO 9001'],
    target_regions: ['DE'],
    core_product_categories: [],
    can_use_subcontractors_or_consortium: true,
    capability_notes: null,
    updated_at: '2026-01-02T09:00:00Z',
    updated_by: fixtures.admin.username,
    ...overrides,
  }
}

function buildTender() {
  return {
    id: TENDER_ID,
    tender_number: 'MAN-P8C-0001',
    title: 'P8C Deep-link tender',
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

function buildPo(
  id: string,
  poNumber: string,
  overrides: Record<string, unknown> = {},
) {
  return {
    id,
    po_number: poNumber,
    supplier_id: '95555555-5555-4555-8555-555555555559',
    supplier_name: 'Hygiene Gross GmbH',
    supplier_contact_email: 'sales@hygiene.example',
    tender_id: null,
    supplier_quote_id: null,
    customer_offer_id: null,
    status: 'DRAFT',
    currency: 'EUR',
    order_date: '2026-03-01',
    expected_delivery_date: '2026-03-10',
    sent_at: null,
    confirmed_at: null,
    delivered_at: null,
    cancelled_at: null,
    total_net: '200.00',
    notes: null,
    requested_by: fixtures.admin.username,
    lines: [
      {
        id: '97777777-7777-4777-8777-777777777771',
        purchase_order_id: id,
        supplier_quote_line_id: '97777777-7777-4777-8777-777777777772',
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
    ...overrides,
  }
}

function buildSupplierInvoice(
  id: string,
  invoiceNumber: string,
  po: ReturnType<typeof buildPo>,
) {
  return {
    id,
    purchase_order_id: po.id,
    po_number: po.po_number,
    supplier_id: po.supplier_id,
    supplier_name: po.supplier_name,
    invoice_number: invoiceNumber,
    invoice_date: '2026-03-02',
    delivery_date: '2026-03-09',
    due_date: '2026-03-16',
    currency: 'EUR',
    total_net: '200.00',
    total_vat: '38.00',
    total_gross: '238.00',
    status: 'MATCHED',
    exception_codes: [],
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

function buildMessage(
  id: string,
  input: {
    subject: string
    direction?: 'inbound' | 'outbound'
    accountId?: string | null
    from?: string
    to?: string[]
    matchedTenderId?: string | null
  },
) {
  return {
    id,
    account_id: input.accountId === undefined ? EMAIL_ACCOUNT_ID : input.accountId,
    provider_message_id: `provider-${id}`,
    provider_thread_id: 'thread-1',
    folder_id: input.direction === 'outbound' ? 'sent' : 'inbox',
    direction: input.direction ?? 'inbound',
    from_email: input.from ?? 'supplier@example.de',
    from_name: 'Supplier GmbH',
    to_emails: input.to ?? ['sales@oneeuro.net'],
    cc_emails: [],
    subject: input.subject,
    snippet: 'Message preview',
    body_text: 'Message body',
    received_at: '2026-03-02T10:15:00Z',
    is_unread: false,
    has_attachments: false,
    parsed_quote: null,
    quote_parse_status: null,
    draft_offer_id: null,
    draft_offer_number: null,
    draft_offer_status: null,
    matched_supplier_id: null,
    matched_supplier_name: null,
    matched_tender_id:
      input.matchedTenderId === undefined ? TENDER_ID : input.matchedTenderId,
    matched_tender_number: 'MAN-P8C-0001',
    created_at: '2026-03-02T10:15:00Z',
  }
}

test('company profile edits reference_count and unchecks references without stale state', async ({
  page,
}) => {
  let savedBody: Record<string, unknown> | null = null
  let profile = buildProfile()

  await page.route('**/api/v1/company-profile', async (route: Route) => {
    if (route.request().method() === 'PUT') {
      savedBody = route.request().postDataJSON() as Record<string, unknown>
      profile = buildProfile({
        version: 4,
        has_public_sector_references: savedBody['has_public_sector_references'],
        reference_count: savedBody['reference_count'],
      })
      await route.fulfill({
        status: 200,
        json: { profile, invalidated_qualifications: true },
      })
      return
    }
    await route.fulfill({
      status: 200,
      json: { profile, supplier_category_counts: {} },
    })
  })
  await page.route('**/api/v1/tenders/cpv-categories', (route) =>
    route.fulfill({ status: 200, json: { categories: [], total_codes: 0, default_select_all: true } }),
  )

  await login(page, fixtures.admin)
  await page.goto('/company-profile')
  await expect(page.getByRole('heading', { name: 'Bid fit profile', level: 1 })).toBeVisible()

  const references = page.getByLabel('References available')
  const count = page.getByLabel('Reference count')
  await expect(references).toBeChecked()
  await expect(count).toHaveValue('3')

  await count.fill('7')
  await expect(count).toHaveValue('7')
  await expect(references).toBeChecked()

  await references.uncheck()
  await expect(references).not.toBeChecked()
  await expect(count).toHaveValue('0')

  await page.getByRole('button', { name: 'Save profile', exact: true }).click()
  await expect.poll(() => savedBody).not.toBeNull()
  expect(savedBody?.['has_public_sector_references']).toBe(false)
  expect(savedBody?.['reference_count']).toBe(0)
  await expect(page.getByRole('status').filter({ hasText: 'Profile v4 saved' })).toBeVisible()
})

test('deep-linked tender closes cleanly behind opened dialogs and clears the query param', async ({
  page,
}) => {
  const tender = buildTender()
  await page.route('**/api/v1/tenders/cpv-categories', (route) =>
    route.fulfill({ status: 200, json: { categories: [], total_codes: 0, default_select_all: true } }),
  )
  await page.route('**/api/v1/tenders?*', (route) =>
    route.fulfill({
      status: 200,
      json: { tenders: [tender], count: 1, limit: 10, offset: 0 },
    }),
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
  await page.route('**/api/v1/offers?*', (route) =>
    route.fulfill({ status: 200, json: { offers: [], count: 0, limit: 200, offset: 0 } }),
  )
  await page.route('**/api/v1/supplier-quotes?*', (route) =>
    route.fulfill({ status: 200, json: { quotes: [], count: 0, limit: 50, offset: 0 } }),
  )
  await page.route('**/api/v1/email-accounts/messages?*', (route) =>
    route.fulfill({ status: 200, json: { messages: [], count: 0, limit: 100, offset: 0 } }),
  )

  await login(page, fixtures.admin)
  await page.goto(`/tenders?tender=${TENDER_ID}`)
  await expect(page.getByRole('dialog', { name: 'Tender workspace' })).toBeVisible()
  await page.getByRole('button', { name: 'Create offer', exact: true }).click()
  await expect(page).not.toHaveURL(/tender=/)
  await expect(page.getByRole('dialog', { name: /Create offer for MAN-P8C-0001/ })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: /Create offer for/ })).toBeHidden()

  await page.goto(`/tenders?tender=${TENDER_ID}`)
  await expect(page.getByRole('dialog', { name: 'Tender workspace' })).toBeVisible()
  await page.getByRole('button', { name: 'Add supplier quote', exact: true }).click()
  await expect(page).not.toHaveURL(/tender=/)
  await expect(page.getByRole('dialog', { name: 'Add supplier quote' })).toBeVisible()
})

test('procurement loads deep-linked PO and supplier invoice beyond page 20', async ({
  page,
}) => {
  const otherOrders = Array.from({ length: 20 }, (_, index) =>
    buildPo(
      `99999999-9999-4999-8999-9999999999${String(index).padStart(2, '0')}`,
      `PO-OTHER-${String(index + 1).padStart(2, '0')}`,
    ),
  )
  const targetOrder = buildPo(BEYOND_PO_ID, 'PO-BEYOND-20', { status: 'SENT' })
  const otherInvoices = Array.from({ length: 20 }, (_, index) =>
    buildSupplierInvoice(
      `88888888-8888-4888-8888-8888888888${String(index).padStart(2, '0')}`,
      `SUP-OTHER-${String(index + 1).padStart(2, '0')}`,
      otherOrders[index],
    ),
  )
  const targetInvoice = buildSupplierInvoice(
    BEYOND_INVOICE_ID,
    'SUP-BEYOND-20',
    targetOrder,
  )
  const individualOrderCalls: string[] = []
  const individualInvoiceCalls: string[] = []

  await page.route('**/api/v1/procurement/**', async (route: Route) => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/health')) {
      await route.fulfill({ status: 200, json: { purchase_orders: 21, exceptions: 0 } })
      return
    }
    if (path.endsWith('/margins')) {
      await route.fulfill({ status: 200, json: { margins: [], count: 0, limit: 50, offset: 0 } })
      return
    }
    if (path.endsWith('/purchase-orders')) {
      await route.fulfill({
        status: 200,
        json: { purchase_orders: otherOrders, count: 21, limit: 20, offset: 0 },
      })
      return
    }
    if (path.endsWith(`/purchase-orders/${BEYOND_PO_ID}`)) {
      individualOrderCalls.push(path)
      await route.fulfill({ status: 200, json: { purchase_order: targetOrder } })
      return
    }
    if (path.endsWith('/supplier-invoices')) {
      const url = new URL(route.request().url())
      if (url.searchParams.get('exception_only') === 'true') {
        await route.fulfill({
          status: 200,
          json: { supplier_invoices: [], count: 0, limit: 10, offset: 0 },
        })
      } else {
        await route.fulfill({
          status: 200,
          json: { supplier_invoices: otherInvoices, count: 21, limit: 20, offset: 0 },
        })
      }
      return
    }
    if (path.endsWith(`/supplier-invoices/${BEYOND_INVOICE_ID}`)) {
      individualInvoiceCalls.push(path)
      await route.fulfill({ status: 200, json: { supplier_invoice: targetInvoice } })
      return
    }
    await route.fulfill({ status: 404, json: { detail: `unmocked ${path}` } })
  })

  await login(page, fixtures.admin)
  await page.goto(`/procurement?po=${BEYOND_PO_ID}`)
  const pinnedPo = page.locator(`#purchase-order-${BEYOND_PO_ID}`)
  await expect(pinnedPo).toBeVisible()
  await expect(pinnedPo).toHaveAttribute('data-highlighted', 'true')
  await expect(pinnedPo).toContainText('PO-BEYOND-20')
  expect(individualOrderCalls).toEqual([
    `/api/v1/procurement/purchase-orders/${BEYOND_PO_ID}`,
  ])

  await page.goto(`/procurement?supplier_invoice=${BEYOND_INVOICE_ID}`)
  const pinnedInvoice = page.locator(`#supplier-invoice-${BEYOND_INVOICE_ID}`)
  await expect(pinnedInvoice).toBeVisible()
  await expect(pinnedInvoice).toHaveAttribute('data-highlighted', 'true')
  await expect(pinnedInvoice).toContainText('SUP-BEYOND-20')
  expect(individualInvoiceCalls).toEqual([
    `/api/v1/procurement/supplier-invoices/${BEYOND_INVOICE_ID}`,
  ])
})

test('supplier invoice dialog accepts post-delivery billing and omits unreceived lines', async ({
  page,
}) => {
  const partialOrder = buildPo(PARTIAL_PO_ID, 'PO-PARTIAL-0001', {
    status: 'PARTIALLY_DELIVERED',
    lines: [
      {
        id: PARTIAL_LINE_1,
        purchase_order_id: PARTIAL_PO_ID,
        supplier_quote_line_id: '94444444-4444-4444-8444-444444444444',
        line_number: 1,
        description: 'Received item',
        tender_item_id: null,
        quantity: '10.0000',
        unit: 'KARTON',
        unit_price_net: '20.0000',
        total_net: '200.00',
        received_quantity: '2.0000',
      },
      {
        id: PARTIAL_LINE_2,
        purchase_order_id: PARTIAL_PO_ID,
        supplier_quote_line_id: '94444444-4444-4444-8444-444444444445',
        line_number: 2,
        description: 'Unreceived item',
        tender_item_id: null,
        quantity: '5.0000',
        unit: 'KARTON',
        unit_price_net: '10.0000',
        total_net: '50.00',
        received_quantity: '0.0000',
      },
    ],
  })
  let createdBody: Record<string, unknown> | null = null
  const createdInvoice = buildSupplierInvoice(
    '94444444-4444-4444-8444-444444444446',
    'SUP-PARTIAL-1',
    partialOrder,
  )

  await page.route('**/api/v1/procurement/**', async (route: Route) => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/health')) {
      await route.fulfill({ status: 200, json: { purchase_orders: 1, exceptions: 0 } })
      return
    }
    if (path.endsWith('/margins')) {
      await route.fulfill({ status: 200, json: { margins: [], count: 0, limit: 50, offset: 0 } })
      return
    }
    if (path.endsWith('/purchase-orders')) {
      await route.fulfill({
        status: 200,
        json: { purchase_orders: [partialOrder], count: 1, limit: 20, offset: 0 },
      })
      return
    }
    if (path.endsWith('/supplier-invoices') && route.request().method() === 'GET') {
      const url = new URL(route.request().url())
      await route.fulfill({
        status: 200,
        json: {
          supplier_invoices: [],
          count: 0,
          limit: url.searchParams.get('exception_only') === 'true' ? 10 : 20,
          offset: 0,
        },
      })
      return
    }
    if (path.endsWith('/supplier-invoices') && route.request().method() === 'POST') {
      createdBody = route.request().postDataJSON() as Record<string, unknown>
      await route.fulfill({ status: 201, json: { supplier_invoice: createdInvoice } })
      return
    }
    await route.fulfill({ status: 404, json: { detail: `unmocked ${path}` } })
  })

  await login(page, fixtures.admin)
  await page.goto('/procurement')
  await page
    .getByRole('button', { name: 'Record supplier invoice for PO-PARTIAL-0001', exact: true })
    .click()
  const dialog = page.getByRole('dialog', { name: 'Record supplier invoice' })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByText('Unreceived item', { exact: true })).toHaveCount(0)
  await dialog.getByLabel('Invoice number').fill('SUP-PARTIAL-1')
  await dialog.getByLabel('Invoice date').fill('2026-03-10')
  await dialog.getByLabel('Delivery date').fill('2026-03-05')
  await expect(dialog.getByText(/Delivery date must not precede/)).toHaveCount(0)
  await dialog.getByRole('button', { name: 'Record and match invoice', exact: true }).click()
  await expect.poll(() => createdBody).not.toBeNull()
  const body = createdBody as {
    invoice_date: string
    delivery_date: string
    lines: { purchase_order_line_id: string; quantity: string }[]
  }
  expect(body.invoice_date).toBe('2026-03-10')
  expect(body.delivery_date).toBe('2026-03-05')
  expect(body.lines).toEqual([
    {
      purchase_order_line_id: PARTIAL_LINE_1,
      quantity: '2.0000',
      unit_price_net: '20.0000',
    },
  ])
})

test('invoice dialogs disable issuance when the seller profile is incomplete', async ({
  page,
}) => {
  const approvedOffer = {
    id: '98888888-8888-4888-8888-888888888881',
    offer_number: 'AN-P8C-APPROVED',
    version: 1,
    parent_offer_id: null,
    customer_name: 'Stadt Muster',
    customer_contact_email: 'einkauf@example.com',
    customer_reference: null,
    tender_id: null,
    supplier_id: null,
    supplier_name: null,
    supplier_email: null,
    source_email_id: null,
    source_email_subject: null,
    status: 'APPROVED',
    currency: 'EUR',
    lines: [],
    margin_rate: '0.1500',
    total_net: '100.00',
    vat_rate: '0.1900',
    total_vat: '19.00',
    total_gross: '119.00',
    valid_until: '2026-12-31',
    payment_terms: null,
    delivery_terms: null,
    ed25519_approval_signature: 'a'.repeat(128),
    approval_payload_hash: 'b'.repeat(64),
    approved_by: fixtures.approver.username,
    approved_at: '2026-03-01T09:00:00Z',
    self_approved: false,
    rejection_reason: null,
    rejected_by: null,
    rejected_at: null,
    owner: fixtures.sales.username,
    erpnext_quotation_name: null,
    invoice_artifacts: {},
    gaeb_export_path: null,
    notes: null,
    created_at: '2026-01-02T09:00:00Z',
    updated_at: '2026-01-02T09:00:00Z',
    active_invoice_id: null,
    active_invoice_number: null,
    active_invoice_status: null,
  }
  await page.route('**/api/v1/offers?*', (route) =>
    route.fulfill({
      status: 200,
      json: { offers: [approvedOffer], count: 1, limit: 25, offset: 0 },
    }),
  )
  await page.route('**/api/v1/invoices/seller-profile', (route) =>
    route.fulfill({
      status: 200,
      json: {
        complete: false,
        missing_fields: ['COMPANY_STREET'],
        required_fields: [
          'COMPANY_NAME',
          'COMPANY_STREET',
          'COMPANY_POSTAL_CODE',
          'COMPANY_CITY',
        ],
        company_name: 'Yasmina GmbH',
        street: '',
        postal_code: '10115',
        city: 'Berlin',
        country_code: 'DE',
        email: null,
        phone: null,
        vat_id: 'DE123456789',
        message: 'Official invoice generation is blocked',
      },
    }),
  )
  await page.route('**/api/v1/customers?*', (route) =>
    route.fulfill({ status: 200, json: { customers: [], count: 0, limit: 200, offset: 0 } }),
  )
  await page.route('**/api/v1/invoices?*', (route) =>
    route.fulfill({ status: 200, json: { invoices: [], count: 0, limit: 10, offset: 0 } }),
  )
  await page.route('**/api/v1/invoices', (route) => {
    if (route.request().method() === 'GET') {
      return route.fulfill({ status: 200, json: { invoices: [], count: 0, limit: 10, offset: 0 } })
    }
    return route.fallback()
  })

  await login(page, fixtures.admin)
  await page.goto('/offers')
  await page.getByRole('button', { name: 'Generate e-invoice for AN-P8C-APPROVED' }).click()
  const generateDialog = page.getByRole('dialog', { name: 'Generate e-invoice' })
  await expect(generateDialog).toBeVisible()
  await expect(generateDialog.getByRole('button', { name: 'Issue invoice' })).toBeDisabled()
  await generateDialog.getByRole('button', { name: 'Cancel' }).click()

  await page.goto('/invoices')
  await page.getByRole('button', { name: 'New Standalone Invoice' }).click()
  const standaloneDialog = page.getByRole('dialog', { name: 'Create standalone invoice' })
  await expect(standaloneDialog).toBeVisible()
  await expect(
    standaloneDialog.getByRole('button', { name: 'Issue standalone invoice' }),
  ).toBeDisabled()
})

test('email accounts supports Unlinked filter, pagination and notification invalidation', async ({
  page,
}) => {
  const messageRequests: URL[] = []
  let notificationRequests = 0
  const unlinked1 = buildMessage(UNLINKED_1, {
    subject: 'Unlinked page one',
    accountId: null,
    matchedTenderId: null,
  })
  const unlinked2 = buildMessage(UNLINKED_2, {
    subject: 'Unlinked page two',
    accountId: null,
    matchedTenderId: null,
  })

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
        accounts: [
          {
            id: EMAIL_ACCOUNT_ID,
            provider: 'zoho_mail',
            region_domain: 'eu',
            email_address: 'sales@oneeuro.net',
            display_name: 'Sales',
            provider_account_id: '42',
            scopes: ['ZohoMail.accounts.READ', 'ZohoMail.messages.ALL'],
            token_expires_at: '2099-01-01T00:00:00Z',
            sync_cursor: null,
            status: 'active',
            last_error: null,
            last_synced_at: '2026-11-28T10:00:00Z',
            is_default_sender: true,
            connected_by: fixtures.admin.username,
            created_at: '2026-11-28T09:00:00Z',
            updated_at: '2026-11-28T10:00:00Z',
            message_count: 101,
          },
        ],
      },
    }),
  )
  await page.route('**/api/v1/email-accounts/sync-status', (route) =>
    route.fulfill({ status: 200, json: { sync_due_after_seconds: 120, accounts: [] } }),
  )
  await page.route('**/api/v1/email-accounts/messages?*', async (route: Route) => {
    const url = new URL(route.request().url())
    messageRequests.push(url)
    const offset = Number(url.searchParams.get('offset') ?? '0')
    await route.fulfill({
      status: 200,
      json: {
        messages: offset >= 100 ? [unlinked2] : [unlinked1],
        count: 101,
        limit: 100,
        offset,
      },
    })
  })
  await page.route(`**/api/v1/email-accounts/${EMAIL_ACCOUNT_ID}/sync`, (route) =>
    route.fulfill({
      status: 200,
      json: {
        account_id: EMAIL_ACCOUNT_ID,
        fetched: 1,
        stored: 1,
        supplier_linked: 0,
        tender_linked: 0,
        last_received_at: '2026-11-28T10:00:00Z',
      },
    }),
  )
  await page.route('**/api/v1/ops/notifications', async (route: Route) => {
    notificationRequests += 1
    await route.fulfill({ status: 200, json: { alerts: [], count: 0, total_count: 0 } })
  })

  await login(page, fixtures.admin)
  await page.goto('/email-accounts')
  await expect(page.getByRole('heading', { name: 'Connected Email Accounts' })).toBeVisible()
  await page.getByRole('radio', { name: 'Unlinked', exact: true }).check({ force: true })
  await expect
    .poll(() => {
      const last = messageRequests.at(-1)
      return last === null || last === undefined
        ? null
        : [
            last.searchParams.get('unlinked'),
            last.searchParams.get('direction'),
            last.searchParams.get('offset'),
          ]
    })
    .toEqual(['true', 'inbound', '0'])
  await expect(page.getByText('Unlinked page one', { exact: true })).toBeVisible()

  await page.getByRole('button', { name: 'Next page for email messages' }).click()
  await expect
    .poll(() => messageRequests.at(-1)?.searchParams.get('offset'))
    .toBe('100')
  await expect(page.getByText('Unlinked page two', { exact: true })).toBeVisible()

  const beforeSyncNotifications = notificationRequests
  await page.getByRole('button', { name: 'Sync now', exact: true }).click()
  await expect.poll(() => notificationRequests).toBeGreaterThan(beforeSyncNotifications)
})
