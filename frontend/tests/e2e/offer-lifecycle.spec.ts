import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

interface MockLine {
  id: string
  position_number: string
  description: string
  quantity: string
  unit: string
  cost_unit_price_net: string
  margin_rate: string
  unit_price_net: string
  total_net: string
  vat_rate: string
}

interface MockOffer {
  id: string
  offer_number: string
  customer_name: string
  customer_contact_email: string | null
  customer_reference: string | null
  status: 'DRAFT' | 'APPROVED' | 'SENT' | 'ACCEPTED'
  currency: 'EUR'
  lines: MockLine[]
  margin_rate: string
  total_net: string
  vat_rate: string
  total_vat: string
  total_gross: string
  valid_until: string
  owner: string
  approved_by: string | null
  approved_at: string | null
  ed25519_approval_signature: string | null
  supplier_id: string | null
  supplier_name: string | null
  supplier_email: string | null
  source_email_id: string | null
  source_email_subject: string | null
  invoice_artifacts: Record<string, unknown>
  gaeb_export_path: string | null
  erpnext_quotation_name: string | null
  payment_terms: string | null
  delivery_terms: string | null
  notes: string | null
  created_at: string
  updated_at: string
}

const DRAFT_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
const APPROVED_ID = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'

function makeLine(): MockLine {
  return {
    id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
    position_number: '1.1',
    description: 'Nitrilhandschuhe blau Gr. M',
    quantity: '10.0000',
    unit: 'KARTON',
    cost_unit_price_net: '10.0000',
    margin_rate: '0.1500',
    unit_price_net: '11.5000',
    total_net: '115.00',
    vat_rate: '0.1900',
  }
}

function makeOffer(overrides: Partial<MockOffer>): MockOffer {
  return {
    id: DRAFT_ID,
    offer_number: 'AN-E2E-DRAFT',
    customer_name: 'Stadt Muster',
    customer_contact_email: 'einkauf@example.com',
    customer_reference: 'TENDER-E2E-1',
    status: 'DRAFT',
    currency: 'EUR',
    lines: [makeLine()],
    margin_rate: '0.1500',
    total_net: '115.00',
    vat_rate: '0.1900',
    total_vat: '21.85',
    total_gross: '136.85',
    valid_until: '2026-12-31',
    owner: 'e2e-admin',
    approved_by: null,
    approved_at: null,
    ed25519_approval_signature: null,
    supplier_id: null,
    supplier_name: null,
    supplier_email: null,
    source_email_id: null,
    source_email_subject: null,
    invoice_artifacts: {},
    gaeb_export_path: null,
    erpnext_quotation_name: null,
    payment_terms: null,
    delivery_terms: null,
    notes: null,
    created_at: '2026-01-02T09:00:00Z',
    updated_at: '2026-01-02T09:00:00Z',
    ...overrides,
  }
}

