import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

const ACCOUNT_ID = '44444444-4444-4444-8444-444444444444'
const MESSAGE_ID = '55555555-5555-4555-8555-555555555555'
const TENDER_ID = '66666666-6666-4666-8666-666666666666'
const ITEM_ID = '66666666-6666-4666-8666-666666666661'
const QUOTE_ID = '77777777-7777-4777-8777-777777777777'
const QUOTE_LINE_ID = '77777777-7777-4777-8777-777777777771'
const SUPPLIER_ID = '88888888-8888-4888-8888-888888888888'

const parsedQuote = {
  line_items: [
    {
      position_number: '1',
      description: 'Toilettenpapier 3-lagig',
      quantity: '10',
      unit: 'Karton',
      unit_price_net: '25.60',
      total_net: '256.00',
      minimum_order_quantity: '5 Kartons',
      lead_time_text: '5–7 Werktage',
      source: 'PDF attachment: angebot-1778283.pdf',
    },
  ],
  quote_reference: 'Q-4711',
  total_amount_net: '256.00',
  lead_time_days: 7,
  lead_time_text: '5–7 Werktage',
  minimum_order_quantity: '5 Kartons',
  payment_terms: '14 Tage netto',
  quotation_validity: '14.12.2026',
  currency: 'EUR',
  confidence: 0.9,
  source_evidence: [
    'PDF attachment: angebot-1778283.pdf: 1 | Toilettenpapier 3-lagig | 10 | Karton | 25,60',
    'email_html: 1 | Toilettenpapier | 25,60 €',
  ],
}

const message = {
  id: MESSAGE_ID,
  account_id: ACCOUNT_ID,
  provider_message_id: 'zoho-quote-1',
  provider_thread_id: 'zoho-thread-1',
  folder_id: 'inbox',
  direction: 'inbound',
  from_email: 'supplier@example.de',
  from_name: 'Supplier GmbH',
  to_emails: ['sales@oneeuro.net'],
  cc_emails: [],
  subject: 'Re: RFQ TED-297828-2026',
  snippet: 'Please find our quotation attached.',
  body_text: 'Please find our quotation.',
  received_at: '2026-11-30T10:15:00Z',
  is_unread: true,
  has_attachments: true,
  attachments: [],
  parsed_quote: parsedQuote,
  quote_parse_status: 'extracted',
  draft_offer_id: null,
  draft_offer_number: null,
  draft_offer_status: null,
  supplier_quote_id: QUOTE_ID,
  supplier_quote_reference: 'Q-4711',
  supplier_quote_status: 'RECEIVED',
  matched_supplier_id: SUPPLIER_ID,
  matched_supplier_name: 'Supplier GmbH',
  matched_tender_id: TENDER_ID,
  matched_tender_number: 'TED-297828-2026',
  created_at: '2026-11-30T10:15:00Z',
}

const tender = {
  id: TENDER_ID,
  tender_number: 'TED-297828-2026',
  title: 'Toilettenpapier Jahresbedarf',
  description: 'Hygiene paper tender',
  client_name: 'Stadt Fürth',
  client_contact_email: null,
  procedure: 'OPEN_PROCEDURE',
  source_format: 'MANUAL',
  source_reference: 'MANUAL',
  owner: fixtures.admin.username,
  cpv_codes: ['33760000-5'],
  publication_date: '2026-11-20',
  submission_deadline: '2026-12-20T12:00:00Z',
  currency: 'EUR',
  status: 'PUBLISHED',
  vat_rate: '0.1900',
  items: [
    {
      id: ITEM_ID,
      tender_id: TENDER_ID,
      position_number: '1',
      lot: null,
      short_text: 'Toilettenpapier 3-lagig',
      long_text: null,
      quantity: '10.0000',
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
      cpv_code: '33760000-5',
      is_alternative_allowed: false,
      notes: null,
      source_reference: null,
      attributes: {},
    },
  ],
  metadata: {},
  created_at: '2026-11-20T10:00:00Z',
  updated_at: '2026-11-20T10:00:00Z',
  document_access_status: 'not_checked',
  document_access_reason: null,
  document_count: 0,
  documents: [],
  qualification: null,
}

