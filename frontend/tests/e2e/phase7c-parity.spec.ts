import { expect, test, type Route } from '@playwright/test'

import { fixtures, login } from './fixtures'

const TENDER_ID = '71111111-1111-4111-8111-111111111111'
const ITEM_ID = '71111111-1111-4111-8111-111111111112'
const QUOTE_ID = '72222222-2222-4222-8222-222222222221'
const QUOTE_LINE_ID = '72222222-2222-4222-8222-222222222222'
const PO_ID = '73333333-3333-4333-8333-333333333331'
const PO_LINE_ID = '73333333-3333-4333-8333-333333333332'
const OFFER_ID = '74444444-4444-4444-8444-444444444441'
const OFFER_LINE_1 = '74444444-4444-4444-8444-444444444442'
const OFFER_LINE_2 = '74444444-4444-4444-8444-444444444443'

function buildTender() {
  return {
    id: TENDER_ID,
    tender_number: 'MAN-P7C-0001',
    title: 'Phase 7C parity tender',
    description: 'Tender used to verify Phase 7C parity controls',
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
  }
}

function buildQuote() {
  return {
    id: QUOTE_ID,
    supplier_id: '75555555-5555-4555-8555-555555555555',
    supplier_name: 'Deiss Hygiene GmbH',
    supplier_contact_email: 'sales@deiss-example.de',
    quote_reference: 'EMAIL-Q-P7C',
    tender_id: TENDER_ID,
    status: 'RECEIVED',
    currency: 'EUR',
    valid_until: '2026-12-30',
    payment_terms: '14 Tage netto',
    incoterms: 'DDP',
    delivery_days: 5,
    notes: 'Initial header note',
    lines: [
      {
        id: QUOTE_LINE_ID,
        supplier_quote_id: QUOTE_ID,
        line_number: 1,
        description: 'Müllsäcke 120L LDPE blau',
        tender_item_id: ITEM_ID,
        material: null,
        color: null,
        glove_size: 'NOT_APPLICABLE',
        quantity: '10.0000',
        unit: 'KARTON',
        unit_price_net: '18.5000',
        moq: '10.0000',
        tiers: [],
        pack_size: null,
        gtin: null,
        delivery_days: 5,
        notes: 'Initial quote',
        attributes: {
          units_per_pack: 10,
          packs_per_carton: 5,
          units_per_palette: 500,
          meters_per_roll: 100,
        },
        is_accepted: false,
        accepted_at: null,
      },
    ],
    total_net: '185.00',
    accepted_at: null,
    accepted_by: null,
    source_document: null,
    raw_extraction: { source: 'email' },
    created_at: '2026-12-12T10:00:00Z',
    updated_at: '2026-12-12T10:00:00Z',
    source: 'EMAIL',
    line_count: 1,
  }
}

