import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

const ACCOUNT_ID = '44444444-4444-4444-8444-444444444444'
const MESSAGE_ID = '55555555-5555-4555-8555-555555555556'
const TENDER_ID = '66666666-6666-4666-8666-666666666667'
const ITEM_ID = '66666666-6666-4666-8666-666666666668'
const QUOTE_ID = '77777777-7777-4777-8777-777777777779'
const SUPPLIER_ID = '88888888-8888-4888-8888-888888888880'

const account = {
  id: ACCOUNT_ID,
  provider: 'zoho_mail',
  region_domain: 'eu',
  email_address: 'sales@oneeuro.net',
  display_name: 'Sales',
  provider_account_id: '42',
  scopes: ['ZohoMail.accounts.READ', 'ZohoMail.messages.ALL'],
  token_expires_at: '2099-01-01T00:00:00Z',
  sync_cursor: '2026-12-14T10:15:00Z',
  status: 'active',
  last_error: null,
  last_synced_at: '2026-12-14T10:16:00Z',
  is_default_sender: true,
  connected_by: fixtures.admin.username,
  created_at: '2026-12-14T09:00:00Z',
  updated_at: '2026-12-14T10:16:00Z',
  message_count: 1,
}

const parsedQuote = {
  line_items: [
    {
      position_number: '1',
      description: 'Nitrilhandschuhe blau Größe M',
      quantity: '100',
      unit: 'Karton',
      unit_price_net: '21.00',
      total_net: '2100.00',
      minimum_order_quantity: '5 Kartons',
      pack_size: 100,
      lead_time_text: '5 Werktage',
      source: 'email_body',
    },
  ],
  quote_reference: 'Q-LINK-1',
  total_amount_net: '2100.00',
  lead_time_days: 5,
  lead_time_text: '5 Werktage',
  minimum_order_quantity: '5 Kartons',
  payment_terms: '14 Tage netto',
  quotation_validity: '31.12.2026',
  incoterms: 'DDP',
  currency: 'EUR',
  confidence: 0.91,
  source_evidence: ['email_body: 1 | Nitrilhandschuhe blau Größe M | 100 | Karton | 21,00'],
}

function buildTender() {
  return {
    id: TENDER_ID,
    tender_number: 'MAN-LINK-1',
    title: 'Email link and RFQ transport tender',
    description: 'Tender used to verify email linking and RFQ channel selection',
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
        short_text: 'Nitrilhandschuhe blau Größe M',
        long_text: null,
        quantity: '100.0000',
        unit: 'KARTON',
        glove_size: 'M',
        material: 'NITRILE',
        color: 'BLUE',
        thickness_mm: null,
        dimensions: null,
        pack_size: null,
        packs_per_carton: null,
        packaging_description: null,
        delivery_location: null,
        requested_delivery_date: null,
        cpv_code: '18143000',
        is_alternative_allowed: false,
        notes: null,
        source_reference: null,
        attributes: {},
      },
    ],
    metadata: { source_portal: 'MANUAL', bundesland: 'Niedersachsen' },
    created_at: '2026-12-12T10:00:00Z',
    updated_at: '2026-12-12T10:00:00Z',
    document_access_status: 'not_checked',
    document_access_reason: null,
    document_count: 0,
    documents: [],
    qualification: null,
  }
}

test('links an unlinked inbound supplier reply to a tender and parses the quote', async ({
  page,
}) => {
  const tender = buildTender()
  let linked = false
  let linkBody: Record<string, unknown> | null = null

  const baseMessage = {
    id: MESSAGE_ID,
    account_id: ACCOUNT_ID,
    provider_message_id: 'zoho-link-1',
    provider_thread_id: 'zoho-thread-link-1',
    folder_id: 'inbox',
    direction: 'inbound',
    from_email: 'angebote@lieferant.de',
    from_name: 'Lieferant GmbH',
    to_emails: ['sales@oneeuro.net'],
    cc_emails: [],
    subject: 'Angebot Nitrilhandschuhe',
    snippet: 'Anbei unser Angebot für Nitrilhandschuhe.',
    body_text: 'Anbei unser Angebot für Nitrilhandschuhe.',
    received_at: '2026-12-14T10:15:00Z',
    is_unread: false,
    has_attachments: false,
    attachments: [],
    parsed_quote: null,
    quote_parse_status: null,
    draft_offer_id: null,
    draft_offer_number: null,
    draft_offer_status: null,
    supplier_quote_id: null,
    supplier_quote_reference: null,
    supplier_quote_status: null,
    matched_supplier_id: SUPPLIER_ID,
    matched_supplier_name: 'Lieferant GmbH',
    matched_tender_id: null,
    matched_tender_number: null,
    created_at: '2026-12-14T10:15:00Z',
  }

  await page.route('**/api/v1/email-accounts', async (route) => {
    await route.fulfill({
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
    })
  })
  await page.route('**/api/v1/email-accounts/sync-status', async (route) => {
    await route.fulfill({ status: 200, json: { sync_due_after_seconds: 120, accounts: [] } })
  })
  await page.route('**/api/v1/email-accounts/messages?*', async (route) => {
    const message = linked
      ? {
          ...baseMessage,
          matched_tender_id: TENDER_ID,
          matched_tender_number: tender.tender_number,
          parsed_quote: parsedQuote,
          quote_parse_status: 'extracted',
          supplier_quote_id: QUOTE_ID,
          supplier_quote_reference: 'Q-LINK-1',
          supplier_quote_status: 'RECEIVED',
        }
      : baseMessage
    await route.fulfill({
      status: 200,
      json: { messages: [message], count: 1, limit: 100, offset: 0 },
    })
  })
  await page.route(`**/api/v1/email-accounts/messages/${MESSAGE_ID}/link`, async (route) => {
    linkBody = route.request().postDataJSON() as Record<string, unknown>
    linked = true
    await route.fulfill({
      status: 200,
      json: {
        status: 'extracted',
        supplier_quote_created: true,
        supplier_quote_id: QUOTE_ID,
        draft_offer_created: false,
        tender_id: TENDER_ID,
        message: {
          ...baseMessage,
          matched_tender_id: TENDER_ID,
          matched_tender_number: tender.tender_number,
          parsed_quote: parsedQuote,
          quote_parse_status: 'extracted',
          supplier_quote_id: QUOTE_ID,
          supplier_quote_reference: 'Q-LINK-1',
          supplier_quote_status: 'RECEIVED',
        },
      },
    })
  })
  await page.route('**/api/v1/tenders?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: { tenders: [tender], count: 1, limit: 50, offset: 0 },
    })
  })

  await login(page, fixtures.admin)
  await page.goto('/email-accounts')

  await expect(page.getByText('Unlinked supplier reply')).toBeVisible()
  await page.getByRole('button', { name: 'Link email to tender' }).click()
  const linkDialog = page.getByRole('dialog', { name: 'Link email to tender' })
  await expect(linkDialog).toBeVisible()
  await linkDialog.getByRole('combobox', { name: 'Tender' }).click()
  await page.getByRole('option', { name: /MAN-LINK-1/ }).click()
  await linkDialog.getByRole('button', { name: 'Link and parse quote' }).click()

  await expect.poll(() => linkBody).not.toBeNull()
  expect(linkBody).toMatchObject({ tender_id: TENDER_ID })
  await expect(page.getByText('Extracted supplier quote')).toBeVisible()
  const viewQuote = page.getByRole('link', { name: 'View Supplier Quote on Tender' })
  await expect(viewQuote).toBeVisible()
  await expect(viewQuote).toHaveAttribute('href', `/tenders?tender=${TENDER_ID}`)
})