test('edits and deletes a draft offer, downloads the PDF, sends it and marks it won', async ({
  page,
}) => {
  const draft = makeOffer({})
  const approved = makeOffer({
    id: APPROVED_ID,
    offer_number: 'AN-E2E-APPROVED',
    customer_name: 'Hotel Wolfsburg',
    customer_contact_email: 'einkauf@hotel-wolfsburg.de',
    status: 'APPROVED',
    approved_by: 'e2e-approver',
    approved_at: '2026-01-03T09:00:00Z',
    ed25519_approval_signature: 'c2lnbmF0dXJl',
    total_gross: '136.85',
  })

  const offers = new Map<string, MockOffer>([
    [draft.id, draft],
    [approved.id, approved],
  ])
  const patchBodies: Record<string, unknown>[] = []
  const sendBodies: Record<string, unknown>[] = []
  const statusBodies: Record<string, unknown>[] = []
  const deleted: string[] = []
  let pdfRequests = 0

  const winCount = (): number =>
    [...offers.values()].filter((offer) => offer.status === 'ACCEPTED').length

  await page.route('**/api/v1/offers**', async (route) => {
    const request = route.request()
    const method = request.method()
    const parts = new URL(request.url()).pathname.split('/').filter(Boolean)
    const offerId = parts[3]
    const action = parts[4]
    const base = '/api/v1/offers'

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
          vat_breakdown: [
            { rate: '0.19', taxable_amount: offer?.total_net ?? '0.00', tax_amount: offer?.total_vat ?? '0.00' },
          ],
        },
      })
      return
    }

    if (method === 'GET' && offerId !== undefined && action === 'pdf') {
      pdfRequests += 1
      await route.fulfill({
        status: 200,
        headers: {
          'Content-Type': 'application/pdf',
          'Content-Disposition': `attachment; filename="Angebot-${offers.get(offerId)?.offer_number ?? 'offer'}.pdf"`,
          'Cache-Control': 'no-store',
        },
        body: Buffer.from('%PDF-1.4\n% Yasmina Angebot E2E\n%%EOF\n'),
      })
      return
    }

    if (method === 'PATCH' && offerId !== undefined) {
      const body = request.postDataJSON() as {
        customer_name?: string
        lines?: { margin_rate?: string; vat_rate?: string; quantity?: string }[]
      }
      patchBodies.push(body)
      const current = offers.get(offerId)
      if (current === undefined) {
        await route.fulfill({ status: 404, json: { detail: 'offer not found' } })
        return
      }
      const edit = body.lines?.[0]
      const updated: MockOffer = {
        ...current,
        customer_name: body.customer_name ?? current.customer_name,
        lines: [
          {
            ...current.lines[0]!,
            quantity: edit?.quantity ?? current.lines[0]!.quantity,
            margin_rate: edit?.margin_rate ?? current.lines[0]!.margin_rate,
            vat_rate: edit?.vat_rate ?? current.lines[0]!.vat_rate,
            unit_price_net: '12.5000',
            total_net: '250.00',
          },
        ],
        total_net: '250.00',
        total_vat: '47.50',
        total_gross: '297.50',
        updated_at: '2026-01-04T09:00:00Z',
      }
      offers.set(offerId, updated)
      await route.fulfill({
        status: 200,
        json: {
          offer: updated,
          vat_breakdown: [{ rate: '0.19', taxable_amount: '250.00', tax_amount: '47.50' }],
        },
      })
      return
    }

    if (method === 'DELETE' && offerId !== undefined) {
      deleted.push(offerId)
      offers.delete(offerId)
      await route.fulfill({ status: 204 })
      return
    }

    if (method === 'POST' && offerId !== undefined && action === 'send') {
      const body = request.postDataJSON() as Record<string, unknown>
      sendBodies.push(body)
      const current = offers.get(offerId)
      if (current === undefined) {
        await route.fulfill({ status: 404, json: { detail: 'offer not found' } })
        return
      }
      const sent: MockOffer = { ...current, status: 'SENT', updated_at: '2026-01-05T09:00:00Z' }
      offers.set(offerId, sent)
      await route.fulfill({
        status: 200,
        json: {
          offer: sent,
          transport: body['transport'] ?? 'email',
          channel: body['transport'] === 'external' ? 'external' : 'smtp',
          recipient: current.customer_contact_email,
        },
      })
      return
    }

    if (method === 'POST' && offerId !== undefined && action === 'status') {
      const body = request.postDataJSON() as { status: MockOffer['status']; note?: string | null }
      statusBodies.push(body)
      const current = offers.get(offerId)
      if (current === undefined) {
        await route.fulfill({ status: 404, json: { detail: 'offer not found' } })
        return
      }
      const changed: MockOffer = { ...current, status: body.status }
      offers.set(offerId, changed)
      await route.fulfill({
        status: 200,
        json: {
          offer: changed,
          vat_breakdown: [
            {
              rate: '0.19',
              taxable_amount: changed.total_net,
              tax_amount: changed.total_vat,
            },
          ],
          tender_status: body.status === 'ACCEPTED' ? 'AWARDED' : null,
        },
      })
      return
    }

    await route.fulfill({ status: 404, json: { detail: `unmocked ${method} ${base}/${offerId ?? ''}` } })
  })

  await page.route('**/api/v1/reporting/**', async (route) => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/summary')) {
      await route.fulfill({
        status: 200,
        json: {
          kpis: {
            tenders: 1,
            offers: offers.size,
            pipeline_value: '136.85',
            won_offers: winCount(),
            win_rate: winCount() > 0 ? '1.0000' : null,
            gross_invoiced: '0.00',
            outstanding: '0.00',
            overdue_amount: '0.00',
            currency: 'EUR',
          },
          pipeline: [{ status: 'DRAFT', count: 0, total_net: '0.00' }],
          win_loss: {
            won_count: winCount(),
            lost_count: 0,
            won_value: winCount() > 0 ? '136.85' : '0.00',
            lost_value: '0.00',
            win_rate: winCount() > 0 ? '1.0000' : null,
          },
          conversion: {
            total_tenders: 1,
            tenders_with_offers: 1,
            tenders_with_accepted_offers: winCount() > 0 ? 1 : 0,
            offer_conversion_rate: '1.0000',
            tender_coverage_rate: '1.0000',
            tender_win_rate: winCount() > 0 ? '1.0000' : null,
          },
        },
      })
      return
    }
    if (path.endsWith('/margins')) {
      await route.fulfill({ status: 200, json: { customers: [], tenders: [], suppliers: [] } })
      return
    }
    await route.fulfill({
      status: 200,
      json: {
        buckets: [],
        invoice_count: 0,
        paid_total: '0.00',
        overdue_total: '0.00',
        outstanding_total: '0.00',
        currency: 'EUR',
      },
    })
  })

  await login(page, fixtures.admin)
  await page.goto('/offers')

  const draftRow = page.getByRole('row', { name: /AN-E2E-DRAFT/ })
  const approvedRow = page.getByRole('row', { name: /AN-E2E-APPROVED/ })
  await expect(draftRow).toBeVisible()
  await expect(approvedRow).toBeVisible()

  // Draft-only actions.
  await expect(draftRow.getByRole('button', { name: 'Edit draft offer AN-E2E-DRAFT' })).toBeVisible()
  await expect(
    draftRow.getByRole('button', { name: 'Delete draft offer AN-E2E-DRAFT' }),
  ).toBeVisible()
  await expect(draftRow.getByRole('button', { name: /Send offer/ })).toHaveCount(0)
  // Approved actions never expose draft editing or deletion.
  await expect(approvedRow.getByRole('button', { name: 'Send offer AN-E2E-APPROVED' })).toBeVisible()
  await expect(
    approvedRow.getByRole('button', { name: 'Mark offer AN-E2E-APPROVED won' }),
  ).toBeVisible()
  await expect(approvedRow.getByRole('button', { name: /Edit draft offer/ })).toHaveCount(0)
  await expect(approvedRow.getByRole('button', { name: /Delete draft offer/ })).toHaveCount(0)

  // Edit the draft with a recalculated margin, quantity and VAT.
  await draftRow.getByRole('button', { name: 'Edit draft offer AN-E2E-DRAFT' }).click()
  const editDialog = page.getByRole('dialog', { name: 'Edit draft offer AN-E2E-DRAFT' })
  await expect(editDialog).toBeVisible()
  await editDialog.getByLabel('Customer name').fill('Stadt Neu')
  await editDialog.getByLabel('Quantity for 1.1').fill('20')
  await editDialog.getByLabel('Margin for 1.1').fill('25.00')
  await editDialog.getByLabel('VAT for 1.1').fill('19.00')
  await editDialog.getByRole('button', { name: 'Save draft' }).click()

  await expect.poll(() => patchBodies.length).toBe(1)
  const patch = patchBodies[0]!
  expect(patch['customer_name']).toBe('Stadt Neu')
  expect(patch['freight_flat_net']).toBe('0.00')
  expect(patch['pallet_unit_net']).toBe('0.00')
  expect(patch['pallet_count']).toBe(0)
  expect(patch['lines']).toEqual([
    {
      line_id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
      position_number: '1.1',
      margin_mode: 'markup',
      margin_rate: '0.2500',
      vat_rate: '0.1900',
      quantity: '20',
    },
  ])
  await expect(page.getByText('Draft offer updated')).toBeVisible()
  await expect(editDialog).toBeHidden()

  const editedRow = page.getByRole('row', { name: /AN-E2E-DRAFT/ })
  await expect(editedRow.getByText('Stadt Neu')).toBeVisible()
  await expect(editedRow.getByText(/297,50/)).toBeVisible()

  // Delete the still-draft offer (no approval artifacts).
  await editedRow.getByRole('button', { name: 'Delete draft offer AN-E2E-DRAFT' }).click()
  const deleteDialog = page.getByRole('dialog', { name: 'Delete draft offer AN-E2E-DRAFT?' })
  await expect(deleteDialog).toBeVisible()
  await deleteDialog.getByRole('button', { name: 'Delete draft' }).click()
  await expect.poll(() => deleted.length).toBe(1)
  expect(deleted[0]).toBe(DRAFT_ID)
  await expect(page.getByText('Draft offer deleted')).toBeVisible()
  await expect(deleteDialog).toBeHidden()
  await expect(page.getByRole('row', { name: /AN-E2E-DRAFT/ })).toHaveCount(0)

  // Download the branded Angebot PDF for the approved offer.
  const pdfDownload = page.waitForEvent('download')
  await approvedRow.getByRole('button', { name: 'Download Angebot PDF for AN-E2E-APPROVED' }).click()
  const download = await pdfDownload
  expect(download.suggestedFilename()).toBe('Angebot-AN-E2E-APPROVED.pdf')
  expect(pdfRequests).toBe(1)
  await expect(page.getByText('Angebot PDF downloaded')).toBeVisible()

  // Send the approved offer through an external portal submission.
  await approvedRow.getByRole('button', { name: 'Send offer AN-E2E-APPROVED' }).click()
  const sendDialog = page.getByRole('dialog', { name: 'Send Angebot AN-E2E-APPROVED' })
  await expect(sendDialog).toBeVisible()
  await sendDialog.getByRole('combobox', { name: 'Transport' }).click()
  await page.getByRole('option', { name: 'External portal submission' }).click()
  await sendDialog.getByRole('button', { name: 'Mark as sent' }).click()
  await expect.poll(() => sendBodies.length).toBe(1)
  expect(sendBodies[0]).toMatchObject({ transport: 'external' })
  await expect(page.getByText('Offer marked as sent')).toBeVisible()

  const sentRow = page.getByRole('row', { name: /AN-E2E-APPROVED/ })
  await expect(sentRow.getByText('Sent', { exact: true })).toBeVisible()
  await expect(sentRow.getByRole('button', { name: /Send offer/ })).toHaveCount(0)

  // Mark the sent offer as Won and confirm reporting reflects the win.
  await sentRow.getByRole('button', { name: 'Mark offer AN-E2E-APPROVED won' }).click()
  const wonDialog = page.getByRole('dialog', { name: 'Mark offer as Won' })
  await expect(wonDialog).toBeVisible()
  await wonDialog.getByLabel('Note (optional)').fill('Kunde bestätigt per E-Mail')
  await wonDialog.getByRole('button', { name: 'Mark offer as Won' }).click()
  await expect.poll(() => statusBodies.length).toBe(1)
  expect(statusBodies[0]).toEqual({ status: 'ACCEPTED', note: 'Kunde bestätigt per E-Mail' })
  await expect(page.getByText('Mark offer as Won').last()).toBeVisible()
  const wonRow = page.getByRole('row', { name: /AN-E2E-APPROVED/ })
  await expect(wonRow.getByText('Accepted', { exact: true })).toBeVisible()

  await page.getByRole('link', { name: 'Reporting', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Reporting', level: 1 })).toBeVisible()
  await expect(
    page.getByRole('img', { name: 'Won 1 offers; lost 0 offers' }),
  ).toBeVisible()
})