async function mockTenderWorkspace(
  page: import('@playwright/test').Page,
  options: {
    quotes: () => unknown[]
    onPatchQuote?: (body: Record<string, unknown>) => void
    onPostQuote?: (body: Record<string, unknown>) => void
    onPrice?: (body: Record<string, unknown>) => void
    priceResponse?: () => Record<string, unknown>
  },
): Promise<void> {
  const tender = buildTender()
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
  await page.route('**/api/v1/offers?*', async (route) => {
    await route.fulfill({ status: 200, json: { offers: [], count: 0, limit: 200, offset: 0 } })
  })
  await page.route('**/api/v1/email-accounts/messages?*', async (route) => {
    await route.fulfill({ status: 200, json: { messages: [], count: 0, limit: 100, offset: 0 } })
  })
  await page.route('**/api/v1/supplier-quotes?*', async (route) => {
    const rows = options.quotes()
    await route.fulfill({
      status: 200,
      json: { quotes: rows, count: rows.length, limit: 50, offset: 0 },
    })
  })
  await page.route('**/api/v1/supplier-quotes', async (route) => {
    if (route.request().method() !== 'POST') {
      await route.fallback()
      return
    }
    const body = route.request().postDataJSON() as Record<string, unknown>
    options.onPostQuote?.(body)
    const quote = buildQuote()
    await route.fulfill({
      status: 201,
      json: {
        quote: {
          ...quote,
          id: '79999999-9999-4999-8999-999999999991',
          quote_reference: body['quote_reference'],
          supplier_name: body['supplier_name'],
          source: 'DASHBOARD',
          lines: [
            {
              ...quote.lines[0],
              id: '79999999-9999-4999-8999-999999999992',
              supplier_quote_id: '79999999-9999-4999-8999-999999999991',
              quantity: (body['lines'] as { quantity: string }[])[0]?.quantity,
              unit_price_net: (body['lines'] as { unit_price_net: string }[])[0]?.unit_price_net,
              attributes: (body['lines'] as { attributes?: Record<string, unknown> }[])[0]
                ?.attributes,
            },
          ],
        },
      },
    })
  })
  await page.route(`**/api/v1/supplier-quotes/${QUOTE_ID}`, async (route) => {
    const method = route.request().method()
    if (method === 'GET') {
      const quote = options.quotes()[0] ?? buildQuote()
      await route.fulfill({ status: 200, json: { quote } })
      return
    }
    if (method === 'PATCH') {
      const body = route.request().postDataJSON() as Record<string, unknown>
      options.onPatchQuote?.(body)
      const quote = options.quotes()[0] ?? buildQuote()
      const linesPayload = (body['lines'] ?? []) as {
        line_number: number
        description: string
        quantity: string
        unit: string
        unit_price_net: string
        attributes?: Record<string, unknown>
      }[]
      const updated = {
        ...quote,
        ...(body['notes'] !== undefined ? { notes: body['notes'] } : {}),
        lines: linesPayload.map((line) => ({
          ...quote.lines[0],
          line_number: line.line_number,
          description: line.description,
          quantity: line.quantity,
          unit: line.unit,
          unit_price_net: line.unit_price_net,
          attributes: line.attributes ?? {},
        })),
        total_net: (
          Number.parseFloat(linesPayload[0]?.quantity ?? '0') *
          Number.parseFloat(linesPayload[0]?.unit_price_net ?? '0')
        ).toFixed(2),
      }
      await route.fulfill({ status: 200, json: { quote: updated } })
      return
    }
    await route.fallback()
  })
  if (options.priceResponse !== undefined) {
    await page.route(`**/api/v1/tenders/${TENDER_ID}/price`, async (route) => {
      const body = route.request().postDataJSON() as Record<string, unknown>
      options.onPrice?.(body)
      await route.fulfill({ status: 200, json: options.priceResponse?.() })
    })
  }
}

function buildPo() {
  return {
    id: PO_ID,
    po_number: 'PO-P7C-0001',
    supplier_id: '75555555-5555-4555-8555-555555555555',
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
    total_net: '200.00',
    notes: null,
    requested_by: fixtures.admin.username,
    lines: [
      {
        id: PO_LINE_ID,
        purchase_order_id: PO_ID,
        supplier_quote_line_id: '77777777-7777-4777-8777-777777777777',
        line_number: 1,
        description: 'Nitrilhandschuhe blau Gr. M',
        tender_item_id: null,
        quantity: '10.0000',
        unit: 'KARTON',
        unit_price_net: '20.0000',
        total_net: '200.00',
        received_quantity: '4.0000',
      },
    ],
    created_at: '2026-03-01T09:00:00Z',
    updated_at: '2026-03-03T09:00:00Z',
  }
}

function buildOffer() {
  const baseLine = {
    offer_id: OFFER_ID,
    tender_item_id: null,
    supplier_quote_line_id: null,
    unit: 'STUECK',
    cost_unit_price_net: '10.0000',
    margin_rate: '0.1500',
    margin_mode: 'markup',
    discount_rate: '0.0000',
    unit_price_net: '11.5000',
    total_net: '115.00',
    vat_rate: '0.1900',
  }
  return {
    id: OFFER_ID,
    offer_number: 'AN-P7C-DRAFT',
    version: 1,
    parent_offer_id: null,
    customer_name: 'Stadt Muster',
    customer_contact_email: 'einkauf@example.com',
    customer_reference: 'MAN-P7C-0001',
    tender_id: null,
    supplier_id: null,
    supplier_name: null,
    supplier_email: null,
    source_email_id: null,
    source_email_subject: null,
    status: 'DRAFT',
    currency: 'EUR',
    lines: [
      {
        ...baseLine,
        id: OFFER_LINE_1,
        position_number: '1.1',
        description: 'Nitrilhandschuhe blau Gr. M',
        quantity: '10.0000',
      },
      {
        ...baseLine,
        id: OFFER_LINE_2,
        position_number: '1.2',
        description: 'Papierhandtücher',
        quantity: '5.0000',
        total_net: '57.50',
      },
    ],
    margin_rate: '0.1500',
    total_net: '172.50',
    vat_rate: '0.1900',
    total_vat: '32.78',
    total_gross: '205.28',
    valid_until: '2026-12-31',
    payment_terms: null,
    delivery_terms: null,
    ed25519_approval_signature: null,
    approval_payload_hash: null,
    approved_by: null,
    approved_at: null,
    self_approved: false,
    owner: fixtures.admin.username,
    erpnext_quotation_name: null,
    invoice_artifacts: {},
    gaeb_export_path: null,
    notes: null,
    created_at: '2026-01-02T09:00:00Z',
    updated_at: '2026-01-02T09:00:00Z',
  }
}