test('selects the RFQ dispatch transport per dispatch and sends it in the request', async ({
  page,
}) => {
  const tender = buildTender()
  let dispatchBody: Record<string, unknown> | null = null
  let dispatchKey: string | null = null

  await page.route('**/api/v1/tenders/cpv-categories', async (route) => {
    await route.fulfill({
      status: 200,
      json: { categories: [], total_codes: 0, default_select_all: true },
    })
  })
  await page.route('**/api/v1/tenders?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: { tenders: [tender], count: 1, limit: 10, offset: 0 },
    })
  })
  await page.route(`**/api/v1/tenders/${TENDER_ID}`, async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        tender,
        document: { available: false, filename: null, source_format: 'MANUAL' },
      },
    })
  })
  await page.route('**/api/v1/supplier-quotes?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: { quotes: [], count: 0, limit: 50, offset: 0 },
    })
  })
  await page.route('**/api/v1/offers?*', async (route) => {
    await route.fulfill({ status: 200, json: { offers: [], count: 0, limit: 200, offset: 0 } })
  })
  await page.route('**/api/v1/email-accounts/messages?*', async (route) => {
    await route.fulfill({ status: 200, json: { messages: [], count: 0, limit: 100, offset: 0 } })
  })
  await page.route('**/api/v1/suppliers/facets', async (route) => {
    await route.fulfill({ status: 200, json: { countries: [], categories: [] } })
  })
  await page.route('**/api/v1/suppliers?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: { suppliers: [], count: 0, limit: 200, offset: 0 },
    })
  })
  await page.route('**/api/v1/integrations/rfq/dispatch', async (route) => {
    dispatchBody = route.request().postDataJSON() as Record<string, unknown>
    dispatchKey = route.request().headers()['idempotency-key'] ?? null
    await route.fulfill({
      status: 200,
      json: {
        status: 'dispatched',
        dispatch_status: 'SENT',
        transport: 'smtp',
        event_id: 'evt-smtp-1',
        idempotency_key: dispatchKey,
        recipient_count: 1,
        recipients: ['einkauf@lieferant.de'],
        email_message_ids: ['smtp-message-1'],
        replayed: false,
      },
    })
  })

  await login(page, fixtures.sales)
  await page.goto(`/tenders?tender=${TENDER_ID}`)
  const sheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(sheet).toBeVisible()
  await sheet.getByRole('button', { name: 'Dispatch RFQ' }).click()
  const dialog = page.getByRole('dialog', { name: 'Dispatch RFQ for MAN-LINK-1' })
  await expect(dialog).toBeVisible()

  await dialog.getByRole('textbox', { name: 'Name', exact: true }).fill('Lieferant GmbH')
  await dialog
    .getByRole('textbox', { name: 'E-mail', exact: true })
    .fill('einkauf@lieferant.de')
  await dialog.getByRole('combobox', { name: 'Delivery channel' }).click()
  await page.getByRole('option', { name: 'SMTP e-mail' }).click()
  await dialog.getByRole('button', { name: 'Dispatch RFQ' }).click()

  await expect.poll(() => dispatchBody).not.toBeNull()
  expect(dispatchBody).toMatchObject({
    tender_id: TENDER_ID,
    transport: 'smtp',
    suppliers: [{ name: 'Lieferant GmbH', email: 'einkauf@lieferant.de' }],
  })
  expect(dispatchKey).toContain(`rfq-${TENDER_ID.slice(0, 8)}-`)
  await expect(dialog.getByText('RFQ e-mails sent', { exact: true })).toBeVisible()
})
