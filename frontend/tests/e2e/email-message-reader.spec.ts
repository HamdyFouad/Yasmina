import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

const ACCOUNT_ID = '44444444-4444-4444-8444-444444444444'
const MESSAGE_ID = '55555555-5555-4555-8555-555555555555'
const TENDER_ID = '66666666-6666-4666-8666-666666666666'
const ATTACHMENT_ID = 'a-pdf-1'

const account = {
  id: ACCOUNT_ID,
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
  message_count: 1,
}

const END_MARKER = 'ENDE-DER-NACHRICHT-2026'

const longBody = [
  'Guten Tag,',
  '',
  'vielen Dank fuer Ihre Anfrage. Unser Angebot Q-2026-001 finden Sie in der beigefuegten PDF-Datei.',
  ...Array.from(
    { length: 24 },
    (_, index) =>
      `Position ${index + 1}: Hygienepapier 3-lagig, 1.000 Stueck je Karton, Lieferung innerhalb von 5 Werktagen.`,
  ),
  '',
  `Freundliche Gruesse\nSupplier GmbH\n${END_MARKER}`,
].join('\n')

const attachments = [
  {
    attachment_id: ATTACHMENT_ID,
    filename: 'angebot-Q-2026-001.pdf',
    content_type: 'application/pdf',
    size: 2048,
    inline: false,
    supported: true,
    scan_status: 'clean',
    text_status: 'extracted',
    text_chars: 1234,
    page_count: 2,
    table_count: 1,
    ocr_pages: 0,
    error: null,
  },
]

const parsedQuote = {
  line_items: [
    {
      position_number: '1',
      description: 'Toilettenpapier 3-lagig',
      quantity: '10',
      unit: 'Karton',
      unit_price_net: '25.60',
      total_net: '256.00',
      minimum_order_quantity: null,
      lead_time_text: '5-7 Werktage',
      source: 'PDF attachment: angebot-Q-2026-001.pdf',
    },
  ],
  quote_reference: 'Q-2026-001',
  total_amount_net: '256.00',
  lead_time_days: 7,
  lead_time_text: '5-7 Werktage',
  minimum_order_quantity: null,
  payment_terms: 'Net 30',
  quotation_validity: '30 Tage',
  currency: 'EUR',
  confidence: 0.9,
  source_evidence: ['PDF attachment: angebot-Q-2026-001.pdf: 1 | Toilettenpapier | 25,60'],
}

function message(overrides: Record<string, unknown> = {}) {
  return {
    id: MESSAGE_ID,
    account_id: ACCOUNT_ID,
    provider_message_id: 'zoho-m-1',
    provider_thread_id: 'zoho-t-1',
    folder_id: 'inbox',
    direction: 'inbound',
    from_email: 'supplier@example.de',
    from_name: 'Supplier GmbH',
    to_emails: ['sales@oneeuro.net'],
    cc_emails: [],
    subject: 'RFQ TENDER-E2E-1 – Angebot',
    snippet: 'Vielen Dank fuer Ihre Anfrage. Unser Angebot Q-2026-001 …',
    body_text: longBody,
    received_at: '2026-11-28T10:15:00Z',
    is_unread: false,
    has_attachments: true,
    attachments,
    parsed_quote: parsedQuote,
    quote_parse_status: 'extracted',
    draft_offer_id: null,
    draft_offer_number: null,
    draft_offer_status: null,
    matched_supplier_id: '77777777-7777-4777-8777-777777777777',
    matched_supplier_name: 'Supplier GmbH',
    matched_tender_id: TENDER_ID,
    matched_tender_number: 'TENDER-E2E-1',
    created_at: '2026-11-28T10:15:00Z',
    ...overrides,
  }
}

async function mockMailbox(
  page: import('@playwright/test').Page,
  messagePayload: Record<string, unknown>,
  attachmentCalls: string[],
) {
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
    await route.fulfill({
      status: 200,
      json: { messages: [messagePayload], count: 1, limit: 100, offset: 0 },
    })
  })
  await page.route('**/api/v1/email-accounts/messages/**/attachments/**', async (route) => {
    attachmentCalls.push(route.request().url())
    await route.fulfill({
      status: 200,
      headers: {
        'content-type': 'application/pdf',
        'content-disposition': 'inline; filename="angebot-Q-2026-001.pdf"',
        'x-content-type-options': 'nosniff',
      },
      body: Buffer.from('%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF'),
    })
  })
}