test('edits, clears and displays packaging conversion factors on a supplier quote', async ({
  page,
}) => {
  let quote = buildQuote()
  let patchedBody: Record<string, unknown> | null = null

  await mockTenderWorkspace(page, {
    quotes: () => [quote],
    onPatchQuote: (body) => {
      patchedBody = body
      const linesPayload = (body['lines'] ?? []) as {
        line_number: number
        description: string
        quantity: string
        unit: string
        unit_price_net: string
        attributes?: Record<string, unknown>
      }[]
      quote = {
        ...quote,
        lines: linesPayload.map((line) => ({
          ...quote.lines[0],
          line_number: line.line_number,
          description: line.description,
          quantity: line.quantity,
          unit: line.unit,
          unit_price_net: line.unit_price_net,
          attributes: line.attributes ?? {},
        })),
      }
    },
  })

  await login(page, fixtures.sales)
  await page.goto(`/tenders?tender=${TENDER_ID}`)
  const tenderSheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(tenderSheet).toBeVisible()
  await tenderSheet
    .getByRole('button', { name: 'View details for Deiss Hygiene GmbH EMAIL-Q-P7C' })
    .click()
  const quoteSheet = page.getByRole('dialog', { name: /Supplier quote/ })
  await expect(quoteSheet).toBeVisible()
  await expect(
    quoteSheet.getByText('10 units/pack · 5 packs/carton · 500 units/pallet · 100 m/roll'),
  ).toBeVisible()

  await quoteSheet.getByRole('button', { name: 'Edit quote' }).click()
  const editDialog = page.getByRole('dialog', { name: 'Edit supplier quote' })
  await expect(editDialog).toBeVisible()
  await expect(editDialog.getByLabel('Units per pack for position 1')).toHaveValue('10')
  await expect(editDialog.getByLabel('Meters per roll for position 1')).toHaveValue('100')
  await editDialog.getByLabel('Units per pack for position 1').fill('12')
  await editDialog.getByLabel('Packs per carton for position 1').fill('6')
  await editDialog.getByLabel('Units per palette for position 1').fill('600')
  await editDialog.getByLabel('Meters per roll for position 1').fill('150')
  await editDialog.getByRole('button', { name: 'Save changes' }).click()

  await expect.poll(() => patchedBody).not.toBeNull()
  expect(
    (patchedBody as { lines: { attributes: Record<string, unknown> }[] }).lines[0]?.attributes,
  ).toEqual({
    units_per_pack: 12,
    packs_per_carton: 6,
    units_per_palette: 600,
    meters_per_roll: 150,
  })
  await expect(editDialog).toBeHidden()
  await expect(
    quoteSheet.getByText('12 units/pack · 6 packs/carton · 600 units/pallet · 150 m/roll'),
  ).toBeVisible()
})

