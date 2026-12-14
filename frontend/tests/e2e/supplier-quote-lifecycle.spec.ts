import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

const TENDER_ID = '55555555-5555-4555-8555-555555555555'
const ITEM_ID = '55555555-5555-4555-8555-555555555556'
const QUOTE_ID = '66666666-6666-4666-8666-666666666661'
const QUOTE_LINE_ID = '66666666-6666-4666-8666-666666666662'

function buildTender() {
  return {
    id: TENDER_ID,
    tender_number: 'MAN-QUOTE-H3',
    title: 'Supplier quote lifecycle tender',
    description: 'Tender used to verify supplier quote controls',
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
    supplier_id: '77777777-7777-4777-8777-777777777777',
    supplier_name: 'Deiss Hygiene GmbH',
    supplier_contact_email: 'sales@deiss-example.de',
    quote_reference: 'EMAIL-Q-901',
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
        quantity: '100.0000',
        unit: 'KARTON',
        unit_price_net: '18.5000',
        moq: '10.0000',
        tiers: [],
        pack_size: null,
        gtin: null,
        delivery_days: 5,
        notes: 'Initial quote',
        attributes: {},
        is_accepted: false,
        accepted_at: null,
      },
    ],
    total_net: '1850.00',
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

test('supplier quote drawer edits, rejects and deletes a quote line-by-line', async ({ page }) => {
  const tender = buildTender()
  let quote = buildQuote()
  let deleted = false
  let patchedBody: Record<string, unknown> | null = null
  let rejectedBody: Record<string, unknown> | null = null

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
    await route.fulfill({
      status: 200,
      json: {
        quotes: deleted ? [] : [quote],
        count: deleted ? 0 : 1,
        limit: 50,
        offset: 0,
      },
    })
  })
  await page.route('**/api/v1/supplier-quotes/*/accept', async (route) => {
    quote = { ...quote, status: 'ACCEPTED', accepted_at: '2026-12-12T12:00:00Z' }
    await route.fulfill({ status: 200, json: { quote } })
  })
  await page.route('**/api/v1/supplier-quotes/*/reject', async (route) => {
    rejectedBody = route.request().postDataJSON() as Record<string, unknown>
    quote = { ...quote, status: 'REJECTED' }
    await route.fulfill({ status: 200, json: { quote } })
  })
  await page.route(`**/api/v1/supplier-quotes/${QUOTE_ID}`, async (route) => {
    const method = route.request().method()
    if (method === 'GET') {
      await route.fulfill({ status: 200, json: { quote } })
      return
    }
    if (method === 'PATCH') {
      patchedBody = route.request().postDataJSON() as Record<string, unknown>
      const lines = patchedBody.lines as {
        line_number: number
        description: string
        quantity: string
        unit: string
        unit_price_net: string
        notes?: string | null
      }[]
      quote = {
        ...quote,
        ...(patchedBody.supplier_contact_email as string | null
          ? { supplier_contact_email: patchedBody.supplier_contact_email as string }
          : {}),
        ...(patchedBody.currency ? { currency: patchedBody.currency as string } : {}),
        ...(patchedBody.notes !== undefined
          ? { notes: patchedBody.notes as string | null }
          : {}),
        lines: lines.map((line) => ({
          ...quote.lines[0],
          line_number: line.line_number,
          description: line.description,
          quantity: line.quantity,
          unit: line.unit,
          unit_price_net: line.unit_price_net,
          notes: line.notes ?? null,
        })),
        total_net: (
          Number.parseFloat(lines[0]?.quantity ?? '0') *
          Number.parseFloat(lines[0]?.unit_price_net ?? '0')
        ).toFixed(2),
      }
      await route.fulfill({ status: 200, json: { quote } })
      return
    }
    if (method === 'DELETE') {
      deleted = true
      await route.fulfill({ status: 204, body: '' })
      return
    }
    await route.fallback()
  })

  await login(page, fixtures.sales)
  await page.goto(`/tenders?tender=${TENDER_ID}`)
  const tenderSheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(tenderSheet).toBeVisible()
  await expect(tenderSheet.getByText('Deiss Hygiene GmbH')).toBeVisible()

  await tenderSheet
    .getByRole('button', { name: 'View details for Deiss Hygiene GmbH EMAIL-Q-901' })
    .click()
  const quoteSheet = page.getByRole('dialog', { name: /Supplier quote/ })
  await expect(quoteSheet).toBeVisible()
  await expect(quoteSheet.getByText('Initial header note')).toBeVisible()
  await expect(quoteSheet.getByText('Initial quote')).toBeVisible()
  await expect(quoteSheet.getByText('1.850,00 €').first()).toBeVisible()

  await quoteSheet.getByRole('button', { name: 'Edit quote' }).click()
  const editDialog = page.getByRole('dialog', { name: 'Edit supplier quote' })
  await expect(editDialog).toBeVisible()
  await editDialog.getByLabel('Quote notes').fill('Updated header note')
  await editDialog.getByLabel('Unit price for position 1').fill('21.0000')
  await editDialog.getByLabel('Notes for position 1').fill('Corrected unit price')
  await editDialog.getByRole('button', { name: 'Save changes' }).click()
  await expect.poll(() => patchedBody).not.toBeNull()
  expect((patchedBody as { currency: string }).currency).toBe('EUR')
  expect((patchedBody as { notes: string }).notes).toBe('Updated header note')
  expect((patchedBody as { lines: { unit_price_net: string }[] }).lines[0]?.unit_price_net).toBe(
    '21.0000',
  )
  await expect(quoteSheet.getByText('2.100,00 €').first()).toBeVisible()
  await expect(quoteSheet.getByText('Updated header note')).toBeVisible()
  await expect(quoteSheet.getByText('Corrected unit price')).toBeVisible()

  await quoteSheet.getByRole('button', { name: 'Reject quote' }).click()
  const rejectDialog = page.getByRole('dialog', { name: 'Reject supplier quote' })
  await expect(rejectDialog).toBeVisible()
  await rejectDialog.getByLabel('Rejection reason (optional)').fill('Too expensive')
  await rejectDialog.getByRole('button', { name: 'Confirm rejection' }).click()
  await expect.poll(() => rejectedBody).not.toBeNull()
  expect((rejectedBody as { reason: string }).reason).toBe('Too expensive')
  await expect(quoteSheet.getByText('REJECTED').first()).toBeVisible()

  await quoteSheet.getByRole('button', { name: 'Delete quote' }).click()
  const deleteDialog = page.getByRole('dialog', { name: 'Delete supplier quote' })
  await expect(deleteDialog).toBeVisible()
  await deleteDialog.getByRole('button', { name: 'Confirm deletion' }).click()
  await expect(quoteSheet).toBeHidden()
  await expect(tenderSheet.getByText('No supplier quotes yet')).toBeVisible()
})