test('email reader shows the full body and opens the PDF attachment', async ({ page }) => {
  const attachmentCalls: string[] = []
  const messagePayload = message()
  await login(page, fixtures.admin)
  await mockMailbox(page, messagePayload, attachmentCalls)

  await page.goto(`/email-accounts?account=${ACCOUNT_ID}`)
  await expect(page.getByText('RFQ TENDER-E2E-1 – Angebot')).toBeVisible()
  await expect(page.getByText('angebot-Q-2026-001.pdf').first()).toBeVisible()
  await expect(page.getByText('Q-2026-001').first()).toBeVisible()
  await expect(page.getByText('No quote found', { exact: true })).toHaveCount(0)

  // The card preview is clamped; the full body is only in the reader.
  await expect(page.getByText(END_MARKER)).toHaveCount(0)
  await page.getByRole('button', { name: 'Read full message' }).click()

  const reader = page.getByRole('dialog', { name: /RFQ TENDER-E2E-1/ })
  await expect(reader).toBeVisible()
  await expect(reader.getByText(END_MARKER)).toBeVisible()
  await expect(reader.getByText(/characters/)).toBeVisible()
  await expect(reader.getByText('supplier@example.de')).toBeVisible()
  await expect(reader.getByText('Quote extracted')).toBeVisible()

  await reader.getByRole('button', { name: 'View angebot-Q-2026-001.pdf' }).click()
  const viewer = page.getByRole('dialog', { name: 'angebot-Q-2026-001.pdf' })
  await expect(viewer).toBeVisible()
  await expect(viewer.getByTitle('Preview of angebot-Q-2026-001.pdf')).toBeVisible()
  await expect(viewer.getByText('Text extracted (1.234 characters)')).toBeVisible()
  expect(attachmentCalls).toHaveLength(1)
  expect(attachmentCalls[0]).toContain(`/messages/${MESSAGE_ID}/attachments/${ATTACHMENT_ID}`)

  await viewer.getByRole('button', { name: 'Close preview' }).click()
  await expect(viewer).toBeHidden()
  await reader.getByRole('button', { name: 'Close reader' }).click()
  await expect(reader).toBeHidden()
})

test('scanned PDF attachments explain why no quote was found', async ({ page }) => {
  const attachmentCalls: string[] = []
  const scannedMessage = message({
    attachments: [
      {
        attachment_id: 'a-scan-1',
        filename: 'scan-Q-2026-001.pdf',
        content_type: 'application/pdf',
        size: 4096,
        inline: false,
        supported: true,
        scan_status: 'clean',
        text_status: 'no_text',
        text_chars: 0,
        page_count: 1,
        table_count: 0,
        ocr_pages: 0,
        error: 'PDF has no text layer (scanned image); OCR is unavailable on this host',
      },
    ],
    parsed_quote: null,
    quote_parse_status: 'no_quote_found',
  })
  let reparseCalls = 0
  await login(page, fixtures.admin)
  await mockMailbox(page, scannedMessage, attachmentCalls)
  await page.route(`**/api/v1/email-accounts/messages/${MESSAGE_ID}/reparse`, async (route) => {
    reparseCalls += 1
    await route.fulfill({
      status: 200,
      json: {
        status: 'no_quote_found',
        supplier_quote_created: false,
        supplier_quote_id: null,
        draft_offer_created: false,
        message: scannedMessage,
      },
    })
  })

  await page.goto(`/email-accounts?account=${ACCOUNT_ID}`)
  await expect(page.getByText('No quote found', { exact: true }).first()).toBeVisible()
  await expect(page.getByText(/no text layer \(scanned image\)/).first()).toBeVisible()

  await page.getByRole('button', { name: 'Re-parse & Sync Supplier Quote' }).click()
  await expect(page.getByText('No quote found in the PDF text', { exact: true })).toBeVisible()
  await expect(page.getByText(/scan-Q-2026-001\.pdf: PDF has no text layer/).first()).toBeVisible()
  expect(reparseCalls).toBe(1)

  await page.getByRole('button', { name: 'Read full message' }).click()
  const reader = page.getByRole('dialog', { name: /RFQ TENDER-E2E-1/ })
  await expect(reader.getByText('No text layer', { exact: true }).first()).toBeVisible()
  await expect(reader.getByText('No quote found', { exact: true })).toBeVisible()
  await reader.getByRole('button', { name: 'Close reader' }).click()
})

test('unparsed PDF attachments expose the extracted text for diagnosis', async ({ page }) => {
  const preview =
    'Quotation Q-2026-001 Item Description Qty Unit Unit Price Total 1 Toilet paper 3-ply 100 rolls 12.50 1,250.00'
  const unparsedMessage = message({
    attachments: [
      {
        attachment_id: ATTACHMENT_ID,
        filename: 'Q-2026-001_Quotation_EN.pdf',
        content_type: 'application/pdf',
        size: 8192,
        inline: false,
        supported: true,
        scan_status: 'clean',
        text_status: 'extracted',
        text_chars: 2303,
        text_preview: preview,
        page_count: 1,
        table_count: 0,
        ocr_pages: 0,
        error: null,
      },
    ],
    parsed_quote: null,
    quote_parse_status: 'no_quote_found',
  })
  await login(page, fixtures.admin)
  await mockMailbox(page, unparsedMessage, [])

  await page.goto(`/email-accounts?account=${ACCOUNT_ID}`)
  await expect(page.getByText('No quote found', { exact: true }).first()).toBeVisible()

  const previewDetails = page.getByText('Extracted text preview', { exact: true })
  await expect(previewDetails).toBeVisible()
  await expect(page.getByText(preview)).toBeHidden()
  await previewDetails.click()
  await expect(page.getByText(preview)).toBeVisible()
})