test('enters custom quantity and packaging conversion fields in the manual supplier quote', async ({
  page,
}) => {
  let postedBody: Record<string, unknown> | null = null

  await mockTenderWorkspace(page, {
    quotes: () => [],
    onPostQuote: (body) => {
      postedBody = body
    },
  })

  await login(page, fixtures.sales)
  await page.goto(`/tenders?tender=${TENDER_ID}`)
  const tenderSheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(tenderSheet).toBeVisible()
  await tenderSheet.getByRole('button', { name: 'Add supplier quote' }).click()
  const dialog = page.getByRole('dialog', { name: 'Add supplier quote' })
  await expect(dialog).toBeVisible()
  await dialog.getByRole('textbox', { name: 'Supplier', exact: true }).fill('Hygiene Gross GmbH')
  await dialog.getByLabel('Quantity for position 1').fill('24')
  await dialog.getByLabel('Supplier unit price for position 1').fill('2.5000')
  await dialog.getByLabel('Units per pack for position 1').fill('20')
  await dialog.getByLabel('Packs per carton for position 1').fill('10')
  await dialog.getByLabel('Units per palette for position 1').fill('400')
  await dialog.getByLabel('Meters per roll for position 1').fill('120')
  await dialog.getByRole('button', { name: 'Save supplier quote' }).click()

  await expect.poll(() => postedBody).not.toBeNull()
  const line = (postedBody as { lines: Record<string, unknown>[] }).lines[0]!
  expect(line['quantity']).toBe('24.0000')
  expect(line['unit_price_net']).toBe('2.5000')
  expect(line['unit']).toBe('KARTON')
  expect(line['attributes']).toEqual({
    units_per_pack: 20,
    packs_per_carton: 10,
    units_per_palette: 400,
    meters_per_roll: 120,
  })
  await expect(dialog).toBeHidden()
})

test('prefills received quantity on a partially delivered PO supplier invoice', async ({
  page,
}) => {
  const po = buildPo()
  await page.route('**/api/v1/procurement/**', async (route: Route) => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/health')) {
      await route.fulfill({ status: 200, json: { purchase_orders: 1, exceptions: 0 } })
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
      await route.fulfill({
        status: 200,
        json: { supplier_invoices: [], count: 0, limit: 20, offset: 0 },
      })
      return
    }
    if (path.endsWith('/margins')) {
      await route.fulfill({ status: 200, json: { margins: [], count: 0, limit: 50, offset: 0 } })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked procurement request' } })
  })

  await login(page, fixtures.admin)
  await page.goto('/procurement')
  const row = page.getByRole('row', { name: /PO-P7C-0001/ })
  await expect(row).toBeVisible()
  await row.getByRole('button', { name: 'Record supplier invoice for PO-P7C-0001' }).click()
  const dialog = page.getByRole('dialog', { name: 'Record supplier invoice' })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByLabel('Quantity', { exact: true })).toHaveValue('4.0000')
  await expect(dialog.getByText(/Received 4 KARTON — prefilled for partial delivery\./)).toBeVisible()
})

test('shows tier/MOQ preview and sends gross-margin and discount inputs for a new offer', async ({
  page,
}) => {
  const priceBodies: Record<string, unknown>[] = []
  const priceResponse = {
    offer: {
      total_net: '506.25',
      total_vat: '96.19',
      total_gross: '602.44',
      lines: [
        {
          id: OFFER_LINE_1,
          offer_id: null,
          position_number: '1',
          description: 'Müllsäcke 120L LDPE blau',
          tender_item_id: ITEM_ID,
          supplier_quote_line_id: null,
          quantity: '50.0000',
          unit: 'KARTON',
          cost_unit_price_net: '9.0000',
          margin_rate: '0.2000',
          margin_mode: 'gross',
          discount_rate: '0.1900',
          unit_price_net: '10.1250',
          total_net: '506.25',
          vat_rate: '0.1900',
        },
      ],
    },
    warnings: [],
    line_previews: [
      {
        position_number: '1',
        description: 'Müllsäcke 120L LDPE blau',
        tender_item_id: ITEM_ID,
        supplier_quote_line_id: '77777777-7777-4777-8777-777777777777',
        requested_quantity: '10.0000',
        billed_quantity: '50.0000',
        applied_tier_quantity: '50.0000',
        cost_unit_price_net: '9.0000',
        unit_price_net: '10.1250',
        moq: '50.0000',
        pack_size: null,
        margin_mode: 'gross',
        discount_rate: '0.1900',
      },
    ],
  }

  await mockTenderWorkspace(page, {
    quotes: () => [],
    onPrice: (body) => priceBodies.push(body),
    priceResponse: () => priceResponse,
  })

  await login(page, fixtures.sales)
  await page.goto(`/tenders?tender=${TENDER_ID}`)
  const tenderSheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(tenderSheet).toBeVisible()
  await tenderSheet.getByRole('button', { name: 'Create offer' }).click()
  const offerDialog = page.getByRole('dialog', { name: /Create offer for MAN-P7C-0001/ })
  await expect(offerDialog).toBeVisible()
  await offerDialog.getByLabel(/Supplier cost net for position/).fill('10.0000')
  await offerDialog.getByRole('combobox', { name: 'Pricing mode' }).click()
  await page.getByRole('option', { name: 'Gross margin' }).click()
  await offerDialog.locator('#offer-margin').fill('20')
  await offerDialog.locator('#offer-discount').fill('10')
  await offerDialog.getByLabel('Discount override for 1').fill('10')
  await offerDialog
    .getByLabel('Round quantities to MOQ / pack size from the selected supplier quote')
    .check()

  await expect(offerDialog.getByText(/Tier from 50/)).toBeVisible()
  await expect(offerDialog.getByText(/MOQ-rounded \(MOQ 50\)/)).toBeVisible()
  type LatestBody = {
    offer_request: {
      margin_mode: string
      margin_rate: string
      discount_rate: string
      round_to_moq: boolean
      line_overrides: { tender_item_id: string; discount_rate?: string }[]
    }
  }
  await expect
    .poll(() => {
      const latest = priceBodies.at(-1) as LatestBody | undefined
      return (
        latest?.offer_request.margin_mode === 'gross' &&
        latest.offer_request.margin_rate === '0.2000' &&
        latest.offer_request.discount_rate === '0.1000' &&
        latest.offer_request.round_to_moq === true &&
        JSON.stringify(latest.offer_request.line_overrides) ===
          JSON.stringify([{ tender_item_id: ITEM_ID, discount_rate: '0.1000' }])
      )
    })
    .toBe(true)
  const latest = priceBodies.at(-1) as LatestBody
  expect(latest.offer_request.margin_mode).toBe('gross')
  expect(latest.offer_request.margin_rate).toBe('0.2000')
  expect(latest.offer_request.discount_rate).toBe('0.1000')
  expect(latest.offer_request.round_to_moq).toBe(true)
  expect(latest.offer_request.line_overrides).toEqual([
    { tender_item_id: ITEM_ID, discount_rate: '0.1000' },
  ])
})