const supplierQuote = {
  id: QUOTE_ID,
  supplier_id: SUPPLIER_ID,
  supplier_name: 'Supplier GmbH',
  supplier_contact_email: 'supplier@example.de',
  quote_reference: 'Q-4711',
  tender_id: TENDER_ID,
  status: 'RECEIVED',
  currency: 'EUR',
  valid_until: '2026-12-14',
  payment_terms: '14 Tage netto',
  incoterms: null,
  delivery_days: 7,
  lines: [
    {
      id: QUOTE_LINE_ID,
      supplier_quote_id: QUOTE_ID,
      line_number: 1,
      description: 'Toilettenpapier 3-lagig',
      tender_item_id: ITEM_ID,
      material: null,
      color: null,
      glove_size: 'NOT_APPLICABLE',
      quantity: '10.0000',
      unit: 'KARTON',
      unit_price_net: '25.6000',
      moq: '5.0000',
      tiers: [],
      pack_size: null,
      gtin: null,
      delivery_days: 7,
      notes: 'Source: PDF attachment: angebot-1778283.pdf',
      attributes: { source: 'PDF attachment: angebot-1778283.pdf' },
      is_accepted: false,
      accepted_at: null,
    },
  ],
  total_net: '256.00',
  accepted_at: null,
  accepted_by: null,
  source_document: 'PDF attachment: angebot-1778283.pdf',
  raw_extraction: { source: 'email', email_message_id: MESSAGE_ID },
  created_at: '2026-11-30T10:16:00Z',
  updated_at: '2026-11-30T10:16:00Z',
  source: 'EMAIL',
  line_count: 1,
}

test('shows extracted supplier quote and links directly to Supplier Quotes on Tender', async ({
  page,
}) => {
  let syncCalled = false
  await page.route('**/api/v1/email-accounts/sync-status', async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        sync_due_after_seconds: 120,
        accounts: [
          {
            id: ACCOUNT_ID,
            email_address: 'sales@oneeuro.net',
            status: 'active',
            last_synced_at: '2026-11-30T08:00:00Z',
          },
        ],
      },
    })
  })
  await page.route(`**/api/v1/email-accounts/${ACCOUNT_ID}/sync`, async (route) => {
    syncCalled = true
    await route.fulfill({
      status: 200,
      json: {
        account_id: ACCOUNT_ID,
        fetched: 1,
        stored: 1,
        supplier_linked: 1,
        tender_linked: 1,
        last_received_at: '2026-11-30T10:15:00Z',
        attachments_scanned: 1,
        quotes_extracted: 1,
        draft_offers_created: 0,
        supplier_quotes_created: 1,
      },
    })
  })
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
        accounts: [
          {
            id: ACCOUNT_ID,
            provider: 'zoho_mail',
            region_domain: 'eu',
            email_address: 'sales@oneeuro.net',
            display_name: 'Sales',
            provider_account_id: '42',
            scopes: ['ZohoMail.accounts.READ', 'ZohoMail.messages.ALL'],
            token_expires_at: '2099-01-01T00:00:00Z',
            sync_cursor: '2026-11-30T10:15:00Z',
            status: 'active',
            last_error: null,
            last_synced_at: '2026-11-30T10:16:00Z',
            is_default_sender: true,
            connected_by: fixtures.admin.username,
            created_at: '2026-11-30T09:00:00Z',
            updated_at: '2026-11-30T10:16:00Z',
            message_count: 1,
          },
        ],
      },
    })
  })
  await page.route('**/api/v1/email-accounts/messages?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: { messages: [message], count: 1, limit: 100, offset: 0 },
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
      json: { quotes: [supplierQuote], count: 1, limit: 50, offset: 0 },
    })
  })
  await page.route('**/api/v1/offers?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: { offers: [], count: 0, limit: 200, offset: 0 },
    })
  })

  await login(page, fixtures.admin)
  await page.goto('/email-accounts')

  await expect.poll(() => syncCalled).toBe(true)
  await expect(page.getByText('Extracted supplier quote')).toBeVisible()
  await expect(page.getByText('90% confidence')).toBeVisible()
  await expect(page.getByText('Toilettenpapier 3-lagig', { exact: false }).first()).toBeVisible()
  await expect(page.getByText('5–7 Werktage').first()).toBeVisible()

  const viewQuote = page.getByRole('link', { name: 'View Supplier Quote on Tender' })
  await expect(viewQuote).toBeVisible()
  await expect(viewQuote).toHaveAttribute('href', `/tenders?tender=${TENDER_ID}`)
  await expect(page.getByText('Q-4711 · Received')).toBeVisible()
  await expect(
    page.getByRole('button', { name: 'Re-parse & Sync Supplier Quote' }),
  ).toBeVisible()

  await page.getByText('Extraction evidence').click()
  await expect(page.getByText('PDF attachment: angebot-1778283.pdf', { exact: false })).toBeVisible()

  // Clicking the link opens the TenderDetailSheet directly with the synced Email SupplierQuote.
  await viewQuote.click()
  await expect(page).toHaveURL(new RegExp(`/tenders\\?tender=${TENDER_ID}`))
  await expect(page.getByRole('dialog')).toBeVisible()
  await expect(page.getByText('Supplier GmbH').first()).toBeVisible()
  await expect(page.getByText('Q-4711').first()).toBeVisible()
  await expect(page.getByText('Email', { exact: true }).first()).toBeVisible()
})
