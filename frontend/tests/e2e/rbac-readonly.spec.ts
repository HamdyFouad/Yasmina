import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

test('sales users get read-only master data, email and private-sector access', async ({ page }) => {
  await login(page, fixtures.sales)

  await page.getByRole('link', { name: 'Suppliers', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Suppliers', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Create supplier' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Import Excel' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^Edit supplier / })).toHaveCount(0)

  await page.getByRole('link', { name: 'Customers', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Customers', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Create customer' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^Edit customer / })).toHaveCount(0)

  await page.getByRole('link', { name: 'Email Accounts', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Connected Email Accounts', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Connect Zoho Mail (EU)' })).toHaveCount(0)

  await page.getByRole('link', { name: 'Private Sector', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Private Sector', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add Source URL' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Import CSV' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Run Private Discovery & Fetch' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Qualify Leads' })).toBeVisible()

  await page.getByRole('link', { name: 'Market Winners', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Market Winners', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Sync Last 5 Years' })).toBeVisible()

  await page.getByRole('link', { name: 'Tenders', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Hide hard blockers', exact: true })).toBeVisible()
  await expect(
    page.getByRole('button', { name: 'Notifications', exact: false }).first(),
  ).toBeVisible()
})

const RBAC_TENDER_ID = '81111111-1111-4111-8111-111111111111'
const RBAC_ITEM_ID = '81111111-1111-4111-8111-111111111112'
const RBAC_ACCOUNT_ID = '82222222-2222-4222-8222-222222222221'
const RBAC_MESSAGE_ID = '83333333-3333-4333-8333-333333333331'

function buildRbacTender() {
  return {
    id: RBAC_TENDER_ID,
    tender_number: 'MAN-P8C-RBAC',
    title: 'P8C RBAC tender',
    description: 'Tender used to verify read-only actions',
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
        id: RBAC_ITEM_ID,
        tender_id: RBAC_TENDER_ID,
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

function buildRbacMessage(overrides: Record<string, unknown> = {}) {
  return {
    id: RBAC_MESSAGE_ID,
    account_id: RBAC_ACCOUNT_ID,
    provider_message_id: 'provider-rbac-1',
    provider_thread_id: 'thread-rbac-1',
    folder_id: 'inbox',
    direction: 'inbound',
    from_email: 'supplier@example.de',
    from_name: 'Supplier GmbH',
    to_emails: ['sales@oneeuro.net'],
    cc_emails: [],
    subject: 'RFQ MAN-P8C-RBAC',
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
    matched_tender_id: RBAC_TENDER_ID,
    matched_tender_number: 'MAN-P8C-RBAC',
    created_at: '2026-03-02T10:15:00Z',
    ...overrides,
  }
}

function buildRbacOffer(status: string) {
  return {
    id: `84444444-4444-4444-8444-44444444444${status.length % 10}`,
    offer_number: `AN-RBAC-${status}`,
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
    status,
    currency: 'EUR',
    lines: [
      {
        id: `85555555-5555-4555-8555-55555555555${status.length % 10}`,
        offer_id: '84444444-4444-4444-8444-444444444441',
        position_number: '1',
        description: 'RBAC item',
        tender_item_id: null,
        supplier_quote_line_id: null,
        quantity: '1.0000',
        unit: 'STUECK',
        cost_unit_price_net: '10.0000',
        margin_rate: '0.1500',
        margin_mode: 'markup',
        discount_rate: '0.0000',
        unit_price_net: '11.5000',
        total_net: '11.50',
        vat_rate: '0.1900',
      },
    ],
    margin_rate: '0.1500',
    total_net: '11.50',
    vat_rate: '0.1900',
    total_vat: '2.19',
    total_gross: '13.69',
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
}

test('approvers do not see write actions on offers, matching or email replies', async ({
  page,
}) => {
  const tender = buildRbacTender()
  const offers = ['DRAFT', 'APPROVED', 'SENT', 'PENDING_APPROVAL'].map(buildRbacOffer)

  await page.route('**/api/v1/offers?*', (route) =>
    route.fulfill({
      status: 200,
      json: { offers, count: offers.length, limit: 25, offset: 0 },
    }),
  )
  await page.route('**/api/v1/tenders/cpv-categories', (route) =>
    route.fulfill({ status: 200, json: { categories: [], total_codes: 0, default_select_all: true } }),
  )
  await page.route('**/api/v1/tenders?*', (route) =>
    route.fulfill({ status: 200, json: { tenders: [tender], count: 1, limit: 10, offset: 0 } }),
  )
  await page.route(`**/api/v1/tenders/${RBAC_TENDER_ID}`, (route) =>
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
    route.fulfill({
      status: 200,
      json: { messages: [buildRbacMessage()], count: 1, limit: 50, offset: 0 },
    }),
  )
  await page.route('**/api/v1/email-accounts/sync-status', (route) =>
    route.fulfill({ status: 200, json: { sync_due_after_seconds: 120, accounts: [] } }),
  )

  await login(page, fixtures.approver)
  await page.goto('/offers')
  await expect(page.getByRole('heading', { name: 'Offers', level: 1 })).toBeVisible()
  for (const name of [
    'Edit Draft',
    'Delete Draft',
    'Send Offer',
    'Mark Won',
    'Mark Lost',
    'Mark Expired',
    'Submit for Approval',
  ]) {
    await expect(page.getByRole('button', { name, exact: true })).toHaveCount(0)
  }

  await page.goto(`/tenders?tender=${RBAC_TENDER_ID}`)
  await expect(page.getByRole('dialog', { name: 'Tender workspace' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Run match', exact: true })).toHaveCount(0)
  await expect(page.getByText('Reply via Zoho Mail')).toHaveCount(0)
})

test('sales outbound thread replies target the recipient instead of our mailbox', async ({
  page,
}) => {
  const tender = buildRbacTender()
  const outbound = buildRbacMessage({
    direction: 'outbound',
    folder_id: 'sent',
    from_email: 'sales@oneeuro.net',
    to_emails: ['supplier@example.de'],
    subject: 'RFQ MAN-P8C-RBAC outbound',
  })
  let sentBody: Record<string, unknown> | null = null

  await page.route('**/api/v1/tenders/cpv-categories', (route) =>
    route.fulfill({ status: 200, json: { categories: [], total_codes: 0, default_select_all: true } }),
  )
  await page.route('**/api/v1/tenders?*', (route) =>
    route.fulfill({ status: 200, json: { tenders: [tender], count: 1, limit: 10, offset: 0 } }),
  )
  await page.route(`**/api/v1/tenders/${RBAC_TENDER_ID}`, (route) =>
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
    route.fulfill({
      status: 200,
      json: { messages: [outbound], count: 1, limit: 50, offset: 0 },
    }),
  )
  await page.route('**/api/v1/email-accounts/sync-status', (route) =>
    route.fulfill({ status: 200, json: { sync_due_after_seconds: 120, accounts: [] } }),
  )
  await page.route(`**/api/v1/email-accounts/${RBAC_ACCOUNT_ID}/send`, async (route) => {
    sentBody = route.request().postDataJSON() as Record<string, unknown>
    await route.fulfill({
      status: 200,
      json: { status: 'sent', message: outbound },
    })
  })

  await login(page, fixtures.sales)
  await page.goto(`/tenders?tender=${RBAC_TENDER_ID}`)
  await expect(page.getByRole('dialog', { name: 'Tender workspace' })).toBeVisible()
  await page.getByText('Reply via Zoho Mail', { exact: true }).click()
  const replyTo = page.getByLabel('To', { exact: true })
  await expect(replyTo).toHaveValue('supplier@example.de')
  await page.getByLabel('Message', { exact: true }).fill('Thank you for the offer.')
  await page.getByRole('button', { name: 'Send reply', exact: true }).click()
  await expect.poll(() => sentBody).not.toBeNull()
  expect((sentBody as unknown as { to_emails: string[] }).to_emails).toEqual([
    'supplier@example.de',
  ])
})

test('approvers get read-only actions on master data, email, private sector and market', async ({
  page,
}) => {
  await login(page, fixtures.approver)

  await page.getByRole('link', { name: 'Suppliers', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Suppliers', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Create supplier' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^Edit supplier / })).toHaveCount(0)

  await page.getByRole('link', { name: 'Email Accounts', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Connected Email Accounts', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Connect Zoho Mail (EU)' })).toHaveCount(0)

  await page.getByRole('link', { name: 'Private Sector', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Private Sector', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add Source URL' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Import CSV' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Run Private Discovery & Fetch' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Qualify Leads' })).toHaveCount(0)

  await page.getByRole('link', { name: 'Market Winners', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Market Winners', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Sync Last 5 Years' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Promote', exact: true })).toHaveCount(0)

  await expect(
    page.getByRole('button', { name: 'Notifications', exact: false }).first(),
  ).toBeVisible()
})
