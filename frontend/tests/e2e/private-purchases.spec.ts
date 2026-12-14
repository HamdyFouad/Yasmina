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

const SOURCE_ID = '66666666-6666-4666-8666-666666666666'

function sourcePayload(overrides: Record<string, unknown> = {}) {
  return {
    id: SOURCE_ID,
    name: 'Klinik Beispiel',
    url: 'https://klinik-beispiel.de/lieferantenportal',
    source_domain: 'klinik-beispiel.de',
    record_type: 'corporate_buyer_portal',
    cpv_categories: ['waste_bags'],
    cpv_codes: ['19640000-4'],
    bundesland: 'Bayern',
    notes: 'Supplier onboarding',
    enabled: true,
    status: 'ok',
    last_error: null,
    last_fetched_at: '2026-03-01T10:00:00Z',
    fetched_count: 2,
    inserted_count: 1,
    updated_count: 1,
    opportunity_count: 2,
    created_at: '2026-03-01T09:00:00Z',
    updated_at: '2026-03-01T10:00:00Z',
    ...overrides,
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

    if (path.endsWith('/sources')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ sources: [sourcePayload()], count: 1, enabled: 1 }),
      })
      return
    }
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

  await page.getByRole('link', { name: 'Private Sector', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Private Sector', level: 1 })).toBeVisible()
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

test('private sector: status updates and pagination work beyond the first page', async ({
  page,
}) => {
  const statusBodies: Record<string, unknown>[] = []
  const listUrls: URL[] = []

  await page.route('**/api/v1/private-purchases**', async (route: Route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname
    const method = request.method()

    if (path.endsWith('/sources') && method === 'GET') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ sources: [], count: 0, enabled: 0 }),
      })
      return
    }
    if (path === '/api/v1/private-purchases' && method === 'GET') {
      listUrls.push(url)
      const offset = Number(url.searchParams.get('offset') ?? '0')
      const pageNumber = Math.floor(offset / 100) + 1
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          opportunities: [
            privateOpportunity({
              id: `33333333-3333-4333-8333-${String(pageNumber).padStart(12, '0')}`,
              company_name: `Paged Lead ${pageNumber}`,
            }),
          ],
          count: 150,
          limit: 100,
          offset,
          stats: {
            total: 150,
            private_rfp: 1,
            corporate_buyer_portal: 0,
            private_supplier: 0,
            buyer_portals: 0,
            pursue: 0,
            review: 0,
            skip: 0,
            unqualified: 1,
            average_score: null,
            top_bundeslaender: [],
          },
          filters: {},
        }),
      })
      return
    }
    if (method === 'PATCH' && path.startsWith('/api/v1/private-purchases/')) {
      const body = (request.postDataJSON() ?? {}) as Record<string, unknown>
      statusBodies.push(body)
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(
          privateOpportunity({
            company_name: 'Paged Lead 1',
            status: body.status ?? 'new',
          }),
        ),
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked private-sector request' } })
  })

  await login(page, fixtures.admin)
  await page.goto('/private-sector')
  await expect(page.getByRole('heading', { name: 'Private Sector', level: 1 })).toBeVisible()
  await expect(page.getByText('Paged Lead 1', { exact: true }).first()).toBeVisible()
  await expect(page.getByText('Page 1 of 2', { exact: true })).toBeVisible()

  await page.getByRole('button', { name: 'Next page for private leads' }).click()
  await expect(page.getByText('Paged Lead 2', { exact: true }).first()).toBeVisible()
  await expect(page.getByText('Page 2 of 2', { exact: true })).toBeVisible()
  expect(listUrls.some((url) => url.searchParams.get('offset') === '100')).toBeTruthy()

  await page.getByRole('button', { name: 'View details for Paged Lead 2' }).click()
  const sheet = page.getByRole('dialog')
  await expect(sheet.getByText('Paged Lead 2', { exact: true }).first()).toBeVisible()
  await sheet.getByRole('combobox', { name: 'Private lead status' }).click()
  await page.getByRole('option', { name: 'Contacted' }).click()
  await expect(page.getByText(/Lead marked Contacted/)).toBeVisible()
  expect(statusBodies).toContainEqual({ status: 'contacted' })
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

  await page.getByRole('link', { name: 'Private Sector', exact: true }).click()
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

