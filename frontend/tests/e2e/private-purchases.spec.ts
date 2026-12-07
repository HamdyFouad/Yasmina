import { expect, test, type Route } from '@playwright/test'

import { fixtures, login } from './fixtures'

const OPPORTUNITY_ID = '11111111-1111-4111-8111-111111111111'

function privateOpportunity(overrides: Record<string, unknown> = {}) {
  return {
    id: OPPORTUNITY_ID,
    record_type: 'private_rfp',
    source_domain: 'klinik-beispiel.de',
    source_url: 'https://klinik-beispiel.de/einkauf/hygiene',
    source_label: 'klinik-beispiel.de',
    company_name: 'Klinik Beispiel GmbH',
    company_type: 'hospitality_healthcare',
    title: 'Hygieneartikel und Müllsäcke für Klinikstandorte',
    description: 'Private Ausschreibung für Hygieneartikel, Müllsäcke und Reinigungsmittel.',
    street: 'Musterstraße 12',
    postal_code: '80331',
    city: 'München',
    bundesland: 'Bayern',
    country: 'DE',
    contact_email: 'einkauf@klinik-beispiel.de',
    contact_phone: '+49 89 123456',
    website: 'https://klinik-beispiel.de',
    portal_registration_url: 'https://klinik-beispiel.de/lieferantenportal',
    cpv_categories: ['waste_bags', 'hygiene_paper'],
    cpv_codes: ['19640000', '39830000'],
    matched_keywords: ['müllsäcke', 'hygiene'],
    deadline_date: '2026-04-15',
    estimated_volume_net: '250000.00',
    currency: 'EUR',
    status: 'new',
    linked_supplier_id: null,
    linked_customer_id: null,
    outreach_draft_json: null,
    raw_metadata: {},
    discovered_at: '2026-03-01T09:00:00Z',
    created_at: '2026-03-01T09:00:00Z',
    updated_at: '2026-03-01T09:00:00Z',
    ...overrides,
  }
}

const SUPPLIER = privateOpportunity({
  id: '22222222-2222-4222-8222-222222222222',
  record_type: 'private_supplier',
  source_domain: 'supplier-gmbh.de',
  source_url: 'https://supplier-gmbh.de/grosshandel',
  source_label: 'supplier-gmbh.de',
  company_name: 'Supplier GmbH',
  company_type: 'wholesaler',
  title: 'Großhandel für Reinigungsmittel',
  bundesland: 'Hamburg',
  city: 'Hamburg',
  cpv_categories: ['cleaning_products'],
  cpv_codes: ['39830000'],
  matched_keywords: ['großhandel'],
})

function listPayload(url: URL) {
  const type = url.searchParams.get('record_type')
  const rows =
    type === 'private_supplier'
      ? [SUPPLIER]
      : type === 'buyer'
        ? [privateOpportunity()]
        : [privateOpportunity(), SUPPLIER]
  return {
    opportunities: rows,
    count: rows.length,
    limit: 100,
    offset: 0,
    stats: {
      total: 2,
      private_rfp: 1,
      corporate_buyer_portal: 0,
      private_supplier: 1,
      buyer_portals: 1,
      top_bundeslaender: [{ bundesland: 'Bayern', count: 1 }],
    },
    filters: {},
  }
}

