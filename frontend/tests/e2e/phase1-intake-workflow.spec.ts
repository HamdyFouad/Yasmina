import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

const MANUAL_TENDER_ID = '11111111-1111-4111-8111-111111111111'
const MANUAL_ITEM_ID = '11111111-1111-4111-8111-111111111112'
const PRIVATE_OPP_ID = '22222222-2222-4222-8222-222222222222'
const PRIVATE_TENDER_ID = '33333333-3333-4333-8333-333333333333'
const PRIVATE_ITEM_ID = '33333333-3333-4333-8333-333333333334'
const EMAIL_QUOTE_ID = '44444444-4444-4444-8444-444444444441'
const EMAIL_QUOTE_LINE_ID = '44444444-4444-4444-8444-444444444442'

function buildTender(overrides: Record<string, unknown> = {}) {
  return {
    id: MANUAL_TENDER_ID,
    tender_number: 'MAN-20261212-ABC123',
    title: 'Q1 Waste Bags Framework',
    description: 'Manual customer inquiry',
    client_name: 'Hotel Wolfsburg GmbH',
    client_contact_email: 'einkauf@hotel-wolfsburg.de',
    procedure: 'DIRECT_AWARD',
    source_format: 'MANUAL',
    source_reference: 'MANUAL',
    owner: null,
    cpv_codes: ['19640000-4'],
    publication_date: '2026-12-12',
    submission_deadline: '2026-12-26T23:59:00Z',
    currency: 'EUR',
    status: 'PUBLISHED',
    vat_rate: '0.1900',
    items: [
      {
        id: MANUAL_ITEM_ID,
        tender_id: MANUAL_TENDER_ID,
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
    metadata: { source_portal: 'MANUAL', bundesland: 'Niedersachsen' },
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

test('creates a manual tender, assigns owner in detail sheet, and prices from synced email supplier quote', async ({
  page,
}) => {
  let currentTender = buildTender({ owner: null })
  let createdPayload: Record<string, unknown> | null = null
  let assignedOwner: string | null = null

  const emailQuote = {
    id: EMAIL_QUOTE_ID,
    supplier_id: '88888888-8888-4888-8888-888888888888',
    supplier_name: 'Deiss Hygiene GmbH',
    supplier_contact_email: 'sales@deiss-example.de',
    quote_reference: 'EMAIL-Q-900',
    tender_id: MANUAL_TENDER_ID,
    status: 'RECEIVED',
    currency: 'EUR',
    valid_until: '2026-12-30',
    payment_terms: '14 Tage netto',
    incoterms: 'DDP',
    delivery_days: 5,
    lines: [
      {
        id: EMAIL_QUOTE_LINE_ID,
        supplier_quote_id: EMAIL_QUOTE_ID,
        line_number: 1,
        description: 'Müllsäcke 120L LDPE blau',
        tender_item_id: MANUAL_ITEM_ID,
        material: null,
        color: null,
        glove_size: 'NOT_APPLICABLE',
        quantity: '100.0000',
        unit: 'KARTON',
        unit_price_net: '18.5000',
        moq: '10.0000',
        tiers: [],
        pack_size: null,
        gtin: null,
        delivery_days: 5,
        notes: 'Source: PDF attachment: angebot.pdf',
        attributes: {},
        is_accepted: false,
        accepted_at: null,
      },
    ],
    total_net: '1850.00',
    accepted_at: null,
    accepted_by: null,
    source_document: 'PDF attachment: angebot.pdf',
    raw_extraction: { source: 'email' },
    created_at: '2026-12-12T10:05:00Z',
    updated_at: '2026-12-12T10:05:00Z',
    source: 'EMAIL',
    line_count: 1,
  }

  await page.route('**/api/v1/auth/users', async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        users: [
          {
            id: 'u-admin',
            username: fixtures.admin.username,
            roles: ['admin'],
            is_active: true,
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
          {
            id: 'u-sales',
            username: fixtures.sales.username,
            roles: ['sales'],
            is_active: true,
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
        ],
      },
    })
  })

  await page.route('**/api/v1/tenders/cpv-categories', async (route) => {
    await route.fulfill({
      status: 200,
      json: { categories: [], total_codes: 0, default_select_all: true },
    })
  })

  await page.route('**/api/v1/tenders?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        tenders: createdPayload !== null ? [currentTender] : [],
        count: createdPayload !== null ? 1 : 0,
        limit: 10,
        offset: 0,
      },
    })
  })

  await page.route('**/api/v1/tenders', async (route) => {
    if (route.request().method() === 'POST') {
      createdPayload = route.request().postDataJSON() as Record<string, unknown>
      currentTender = buildTender({
        title: String(createdPayload.title ?? 'Q1 Waste Bags Framework'),
        client_name: String(createdPayload.buyer_name ?? 'Hotel Wolfsburg GmbH'),
        owner: null,
      })
      await route.fulfill({
        status: 201,
        json: { tender_id: MANUAL_TENDER_ID, tender: currentTender },
      })
      return
    }
    await route.fallback()
  })

  await page.route(`**/api/v1/tenders/${MANUAL_TENDER_ID}`, async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        tender: currentTender,
        document: { available: false, filename: null, source_format: 'MANUAL' },
      },
    })
  })

  await page.route(`**/api/v1/tenders/${MANUAL_TENDER_ID}/owner`, async (route) => {
    const body = route.request().postDataJSON() as { owner: string }
    assignedOwner = body.owner
    currentTender = { ...currentTender, owner: body.owner }
    await route.fulfill({ status: 200, json: { tender: currentTender } })
  })

  await page.route('**/api/v1/supplier-quotes?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: { quotes: [emailQuote], count: 1, limit: 50, offset: 0 },
    })
  })

  await page.route('**/api/v1/offers?*', async (route) => {
    await route.fulfill({ status: 200, json: { offers: [], count: 0, limit: 200, offset: 0 } })
  })

  await page.route('**/api/v1/email-accounts/messages?*', async (route) => {
    await route.fulfill({ status: 200, json: { messages: [], count: 0, limit: 100, offset: 0 } })
  })

  await page.route(`**/api/v1/tenders/${MANUAL_TENDER_ID}/price`, async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        status: 'PENDING_APPROVAL',
        offer: {
          total_net: '2127.50',
          total_vat: '404.23',
          total_gross: '2531.73',
          lines: [],
        },
        errors: [],
        warnings: [],
      },
    })
  })

  await login(page, fixtures.admin)
  await page.goto('/tenders')

  await page.getByRole('button', { name: 'New Manual Tender / Inquiry' }).click()
  const dialog = page.getByRole('dialog', { name: 'New Manual Tender / Inquiry' })
  await expect(dialog).toBeVisible()

  await dialog.getByLabel('Title *').fill('Q1 Waste Bags Framework')
  await dialog.getByLabel('Buyer / Customer *').fill('Hotel Wolfsburg GmbH')
  await dialog.getByLabel('Description *').fill('Müllsäcke 120L LDPE blau')
  await dialog.getByRole('button', { name: 'Create Tender' }).click()

  await expect.poll(() => createdPayload).not.toBeNull()
  // Detail sheet opens automatically on the newly created tender.
  const sheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(sheet).toBeVisible()
  await expect(sheet.getByText('Q1 Waste Bags Framework')).toBeVisible()

  // Assign owner directly inside TenderDetailSheet.
  const ownerTrigger = sheet.getByRole('combobox', { name: 'Tender owner' })
  await expect(ownerTrigger).toBeVisible()
  await ownerTrigger.click()
  await page.getByRole('option', { name: new RegExp(fixtures.sales.username) }).click()
  await expect.poll(() => assignedOwner).toBe(fixtures.sales.username)

  // Synced Email SupplierQuote appears in Supplier Quotes with Email badge and feeds Create Offer.
  await expect(sheet.getByText('Deiss Hygiene GmbH')).toBeVisible()
  await expect(sheet.getByText('EMAIL-Q-900')).toBeVisible()
  await expect(sheet.getByText('Email', { exact: true }).first()).toBeVisible()

  await sheet.getByRole('button', { name: 'Create offer' }).click()
  await expect(page.getByText(/Deiss Hygiene GmbH covers/)).toBeVisible()
})

