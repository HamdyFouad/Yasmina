import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

const TENDER_ID = '77777777-7777-4777-8777-777777777777'
const ITEM_ID = '77777777-7777-4777-8777-777777777778'

function buildTender() {
  return {
    id: TENDER_ID,
    tender_number: 'MAN-MATCH-1',
    title: 'Catalogue matching tender',
    description: 'Tender used to verify catalogue matching',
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
        short_text: 'Nitrilhandschuhe blau Größe M',
        long_text: null,
        quantity: '100.0000',
        unit: 'KARTON',
        glove_size: 'M',
        material: 'NITRILE',
        color: 'BLUE',
        thickness_mm: null,
        dimensions: null,
        pack_size: null,
        packs_per_carton: null,
        packaging_description: null,
        delivery_location: null,
        requested_delivery_date: null,
        cpv_code: '18143000',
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

test('catalogue matching shows commercial fields and prefills a quote from a match', async ({
  page,
}) => {
  const tender = buildTender()
  const matchRequests: string[] = []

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
  await page.route(`**/api/v1/tenders/${TENDER_ID}/match`, async (route) => {
    matchRequests.push(route.request().postData() ?? '')
    await route.fulfill({
      status: 200,
      json: {
        tender_id: TENDER_ID,
        matches: {
          '1': [
            {
              catalog_article_id: 'article-1',
              supplier_id: 'supplier-1',
              supplier_name: 'Hygiene Gross GmbH',
              article_number: 'ART-1',
              description: 'Nitril Einweghandschuhe blau Größe M',
              unit: 'KARTON',
              unit_price_net: '21.0000',
              pack_size: 100,
              moq: '5.0000',
              score: 0.93,
              lexical_score: 0.82,
              semantic_score: 0.95,
              matched_attributes: ['material', 'colour', 'glove_size', 'unit'],
              reasons: ['lexical', 'semantic'],
            },
          ],
        },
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
      json: { quotes: [], count: 0, limit: 50, offset: 0 },
    })
  })

  await login(page, fixtures.sales)
  await page.goto(`/tenders?tender=${TENDER_ID}`)
  const sheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(sheet).toBeVisible()

  await sheet.getByRole('button', { name: 'Run match' }).click()
  await expect.poll(() => matchRequests.length).toBe(1)
  expect(matchRequests[0]).toContain('"limit":5')
  await expect(sheet.getByText('Hygiene Gross GmbH')).toBeVisible()
  await expect(sheet.getByText('Article price 21,00 €')).toBeVisible()
  await expect(sheet.getByText('Pack 100')).toBeVisible()
  await expect(sheet.getByText('MOQ 5.0000')).toBeVisible()

  await sheet.getByRole('button', { name: 'Use match for position 1' }).click()
  const quoteDialog = page.getByRole('dialog', { name: 'Add supplier quote' })
  await expect(quoteDialog).toBeVisible()
  await expect(
    quoteDialog.getByRole('textbox', { name: 'Supplier', exact: true }),
  ).toHaveValue('Hygiene Gross GmbH')
  await expect(quoteDialog.getByLabel('Supplier unit price for position 1')).toHaveValue(
    '21.0000',
  )
  await expect(quoteDialog.getByLabel('Pack size for position 1')).toHaveValue('100')
  await expect(quoteDialog.getByLabel('MOQ for position 1')).toHaveValue('5.0000')
  await quoteDialog.getByRole('button', { name: 'Cancel' }).click()
})

test('admin browses, creates, imports and pins catalogue articles', async ({ page }) => {
  const now = '2026-12-12T10:00:00Z'
  let articles = [
    {
      id: 'article-1',
      supplier_id: 'supplier-1',
      supplier_name: 'BayerClean',
      article_number: 'ART-100',
      description: 'Nitrilhandschuhe blau Gr. M',
      material: 'NITRILE',
      color: 'BLUE',
      glove_size: 'M',
      unit: 'KARTON',
      unit_price_net: '10.5000',
      pack_size: 100,
      attributes: {},
      manual_overrides: ['description'],
      embedding_model: 'hashing-1024',
      has_embedding: true,
      last_imported_at: now,
      updated_at: now,
    },
  ]
  let createBody: Record<string, unknown> | null = null
  let importCalls = 0

  await page.route('**/api/v1/admin/catalog/articles?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: { articles, count: articles.length, limit: 25, offset: 0 },
    })
  })
  await page.route('**/api/v1/admin/catalog/articles', async (route) => {
    if (route.request().method() === 'POST') {
      createBody = route.request().postDataJSON() as Record<string, unknown>
      const created = {
        id: 'article-2',
        supplier_id: 'supplier-1',
        supplier_name: String(createBody.supplier_name),
        article_number: String(createBody.article_number),
        description: String(createBody.description),
        material: null,
        color: null,
        glove_size: 'NOT_APPLICABLE',
        unit: createBody.unit ?? null,
        unit_price_net: createBody.unit_price_net ?? null,
        pack_size: createBody.pack_size ?? null,
        attributes: {},
        manual_overrides: [],
        embedding_model: 'hashing-1024',
        has_embedding: true,
        last_imported_at: now,
        updated_at: now,
      }
      articles = [...articles, created]
      await route.fulfill({ status: 201, json: { article: created } })
      return
    }
    await route.fallback()
  })
  await page.route('**/api/v1/admin/catalog/import*', async (route) => {
    importCalls += 1
    await route.fulfill({
      status: 201,
      json: {
        imported: {
          articles: 2,
          filename: 'catalog.csv',
          embedding_model: 'hashing-1024',
          suppliers: 1,
          created: 2,
          updated: 0,
          upserted: 2,
          duplicates: 0,
        },
      },
    })
  })
  await page.route('**/api/v1/admin/catalog/overrides?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        overrides: [
          {
            id: 'article-1',
            supplier_id: 'supplier-1',
            supplier_name: 'BayerClean',
            article_number: 'ART-100',
            description: 'Nitrilhandschuhe blau Gr. M',
            material: 'NITRILE',
            color: 'BLUE',
            glove_size: 'M',
            unit: 'KARTON',
            unit_price_net: '10.5000',
            pack_size: 100,
            manual_overrides: ['description'],
            updated_at: now,
          },
        ],
        count: 1,
        limit: 25,
        offset: 0,
      },
    })
  })

  await login(page, fixtures.admin)
  await page.goto('/admin/catalog')
  await expect(page.getByRole('heading', { name: 'Catalogue admin', level: 1 })).toBeVisible()
  await expect(page.getByText('BayerClean').first()).toBeVisible()
  await expect(page.getByText('ART-100').first()).toBeVisible()

  await page.getByRole('button', { name: 'New article' }).click()
  const createDialog = page.getByRole('dialog', { name: 'New catalogue article' })
  await expect(createDialog).toBeVisible()
  await createDialog.getByLabel('Supplier').fill('Acme Hygiene')
  await createDialog.getByLabel('Article number').fill('ART-200')
  await createDialog.getByLabel('Description').fill('Papierhandtücher weiß')
  await createDialog.getByLabel('Unit price net').fill('8.25')
  await createDialog.getByLabel('Pack size').fill('20')
  await createDialog.getByRole('button', { name: 'Save article' }).click()
  await expect.poll(() => createBody).not.toBeNull()
  expect((createBody as { article_number: string }).article_number).toBe('ART-200')
  expect((createBody as { unit_price_net: string }).unit_price_net).toBe('8.2500')
  await expect(page.getByText('ART-200').first()).toBeVisible()

  await page.getByRole('button', { name: 'Import catalogue' }).click()
  const importDialog = page.getByRole('dialog', { name: 'Import catalogue' })
  await expect(importDialog).toBeVisible()
  await importDialog.getByLabel('Catalogue file').setInputFiles({
    name: 'catalog.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(
      'supplier,article_number,description\nAcme Hygiene,ACME-1,Nitrilhandschuhe\n',
    ),
  })
  await importDialog.getByRole('button', { name: 'Import catalogue' }).click()
  await expect.poll(() => importCalls).toBe(1)
  await expect(importDialog).toBeHidden()

  await page
    .getByRole('button', { name: 'Manage pins for ART-100', exact: true })
    .click()
  const pinDialog = page.getByRole('dialog', { name: 'Manage catalogue pins' })
  await expect(pinDialog).toBeVisible()
  await expect(pinDialog.getByLabel('Supplier')).toHaveValue('BayerClean')
  await expect(pinDialog.getByLabel('Article number')).toHaveValue('ART-100')
  await pinDialog.getByRole('button', { name: 'Cancel' }).click()
})