test('private sector: add a source URL, fetch it and keep leads across CPV filters', async ({
  page,
}) => {
  await login(page, fixtures.admin)

  const createdSources: Record<string, unknown>[] = []
  const fetchCalls: Record<string, unknown>[] = []
  const listUrls: string[] = []
  let sources = [sourcePayload()]
  const createdId = '77777777-7777-4777-8777-777777777777'

  await page.route('**/api/v1/private-purchases**', async (route: Route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname
    const method = request.method()

    if (path.endsWith('/sources/fetch')) {
      fetchCalls.push(request.postDataJSON() as Record<string, unknown>)
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          sources: [
            {
              source_id: createdId,
              name: 'Buyer Example',
              url: 'https://buyer.example/lieferantenportal',
              status: 'ok',
              fetched: 2,
              inserted: 1,
              updated: 1,
              errors: [],
            },
          ],
          count: 1,
          fetched: 2,
          inserted: 1,
          updated: 1,
          skipped: 0,
          errors: [],
        }),
      })
      return
    }
    if (path.endsWith('/sources') && method === 'POST') {
      const body = request.postDataJSON() as Record<string, unknown>
      createdSources.push(body)
      sources = [
        ...sources,
        sourcePayload({
          id: createdId,
          name: 'Buyer Example',
          url: String(body.url),
          record_type: body.record_type,
          cpv_categories: body.cpv_categories,
          status: 'new',
          last_fetched_at: null,
          fetched_count: 0,
          inserted_count: 0,
          updated_count: 0,
          opportunity_count: 0,
        }),
      ]
      await route.fulfill({
        status: 201,
        contentType: 'application/json',
        body: JSON.stringify(sources[sources.length - 1]),
      })
      return
    }
    if (path.endsWith('/sources') && method === 'GET') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          sources,
          count: sources.length,
          enabled: sources.filter((source) => source.enabled).length,
        }),
      })
      return
    }
    if (path.includes('/sources/') && method === 'PATCH') {
      const body = request.postDataJSON() as Record<string, unknown>
      const id = path.split('/').at(-1)
      sources = sources.map((source) =>
        source.id === id ? { ...source, enabled: Boolean(body.enabled) } : source,
      )
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(sources.find((source) => source.id === id)),
      })
      return
    }
    if (path.includes('/sources/') && method === 'DELETE') {
      const id = path.split('/').at(-1)
      sources = sources.filter((source) => source.id !== id)
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ deleted: true, source_id: id }),
      })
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
      body: '{}',
    })
  })

  await page.getByRole('link', { name: 'Private Sector', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Private Sector', level: 1 })).toBeVisible()
  await expect(page.getByText('Custom sources', { exact: true })).toBeVisible()

  await page.getByRole('button', { name: 'Add Source URL' }).click()
  const dialog = page.getByRole('dialog', { name: 'Private sector sources' })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByText('Registered sources (1)', { exact: true })).toBeVisible()

  await dialog.getByLabel('Source URL').fill('https://buyer.example/lieferantenportal')
  await dialog.getByLabel('Label (optional)').fill('Buyer Example')
  await dialog.getByRole('checkbox', { name: 'Waste and refuse bags' }).check()
  await dialog.getByRole('button', { name: 'Add source' }).click()

  await expect(page.getByText('Private source added', { exact: true })).toBeVisible()
  await expect(dialog.getByText('Registered sources (2)', { exact: true })).toBeVisible()
  expect(createdSources).toHaveLength(1)
  expect(createdSources[0]).toMatchObject({
    url: 'https://buyer.example/lieferantenportal',
    record_type: 'corporate_buyer_portal',
    cpv_categories: ['waste_bags'],
  })

  await dialog.getByRole('button', { name: 'Fetch now Buyer Example' }).click()
  await expect(page.getByText('Private sources fetched', { exact: true })).toBeVisible()
  expect(fetchCalls[0]).toMatchObject({ source_ids: [createdId] })

  await dialog.getByRole('button', { name: 'Pause Buyer Example' }).click()
  await expect(page.getByText('Source paused', { exact: true })).toBeVisible()
  await dialog.getByRole('button', { name: 'Done' }).click()
  await expect(dialog).toBeHidden()

  // Switching CPV filters must keep the stored leads visible (non-destructive).
  await expect(page.getByText('Klinik Beispiel GmbH', { exact: true }).first()).toBeVisible()
  await page.getByRole('checkbox', { name: /Select all categories/ }).uncheck()
  await page.getByRole('button', { name: 'Choose codes' }).click()
  await page.getByText('Waste and refuse bags', { exact: true }).click()
  await page.getByRole('checkbox', { name: /Waste and refuse bags/ }).check()
  await expect(page).toHaveURL(/cpv_categories=waste_bags/)
  await expect
    .poll(() => listUrls.at(-1) ?? '')
    .toContain('cpv_categories=waste_bags')
  await expect(page.getByText('Klinik Beispiel GmbH', { exact: true }).first()).toBeVisible()

  // Back to Select All (default): no rows disappear and no CPV filter remains.
  await page.getByRole('checkbox', { name: /Select all categories/ }).check()
  await expect(page).not.toHaveURL(/cpv_categories=/)
  await expect(page.getByText('Klinik Beispiel GmbH', { exact: true }).first()).toBeVisible()
  await expect(page.getByText('Supplier GmbH', { exact: true }).first()).toBeVisible()

  // Removing a source keeps its fetched leads in the workspace.
  await page.getByRole('button', { name: 'Add Source URL' }).click()
  const reopened = page.getByRole('dialog', { name: 'Private sector sources' })
  await expect(reopened.getByText('Registered sources (2)', { exact: true })).toBeVisible()
  await reopened.getByRole('button', { name: 'Remove Buyer Example' }).click()
  await expect(page.getByText('Source removed', { exact: true })).toBeVisible()
  await expect(reopened.getByText('Registered sources (1)', { exact: true })).toBeVisible()
  await expect(reopened.getByRole('button', { name: 'Remove Buyer Example' })).toBeHidden()
  await reopened.getByRole('button', { name: 'Done' }).click()
})

