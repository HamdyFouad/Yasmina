import { expect, test, type Route } from '@playwright/test'

import { fixtures, login } from './fixtures'

const DRAFT_ID = '81111111-1111-4111-8111-111111111111'
const RETURNED_ID = '82222222-2222-4222-8222-222222222222'
const LINE_ID = '83333333-3333-4333-8333-333333333331'

function buildOffer(overrides: Record<string, unknown> = {}) {
  return {
    id: DRAFT_ID,
    offer_number: 'AN-P8B-DRAFT',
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
    status: 'DRAFT',
    currency: 'EUR',
    lines: [
      {
        id: LINE_ID,
        offer_id: DRAFT_ID,
        position_number: '1',
        description: 'Parity item',
        tender_item_id: null,
        supplier_quote_line_id: null,
        quantity: '2.0000',
        unit: 'STUECK',
        cost_unit_price_net: '150.0000',
        margin_rate: '0.2000',
        margin_mode: 'gross',
        discount_rate: '0.0000',
        unit_price_net: '187.5000',
        total_net: '375.00',
        vat_rate: '0.0700',
      },
    ],
    margin_rate: '0.2000',
    total_net: '375.00',
    vat_rate: '0.0700',
    total_vat: '26.25',
    total_gross: '401.25',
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
    created_at: '2026-01-02T09:00:00Z',
    updated_at: '2026-01-02T09:00:00Z',
    ...overrides,
  }
}

function vatBreakdown(offer: ReturnType<typeof buildOffer>) {
  return [
    {
      rate: offer.vat_rate,
      taxable_amount: offer.total_net,
      tax_amount: offer.total_vat,
    },
  ]
}

test('creates a standalone offer with percentages, gross margin, discounts, surcharges and live preview', async ({
  page,
}) => {
  let createdBody: Record<string, unknown> | null = null
  let createdOffer: ReturnType<typeof buildOffer> | null = null

  await page.route('**/api/v1/offers**', async (route: Route) => {
    const request = route.request()
    const method = request.method()
    const parts = new URL(request.url()).pathname.split('/').filter(Boolean)
    const offerId = parts[3]
    const action = parts[4]

    if (method === 'GET' && parts.join('/') === 'api/v1/offers') {
      const rows = createdOffer !== null ? [createdOffer] : []
      await route.fulfill({
        status: 200,
        json: { offers: rows, count: rows.length, limit: 25, offset: 0 },
      })
      return
    }
    if (method === 'POST' && parts.join('/') === 'api/v1/offers') {
      createdBody = request.postDataJSON() as Record<string, unknown>
      createdOffer = buildOffer({
        id: '84444444-4444-4444-8444-444444444444',
        offer_number: 'AN-P8B-CREATED',
        total_net: '355.63',
        total_vat: '24.89',
        total_gross: '380.52',
      })
      await route.fulfill({
        status: 201,
        json: { offer: createdOffer, vat_breakdown: vatBreakdown(createdOffer) },
      })
      return
    }
    if (method === 'GET' && offerId !== undefined && action === undefined) {
      const offer = createdOffer
      await route.fulfill({
        status: offer === null ? 404 : 200,
        json: {
          offer,
          vat_breakdown: offer !== null ? vatBreakdown(offer) : [],
        },
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: `unmocked ${method} ${parts.join('/')}` } })
  })

  await login(page, fixtures.admin)
  await page.goto('/offers')
  await page.getByRole('button', { name: 'New Offer' }).click()
  const dialog = page.getByRole('dialog', { name: 'Create standalone offer' })
  await expect(dialog).toBeVisible()

  await dialog.getByLabel('Customer name').fill('Standalone Parity GmbH')
  await dialog.getByLabel('Description 1').fill('Parity item')
  await dialog.getByLabel('Quantity 1').fill('2')
  await dialog.getByLabel('Cost 1').fill('150')
  await dialog.getByRole('combobox', { name: /Pricing mode/ }).click()
  await page.getByRole('option', { name: 'Gross margin' }).click()
  await dialog.getByLabel('Offer margin %').fill('20')
  await dialog.getByLabel('Offer discount %').fill('10')
  await dialog.getByRole('combobox', { name: 'Offer VAT %' }).click()
  await page.getByRole('option', { name: '7 %' }).click()
  await dialog.getByLabel('Freight flat net').fill('25')
  await dialog.getByLabel('Pallet unit net').fill('5')
  await dialog.getByLabel('Pallet count').fill('2')
  await dialog.getByLabel('Discount % 1').fill('5,00')

  await expect(dialog.getByText(/MOQ rounding/)).toHaveCount(0)
  await expect(dialog.getByTestId('offer-preview-net')).toContainText('355,63')
  await expect(dialog.getByTestId('offer-preview-gross')).toContainText('380,52')

  await dialog.getByRole('button', { name: 'Create draft offer' }).click()
  await expect.poll(() => createdBody).not.toBeNull()
  const body = createdBody as {
    margin_mode: string
    margin_rate: string
    discount_rate: string
    vat_rate: string
    freight_flat_net: string
    pallet_unit_net: string
    pallet_count: number
    lines: Record<string, unknown>[]
  }
  expect(body.margin_mode).toBe('gross')
  expect(body.margin_rate).toBe('0.2000')
  expect(body.discount_rate).toBe('0.1000')
  expect(body.vat_rate).toBe('0.0700')
  expect(body.freight_flat_net).toBe('25.00')
  expect(body.pallet_unit_net).toBe('5.00')
  expect(body.pallet_count).toBe(2)
  expect(body.lines).toEqual([
    {
      position_number: '1',
      description: 'Parity item',
      quantity: '2.0000',
      unit: 'STUECK',
      cost_unit_price_net: '150.0000',
      margin_mode: 'gross',
      margin_rate: '0.2000',
      discount_rate: '0.0500',
      vat_rate: '0.0700',
    },
  ])
  await expect(page.getByRole('dialog', { name: /Offer / })).toBeVisible()
})