test('private purchases: CPV discovery, filters, promotion and draft-only outreach', async ({
  page,
}) => {
  await login(page, fixtures.admin)

  const discoveryBodies: Record<string, unknown>[] = []
  const listUrls: string[] = []
  let draftSaved = 0

  await page.route('**/api/v1/private-purchases**', async (route: Route) => {
    const request = route.request()
    const url = new URL(request.url())
    const method = request.method()
    const path = url.pathname

    if (path.endsWith('/discover')) {
      discoveryBodies.push(request.postDataJSON() as Record<string, unknown>)
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          queries: ['test query'],
          results: 3,
          stored: 2,
          inserted: 2,
          updated: 0,
          skipped: 1,
          errors: [],
        }),
      })
      return
    }
    if (path.endsWith('/export')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers: {
          'Content-Disposition': 'attachment; filename="private-purchases-2026-03-01.xlsx"',
        },
        body: Buffer.from('fake-xlsx'),
      })
      return
    }
    if (path.endsWith('/promote-customer')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          customer: { id: '33333333-3333-4333-8333-333333333333', name: 'Klinik Beispiel GmbH' },
          created: true,
        }),
      })
      return
    }
    if (path.endsWith('/promote-supplier')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          supplier: {
            id: '44444444-4444-4444-8444-444444444444',
            name: 'Supplier GmbH',
            relationship_type: 'supplier',
          },
          created: true,
        }),
      })
      return
    }
    if (path.endsWith('/draft-outreach')) {
      if (method === 'POST') {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            recipient_email: 'einkauf@klinik-beispiel.de',
            recipient_name: 'Klinik Beispiel GmbH',
            subject: 'Angebot / Supply offer: Klinik Beispiel GmbH',
            body: 'Sehr geehrte Damen und Herren,\n\nwir sind OneEuro.',
            language: 'de',
            status: 'draft',
            generated_at: '2026-03-01T10:00:00Z',
          }),
        })
      } else {
        draftSaved += 1
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            ...(request.postDataJSON() as Record<string, unknown>),
            status: 'pending_review',
            zoho_saved: false,
            zoho_error: null,
          }),
        })
      }
      return
    }

    if (method === 'GET' && /\/api\/v1\/private-purchases\/?$/.test(path)) {
      listUrls.push(url.toString())
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(listPayload(url)),
      })
      return
    }

    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({}),
    })
  })

  await page.getByRole('link', { name: 'Private Purchases', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Private Purchases', level: 1 })).toBeVisible()
  await expect(page.getByText('Total private leads', { exact: true })).toBeVisible()
  await expect(page.getByText('Klinik Beispiel GmbH', { exact: true }).first()).toBeVisible()

  // Select one CPV category, then run CPV-driven discovery.
  await page.getByRole('checkbox', { name: /Select all categories/ }).uncheck()
  await page.getByRole('button', { name: 'Choose codes' }).click()
  await page.getByText('Waste and refuse bags', { exact: true }).click()
  await page
    .getByRole('checkbox', { name: /Waste and refuse bags/ })
    .check()
  await expect(page).toHaveURL(/cpv_categories=waste_bags/)
  await page.getByRole('button', { name: 'Run Private Discovery' }).click()
  await expect(page.getByText('Private discovery complete', { exact: true })).toBeVisible()
  await expect.poll(() => discoveryBodies.length).toBe(1)
  expect(discoveryBodies[0]).toMatchObject({
    select_all: false,
    cpv_categories: ['waste_bags'],
    record_type: 'all',
  })

  // Type filter is URL-backed and keeps the stored rows visible.
  await page.getByRole('combobox', { name: 'Type' }).click()
  await page.getByRole('option', { name: 'Private suppliers & manufacturers' }).click()
  await expect(page).toHaveURL(/type=private_supplier/)
  await expect(page.getByText('Supplier GmbH', { exact: true }).first()).toBeVisible()
  expect(listUrls.at(-1)).toContain('record_type=private_supplier')

  // One-click promotion.
  await page
    .getByRole('button', { name: /Add to Customers/ })
    .first()
    .click()
  await expect(page.getByText('Added to Customers', { exact: true })).toBeVisible()

  // Draft-only e-mail: generate, edit and save.
  await page
    .getByRole('button', { name: 'Draft B2B Email' })
    .first()
    .click()
  const draftDialog = page.getByRole('dialog', { name: 'Draft B2B email' })
  await expect(draftDialog).toBeVisible()
  await expect(draftDialog.getByLabel('Subject')).toHaveValue(/Angebot/)
  await draftDialog.getByLabel('Subject').fill('Individuelles Angebot')
  await expect(draftDialog.getByRole('button', { name: 'Save Draft' })).toBeVisible()
  await expect(draftDialog.getByRole('button', { name: 'Save to Zoho Drafts' })).toBeVisible()
  await draftDialog.getByRole('button', { name: 'Save Draft' }).click()
  await expect(page.getByText('Draft saved', { exact: true })).toBeVisible()
  expect(draftSaved).toBe(1)

  // Full-dataset export downloads with the server filename.
  const downloadPromise = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Export', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Export Excel (.xlsx)' }).click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toBe('private-purchases-2026-03-01.xlsx')
})

test('private purchases: Import CSV upserts leads and reports the summary', async ({ page }) => {
  await login(page, fixtures.admin)

  const importBodies: string[] = []
  const csv = [
    'record_type,company_name,company_type,source_url,cpv_categories',
    'corporate_buyer_portal,Beispiel Einkauf GmbH,private_enterprise,https://beispiel-einkauf.de/,waste_bags',
    'private_supplier,Muster Verpackung GmbH,wholesaler,https://muster-verpackung.de/,films_packaging',
  ].join('\n')

  await page.route('**/api/v1/private-purchases**', async (route: Route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname

    if (path.endsWith('/import')) {
      importBodies.push(request.postDataBuffer()?.toString('utf8') ?? '')
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          filename: 'private-purchases.csv',
          rows: 3,
          stored: 2,
          imported: 2,
          updated: 0,
          skipped: 1,
          errors: ['Row 4: company_name is required'],
          record_types: { corporate_buyer_portal: 1, private_supplier: 1 },
          cpv_categories: ['films_packaging', 'waste_bags'],
        }),
      })
      return
    }
    if (request.method() === 'GET' && /\/api\/v1\/private-purchases\/?$/.test(path)) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(listPayload(url)),
      })
      return
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: '{}',
    })
  })

  await page.getByRole('link', { name: 'Private Purchases', exact: true }).click()
  await page.getByRole('button', { name: 'Import CSV' }).click()

  const dialog = page.getByRole('dialog', { name: 'Import private purchases' })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByText('Expected columns')).toBeVisible()

  await dialog.getByLabel('CSV file').setInputFiles({
    name: 'private-purchases.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(csv),
  })
  await dialog.getByRole('button', { name: 'Import CSV' }).click()

  await expect(dialog.getByRole('heading', { name: 'Import summary' })).toBeVisible()
  await expect(
    dialog.getByText('private-purchases.csv · 3 data row(s) · 2 CPV categories'),
  ).toBeVisible()
  await expect(dialog.getByText('1 row issue(s)')).toBeVisible()
  await expect(
    page.getByText('Private purchases imported with skipped rows', { exact: true }),
  ).toBeVisible()
  expect(importBodies).toHaveLength(1)
  expect(importBodies[0]).toContain('Beispiel Einkauf GmbH')
  expect(importBodies[0]).toContain('muster-verpackung.de')

  await dialog.getByRole('button', { name: 'Import another file' }).click()
  await expect(dialog.getByRole('heading', { name: 'Import summary' })).toBeHidden()
  await expect(dialog.getByRole('button', { name: 'Import CSV' })).toBeVisible()

  await dialog.getByLabel('CSV file').setInputFiles({
    name: 'leads.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(csv),
  })
  await dialog.getByRole('button', { name: 'Import CSV' }).click()
  await expect(dialog.getByRole('heading', { name: 'Import summary' })).toBeVisible()
  await dialog.getByRole('button', { name: 'Done' }).click()
  await expect(dialog).toBeHidden()
  expect(importBodies).toHaveLength(2)
})