test('private sector: a no-result discovery keeps stored leads and explains why', async ({
  page,
}) => {
  await login(page, fixtures.admin)

  await page.route('**/api/v1/private-purchases**', async (route: Route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname

    if (path.endsWith('/discover')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          queries: ['test query'],
          results: 0,
          stored: 0,
          inserted: 0,
          updated: 0,
          skipped: 0,
          errors: [],
          sources: {
            sources: [],
            count: 0,
            fetched: 0,
            inserted: 0,
            updated: 0,
            skipped: 0,
            errors: [],
          },
        }),
      })
      return
    }
    if (path.endsWith('/sources')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ sources: [], count: 0, enabled: 0 }),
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

  await page.getByRole('link', { name: 'Private Sector', exact: true }).click()
  await expect(page.getByText('Klinik Beispiel GmbH', { exact: true }).first()).toBeVisible()
  await expect(
    page.getByText('Add a source URL to fetch private portals directly.', { exact: true }),
  ).toBeVisible()

  await page.getByRole('button', { name: 'Run Private Discovery & Fetch' }).click()

  await expect(
    page.getByText('No new private leads from this run', { exact: true }),
  ).toBeVisible()
  await expect(page.getByText(/Your 2 stored lead\(s\) are unchanged/)).toBeVisible()
  await expect(page.getByText(/no custom sources are configured/)).toBeVisible()

  // The stored leads stay visible after the empty run.
  await expect(page.getByText('Klinik Beispiel GmbH', { exact: true }).first()).toBeVisible()
  await expect(page.getByText('Supplier GmbH', { exact: true }).first()).toBeVisible()
})

test('private sector: discovery failures are summarized without leaking URLs', async ({
  page,
}) => {
  await login(page, fixtures.admin)

  await page.route('**/api/v1/private-purchases**', async (route: Route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname

    if (path.endsWith('/discover')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          queries: ['suchanfrage'],
          results: 0,
          stored: 0,
          inserted: 0,
          updated: 0,
          skipped: 0,
          errors: [
            'private_supplier: ScraperHTTPError: portal returned 403 for https://html.duckduckgo.com/html/?q=suchanfrage',
          ],
          sources: {
            sources: [],
            count: 0,
            fetched: 0,
            inserted: 0,
            updated: 0,
            skipped: 0,
            errors: [],
          },
        }),
      })
      return
    }
    if (path.endsWith('/sources')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ sources: [], count: 0, enabled: 0 }),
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

  await page.getByRole('link', { name: 'Private Sector', exact: true }).click()
  await expect(page.getByText('Klinik Beispiel GmbH', { exact: true }).first()).toBeVisible()

  await page.getByRole('button', { name: 'Run Private Discovery & Fetch' }).click()

  await expect(
    page.getByText('Private discovery could not fetch new leads', { exact: true }),
  ).toBeVisible()
  await expect(page.getByText(/1 query\/source failure\(s\)/)).toBeVisible()
  await expect(page.getByText(/ScraperHTTPError: portal returned 403/)).toBeVisible()
  await expect(page.getByText(/Your 2 stored lead\(s\) are unchanged/)).toBeVisible()
  await expect(page.getByText(/html\.duckduckgo\.com/)).toHaveCount(0)
  await expect(page.getByText('Klinik Beispiel GmbH', { exact: true }).first()).toBeVisible()
})