test('edits draft unit price and adds/removes draft offer lines', async ({ page }) => {
  const offer = buildOffer()
  const patchBodies: Record<string, unknown>[] = []

  await page.route('**/api/v1/offers**', async (route: Route) => {
    const request = route.request()
    const method = request.method()
    const parts = new URL(request.url()).pathname.split('/').filter(Boolean)
    const offerId = parts[3]
    const action = parts[4]
    if (method === 'GET' && parts.join('/') === 'api/v1/offers') {
      await route.fulfill({
        status: 200,
        json: { offers: [offer], count: 1, limit: 25, offset: 0 },
      })
      return
    }
    if (method === 'PATCH' && offerId === OFFER_ID && action === undefined) {
      const body = request.postDataJSON() as Record<string, unknown>
      patchBodies.push(body)
      await route.fulfill({
        status: 200,
        json: {
          offer: { ...offer, customer_name: body['customer_name'] ?? offer.customer_name },
          vat_breakdown: [{ rate: '0.19', taxable_amount: '172.50', tax_amount: '32.78' }],
        },
      })
      return
    }
    if (method === 'GET' && offerId === OFFER_ID && action === undefined) {
      await route.fulfill({
        status: 200,
        json: {
          offer,
          vat_breakdown: [{ rate: '0.19', taxable_amount: '172.50', tax_amount: '32.78' }],
        },
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked offer request' } })
  })

  await login(page, fixtures.admin)
  await page.goto('/offers')
  const row = page.getByRole('row', { name: /AN-P7C-DRAFT/ })
  await expect(row).toBeVisible()
  await row.getByRole('button', { name: 'Edit draft offer AN-P7C-DRAFT' }).click()
  const dialog = page.getByRole('dialog', { name: 'Edit draft offer AN-P7C-DRAFT' })
  await expect(dialog).toBeVisible()

  await dialog.getByLabel('Unit price for 1.1').fill('13.0000')
  await dialog.getByRole('button', { name: 'Remove line 1.2' }).click()
  await dialog.getByRole('button', { name: 'Add line' }).click()
  await dialog.getByLabel('Position for new line 2').fill('2.1')
  await dialog.getByLabel('Description for new line 2').fill('Papierhandtücher')
  await dialog.getByLabel('Quantity for 2.1').fill('5')
  await dialog.getByLabel('Cost for new line 2').fill('20.00')
  await dialog.getByLabel('Margin for 2.1').fill('20.00')
  await dialog.getByLabel('VAT for 2.1').fill('7.00')
  await dialog.getByRole('button', { name: 'Save draft' }).click()

  await expect.poll(() => patchBodies.length).toBe(1)
  const body = patchBodies[0] as {
    lines: Record<string, unknown>[]
    remove_line_ids: string[]
    add_lines: Record<string, unknown>[]
  }
  expect(body.lines).toEqual([
    {
      line_id: OFFER_LINE_1,
      position_number: '1.1',
      margin_mode: 'markup',
      vat_rate: '0.1900',
      quantity: '10.0000',
      unit_price_net: '13.0000',
    },
  ])
  expect(body.remove_line_ids).toEqual([OFFER_LINE_2])
  expect(body.add_lines).toEqual([
    {
      position_number: '2.1',
      description: 'Papierhandtücher',
      quantity: '5.0000',
      unit: 'STUECK',
      cost_unit_price_net: '20.0000',
      margin_rate: '0.2000',
      margin_mode: 'markup',
      discount_rate: '0.0000',
      vat_rate: '0.0700',
    },
  ])
  await expect(dialog).toBeHidden()
})

test('prefills match unit/description and validates manual supplier quote lines', async ({
  page,
}) => {
  let postedBody: Record<string, unknown> | null = null
  const candidate = {
    catalog_article_id: '76666666-6666-4666-8666-666666666661',
    supplier_id: '75555555-5555-4555-8555-555555555555',
    supplier_name: 'Hygiene Gross GmbH',
    article_number: 'ART-PREFILL-1',
    description: 'Premium Nitrilhandschuhe blau Größe M',
    unit: 'KARTON',
    unit_price_net: '21.0000',
    pack_size: 64,
    moq: '5.0000',
    score: 0.93,
    lexical_score: 0.82,
    semantic_score: 0.95,
    matched_attributes: ['material', 'colour', 'glove_size', 'unit'],
    reasons: ['lexical', 'semantic'],
    tender_item_id: ITEM_ID,
    lot_number: null,
  }
  await mockTenderWorkspace(page, {
    quotes: () => [],
    onPostQuote: (body) => {
      postedBody = body
    },
  })
  await page.route(`**/api/v1/tenders/${TENDER_ID}/match`, async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        tender_id: TENDER_ID,
        matches: { '1': [candidate] },
        match_groups: [
          {
            position_number: '1',
            lot_number: null,
            tender_item_id: ITEM_ID,
            matches: [candidate],
          },
        ],
      },
    })
  })

  await login(page, fixtures.sales)
  await page.goto(`/tenders?tender=${TENDER_ID}`)
  const tenderSheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(tenderSheet).toBeVisible()
  await tenderSheet.getByRole('button', { name: 'Run match' }).click()
  await expect(tenderSheet.getByText('Unit Karton')).toBeVisible()
  await tenderSheet.getByRole('button', { name: 'Use match for position 1' }).click()

  const dialog = page.getByRole('dialog', { name: 'Add supplier quote' })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByText('Premium Nitrilhandschuhe blau Größe M')).toBeVisible()
  await expect(dialog.getByText('Prefilled from catalogue match')).toBeVisible()
  await expect(dialog.getByRole('combobox', { name: 'Supplier unit for position 1' })).toContainText(
    'Karton',
  )

  await dialog.getByLabel('Include position 1').uncheck()
  await dialog.getByRole('button', { name: 'Save supplier quote' }).click()
  await expect(
    dialog.getByText('Include at least one tender position with a valid positive price.'),
  ).toBeVisible()
  expect(postedBody).toBeNull()

  await dialog.getByLabel('Include position 1').check()
  await dialog.getByLabel('MOQ for position 1').fill('abc')
  await dialog.getByLabel('Pack size for position 1').fill('2.5')
  await dialog.getByLabel('Volume tiers for position 1').fill('10=5, 10=4')
  await dialog.getByLabel('Delivery days for position 1').fill('400')
  await dialog.getByRole('button', { name: 'Save supplier quote' }).click()
  await expect(dialog.getByText('Enter a positive MOQ with up to four decimals.')).toBeVisible()
  await expect(dialog.getByText('Pack size must be a whole number between 1 and 1,000,000.')).toBeVisible()
  await expect(
    dialog.getByText('Tier quantities must be strictly increasing without duplicates.'),
  ).toBeVisible()
  await expect(dialog.getByText('Delivery days must be a whole number between 0 and 365.')).toBeVisible()
  expect(postedBody).toBeNull()

  await dialog.getByLabel('MOQ for position 1').fill('5')
  await dialog.getByLabel('Pack size for position 1').fill('64')
  await dialog.getByLabel('Volume tiers for position 1').fill('10=20.00, 50=18.00')
  await dialog.getByLabel('Delivery days for position 1').fill('5')
  await dialog.getByLabel('Units per carton for position 1').fill('24')
  await dialog.getByLabel('Cartons per palette for position 1').fill('20')
  await dialog.getByRole('button', { name: 'Save supplier quote' }).click()

  await expect.poll(() => postedBody).not.toBeNull()
  const body = postedBody as {
    lines: Record<string, unknown>[]
  }
  expect(body.lines).toHaveLength(1)
  const line = body.lines[0]!
  expect(line['description']).toBe('Premium Nitrilhandschuhe blau Größe M')
  expect(line['unit']).toBe('KARTON')
  expect(line['unit_price_net']).toBe('21.0000')
  expect(line['moq']).toBe('5.0000')
  expect(line['pack_size']).toBe(64)
  expect(line['delivery_days']).toBe(5)
  expect(line['volume_tiers']).toEqual([
    { min_quantity: '10.0000', unit_price_net: '20.0000' },
    { min_quantity: '50.0000', unit_price_net: '18.0000' },
  ])
  expect(line['attributes']).toEqual({ units_per_carton: 24, cartons_per_palette: 20 })
})