test('submits a draft offer for approval and shows persisted return reason metadata', async ({
  page,
}) => {
  const offers = new Map<string, ReturnType<typeof buildOffer>>([
    [DRAFT_ID, buildOffer()],
    [
      RETURNED_ID,
      buildOffer({
        id: RETURNED_ID,
        offer_number: 'AN-P8B-RETURNED',
        customer_name: 'Returned Customer GmbH',
        rejection_reason: 'Margin below target',
        rejected_by: 'approver-user',
        rejected_at: '2026-01-03T09:00:00Z',
      }),
    ],
  ])
  const submitBodies: string[] = []

  await page.route('**/api/v1/offers**', async (route: Route) => {
    const request = route.request()
    const method = request.method()
    const parts = new URL(request.url()).pathname.split('/').filter(Boolean)
    const offerId = parts[3]
    const action = parts[4]
    if (method === 'GET' && parts.join('/') === 'api/v1/offers') {
      const rows = [...offers.values()]
      await route.fulfill({
        status: 200,
        json: { offers: rows, count: rows.length, limit: 25, offset: 0 },
      })
      return
    }
    if (method === 'GET' && offerId !== undefined && action === undefined) {
      const offer = offers.get(offerId)
      await route.fulfill({
        status: offer === undefined ? 404 : 200,
        json: {
          offer,
          vat_breakdown: offer !== undefined ? vatBreakdown(offer) : [],
        },
      })
      return
    }
    if (method === 'POST' && offerId !== undefined && action === 'submit') {
      const current = offers.get(offerId)
      if (current === undefined) {
        await route.fulfill({ status: 404, json: { detail: 'offer not found' } })
        return
      }
      submitBodies.push(offerId)
      const updated = {
        ...current,
        status: 'PENDING_APPROVAL',
        rejection_reason: null,
        rejected_by: null,
        rejected_at: null,
      }
      offers.set(offerId, updated)
      await route.fulfill({
        status: 200,
        json: { offer: updated, vat_breakdown: vatBreakdown(updated) },
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: `unmocked ${method} ${parts.join('/')}` } })
  })

  await login(page, fixtures.admin)
  await page.goto('/offers')
  const draftRow = page.getByRole('row', { name: /AN-P8B-DRAFT/ })
  await expect(draftRow).toBeVisible()
  await expect(draftRow.getByRole('button', { name: 'Submit for Approval' })).toBeVisible()
  await draftRow.getByRole('button', { name: 'Submit for Approval' }).click()
  await expect.poll(() => submitBodies).toEqual([DRAFT_ID])
  await expect(page.getByText('Offer AN-P8B-DRAFT submitted for approval')).toBeVisible()
  await expect(draftRow.getByRole('button', { name: 'Submit for Approval' })).toHaveCount(0)

  const returnedRow = page.getByRole('row', { name: /AN-P8B-RETURNED/ })
  await returnedRow.getByRole('button', { name: /View details for AN-P8B-RETURNED/ }).click()
  const detailSheet = page.getByRole('dialog', { name: /Offer AN-P8B-RETURNED/ })
  await expect(detailSheet).toBeVisible()
  await expect(detailSheet.getByText('Rejection / Return Reason')).toBeVisible()
  await expect(detailSheet.getByText('Margin below target')).toBeVisible()
  await expect(detailSheet.getByText('approver-user')).toBeVisible()
  await expect(detailSheet.getByText(/Rejected at/)).toBeVisible()
})