test('converts a Private Sector lead into a Tender and navigates to /tenders', async ({ page }) => {
  let converted = false
  const lead = {
    id: PRIVATE_OPP_ID,
    record_type: 'private_rfp',
    source_domain: 'hotel-wolfsburg.de',
    source_url: 'https://hotel-wolfsburg.de/einkauf',
    source_label: 'hotel-wolfsburg.de',
    company_name: 'Hotel Wolfsburg GmbH',
    company_type: 'hospitality_healthcare',
    title: 'Jahresbedarf Hygienepapier & Müllsäcke',
    description: 'Annual supply of paper towels and 120L waste bags',
    street: 'Porschestraße 10',
    postal_code: '38440',
    city: 'Wolfsburg',
    bundesland: 'Niedersachsen',
    country: 'DE',
    contact_email: 'einkauf@hotel-wolfsburg.de',
    contact_phone: '+49 5361 12345',
    website: 'https://hotel-wolfsburg.de',
    portal_registration_url: null,
    cpv_categories: ['waste_bags', 'cleaning_reinigung'],
    cpv_codes: ['19640000-4', '33760000-5'],
    matched_keywords: ['Müllsäcke', 'Handtuchpapier'],
    deadline_date: '2026-12-28',
    estimated_volume_net: '25000.00',
    currency: 'EUR',
    status: 'new',
    qualification_score: 9,
    fit_verdict: 'pursue',
    fit_reasons: [],
    risk_flags: [],
    qualification_summary: 'Strong regional hygiene match',
    qualified_at: '2026-12-12T09:00:00Z',
    qualification_profile_version: 1,
    linked_supplier_id: null,
    linked_customer_id: null,
    linked_tender_id: null,
    outreach_draft_json: null,
    raw_metadata: {},
    discovered_at: '2026-12-12T08:00:00Z',
    created_at: '2026-12-12T08:00:00Z',
    updated_at: '2026-12-12T08:00:00Z',
  }

  const convertedTender = buildTender({
    id: PRIVATE_TENDER_ID,
    tender_number: 'PRV-20261212-XYZ789',
    title: lead.title,
    client_name: lead.company_name,
    owner: fixtures.admin.username,
    items: [
      {
        ...buildTender().items[0],
        id: PRIVATE_ITEM_ID,
        tender_id: PRIVATE_TENDER_ID,
        short_text: lead.title,
      },
    ],
  })

  await page.route('**/api/v1/tenders/cpv-categories', async (route) => {
    await route.fulfill({
      status: 200,
      json: { categories: [], total_codes: 0, default_select_all: true },
    })
  })
  await page.route('**/api/v1/private-purchases/sources', async (route) => {
    await route.fulfill({ status: 200, json: { sources: [], count: 0 } })
  })
  await page.route('**/api/v1/private-purchases?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        opportunities: [
          converted ? { ...lead, status: 'promoted', linked_tender_id: PRIVATE_TENDER_ID } : lead,
        ],
        count: 1,
        limit: 100,
        offset: 0,
        stats: {
          total: 1,
          private_rfp: 1,
          corporate_buyer_portal: 0,
          private_supplier: 0,
          buyer_portals: 1,
          pursue: 1,
          review: 0,
          skip: 0,
          unqualified: 0,
          average_score: 9,
          top_bundeslaender: [{ bundesland: 'Niedersachsen', count: 1 }],
        },
        filters: {},
      },
    })
  })
  await page.route(`**/api/v1/private-purchases/${PRIVATE_OPP_ID}/convert-to-tender`, async (route) => {
    converted = true
    await route.fulfill({
      status: 201,
      json: {
        tender_id: PRIVATE_TENDER_ID,
        tender: convertedTender,
        opportunity: { ...lead, status: 'promoted', linked_tender_id: PRIVATE_TENDER_ID },
        created: true,
      },
    })
  })
  await page.route('**/api/v1/tenders?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: { tenders: [convertedTender], count: 1, limit: 10, offset: 0 },
    })
  })
  await page.route(`**/api/v1/tenders/${PRIVATE_TENDER_ID}`, async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        tender: convertedTender,
        document: { available: false, filename: null, source_format: 'MANUAL' },
      },
    })
  })
  await page.route('**/api/v1/supplier-quotes?*', async (route) => {
    await route.fulfill({ status: 200, json: { quotes: [], count: 0, limit: 50, offset: 0 } })
  })
  await page.route('**/api/v1/offers?*', async (route) => {
    await route.fulfill({ status: 200, json: { offers: [], count: 0, limit: 200, offset: 0 } })
  })
  await page.route('**/api/v1/email-accounts/messages?*', async (route) => {
    await route.fulfill({ status: 200, json: { messages: [], count: 0, limit: 100, offset: 0 } })
  })

  await login(page, fixtures.admin)
  await page.goto('/private-sector')

  await page.getByRole('button', { name: 'View details for Hotel Wolfsburg GmbH' }).click()
  await page.getByRole('button', { name: 'Convert to Tender / RFQ' }).click()

  const convertDialog = page.getByRole('dialog', {
    name: 'Convert Private Lead to Tender / RFQ',
  })
  await expect(convertDialog).toBeVisible()
  await expect(convertDialog.getByLabel('Buyer / Customer *')).toHaveValue('Hotel Wolfsburg GmbH')
  await convertDialog.getByRole('button', { name: 'Convert to Tender' }).click()

  await expect
    .poll(() => converted)
    .toBe(true)
  await expect(page).toHaveURL(new RegExp(`/tenders\\?tender=${PRIVATE_TENDER_ID}`))
  const convertedSheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(convertedSheet).toBeVisible()
  await expect(
    convertedSheet.getByRole('heading', { name: 'Jahresbedarf Hygienepapier & Müllsäcke' }),
  ).toBeVisible()
})