test('maps unmapped quote lines and adds lines with tender positions', async ({ page }) => {
  const quote = buildQuote()
  quote.lines.push({
    ...quote.lines[0]!,
    id: '72222222-2222-4222-8222-222222222223',
    line_number: 2,
    description: 'Unmapped supplier line',
    tender_item_id: null as unknown as string,
    attributes: {},
  })
  let patchedBody: Record<string, unknown> | null = null

  await mockTenderWorkspace(page, {
    quotes: () => [quote],
    onPatchQuote: (body) => {
      patchedBody = body
    },
  })

  await login(page, fixtures.sales)
  await page.goto(`/tenders?tender=${TENDER_ID}`)
  const tenderSheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(tenderSheet).toBeVisible()
  await tenderSheet
    .getByRole('button', { name: 'View details for Deiss Hygiene GmbH EMAIL-Q-P7C' })
    .click()
  const quoteSheet = page.getByRole('dialog', { name: /Supplier quote/ })
  await expect(quoteSheet).toBeVisible()
  await expect(quoteSheet.getByText('Pos. 1')).toBeVisible()
  await expect(quoteSheet.getByText('Müllsäcke 120L LDPE blau').first()).toBeVisible()
  await expect(quoteSheet.getByText('Unmapped', { exact: true })).toBeVisible()

  await quoteSheet.getByRole('button', { name: 'Edit quote' }).click()
  const editDialog = page.getByRole('dialog', { name: 'Edit supplier quote' })
  await expect(editDialog).toBeVisible()
  await editDialog.getByLabel('Tender position for position 2').click()
  await page.getByRole('option', { name: /1 · Müllsäcke 120L LDPE blau/ }).click()
  const unitsCarton = editDialog.getByLabel('Units per carton for position 2')
  await unitsCarton.fill('2.5')
  await unitsCarton.blur()
  await expect(unitsCarton).toHaveAttribute('aria-invalid', 'true')
  await expect(editDialog.getByText(/Units per carton must be a whole number/)).toBeVisible()
  await unitsCarton.fill('24')
  await editDialog.getByLabel('Cartons per palette for position 2').fill('20')

  await editDialog.getByRole('button', { name: 'Add line' }).click()
  await editDialog.getByLabel('Description for position 3').fill('Added supplier line')
  await editDialog.getByLabel('Quantity for position 3').fill('2')
  await editDialog.getByLabel('Unit price for position 3').fill('12.50')
  await editDialog.getByRole('button', { name: 'Save changes' }).click()

  await expect.poll(() => patchedBody).not.toBeNull()
  const lines = (patchedBody as { lines: Record<string, unknown>[] }).lines
  expect(lines).toHaveLength(3)
  expect(lines[1]!['tender_item_id']).toBe(ITEM_ID)
  expect(lines[1]!['attributes']).toEqual({ units_per_carton: 24, cartons_per_palette: 20 })
  expect(lines[2]!['description']).toBe('Added supplier line')
  expect(lines[2]!['line_number']).toBe(3)
  expect(lines[2]!['unit_price_net']).toBe('12.5000')
})
