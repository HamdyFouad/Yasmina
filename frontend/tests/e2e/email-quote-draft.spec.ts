import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

const ACCOUNT_ID = '44444444-4444-4444-8444-444444444444'
const MESSAGE_ID = '55555555-5555-4555-8555-555555555555'
const TENDER_ID = '66666666-6666-4666-8666-666666666666'
const OFFER_ID = '77777777-7777-4777-8777-777777777777'
const OFFER_NUMBER = 'DRAFT-ABC123'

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
      source: 'email_html',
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
  parsed_quote: parsedQuote,
  quote_parse_status: 'extracted',
  draft_offer_id: OFFER_ID,
  draft_offer_number: OFFER_NUMBER,
  draft_offer_status: 'DRAFT',
  matched_supplier_id: '88888888-8888-4888-8888-888888888888',
  matched_supplier_name: 'Supplier GmbH',
  matched_tender_id: TENDER_ID,
  matched_tender_number: 'TED-297828-2026',
  created_at: '2026-11-30T10:15:00Z',
}

const draftOffer = {
  id: OFFER_ID,
  offer_number: OFFER_NUMBER,
  customer_name: 'Stadt Fürth',
  customer_contact_email: null,
  customer_reference: 'TED-297828-2026',
  tender_id: TENDER_ID,
  supplier_id: message.matched_supplier_id,
  supplier_name: 'Supplier GmbH',
  supplier_email: 'supplier@example.de',
  source_email_id: MESSAGE_ID,
  source_email_subject: 'Re: RFQ TED-297828-2026',
  status: 'DRAFT',
  currency: 'EUR',
  lines: [
    {
      id: '99999999-9999-4999-8999-999999999999',
      offer_id: OFFER_ID,
      position_number: '1',
      description: 'Toilettenpapier 3-lagig',
      tender_item_id: null,
      supplier_quote_line_id: null,
      quantity: '10.0000',
      unit: 'KARTON',
      cost_unit_price_net: '25.6000',
      margin_rate: '0.0000',
      unit_price_net: '25.6000',
      total_net: '256.00',
      vat_rate: '0.1900',
    },
  ],
  margin_rate: '0.0000',
  total_net: '256.00',
  vat_rate: '0.1900',
  total_vat: '48.64',
  total_gross: '304.64',
  valid_until: '2026-12-14',
  payment_terms: '14 Tage netto',
  delivery_terms: '5–7 Werktage',
  ed25519_approval_signature: null,
  approval_payload_hash: null,
  approved_by: null,
  approved_at: null,
  owner: fixtures.admin.username,
  erpnext_quotation_name: null,
  invoice_artifacts: {},
  gaeb_export_path: null,
  notes: 'Automatically created from a synced supplier e-mail.',
  created_at: '2026-11-30T10:16:00Z',
  updated_at: '2026-11-30T10:16:00Z',
}

test('shows extracted quote and opens the auto-created draft offer', async ({ page }) => {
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
        attachments_scanned: 0,
        quotes_extracted: 1,
        draft_offers_created: 1,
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
  await page.route('**/api/v1/offers?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: { offers: [draftOffer], count: 1, limit: 25, offset: 0 },
    })
  })
  await page.route(`**/api/v1/offers/${OFFER_ID}`, async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        offer: draftOffer,
        vat_breakdown: [{ rate: '0.1900', taxable_amount: '256.00', tax_amount: '48.64' }],
      },
    })
  })

  await login(page, fixtures.admin)
  await page.goto('/email-accounts')

  await expect.poll(() => syncCalled).toBe(true)
  await expect(page.getByText('Extracted supplier quote')).toBeVisible()
  await expect(page.getByText('90% confidence')).toBeVisible()
  await expect(page.getByText('Toilettenpapier 3-lagig', { exact: false }).first()).toBeVisible()
  await expect(page.getByText('5–7 Werktage').first()).toBeVisible()

  const openDraft = page.getByRole('link', { name: 'Open Draft Offer' })
  await expect(openDraft).toBeVisible()
  await expect(openDraft).toHaveAttribute('href', `/offers?offer=${OFFER_ID}`)
  await expect(
    page.getByRole('button', { name: 'Re-parse & Create Draft Offer' }),
  ).toBeVisible()

  await page.getByText('Extraction evidence').click()
  await expect(page.getByText('PDF attachment: angebot-1778283.pdf', { exact: false })).toBeVisible()

  // Navigate in-app so the short-lived access token is reused (a full reload
  // races the rotating refresh cookie with the pending notification requests).
  await page.getByRole('link', { name: 'Offers', exact: true }).click()
  await expect(page).toHaveURL(/\/offers/)
  await expect(page.getByText(OFFER_NUMBER).first()).toBeVisible()
  await expect(page.getByText('Draft').first()).toBeVisible()
  await expect(page.getByText('Supplier GmbH').first()).toBeVisible()
  await expect(page.getByText('supplier@example.de').first()).toBeVisible()
  await expect(page.getByText('From e-mail').first()).toBeVisible()

  await page.getByRole('button', { name: `View details for ${OFFER_NUMBER}` }).click()
  const supplierCard = page.getByTestId('offer-supplier-card')
  await expect(supplierCard).toBeVisible()
  await expect(supplierCard.getByText('Supplier GmbH')).toBeVisible()
  await expect(supplierCard.getByRole('link', { name: 'supplier@example.de' })).toHaveAttribute(
    'href',
    'mailto:supplier@example.de',
  )
  await expect(supplierCard.getByText('Tender reference: TED-297828-2026')).toBeVisible()
  await expect(supplierCard.getByText('Synced e-mail: Re: RFQ TED-297828-2026')).toBeVisible()
})
