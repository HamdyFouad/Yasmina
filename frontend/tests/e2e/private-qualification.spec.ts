import { expect, test, type Route } from '@playwright/test'

import { fixtures, login } from './fixtures'

const STRONG_ID = '11111111-1111-4111-8111-111111111111'
const WEAK_ID = '22222222-2222-4222-8222-222222222222'

function opportunity(overrides: Record<string, unknown> = {}) {
  return {
    id: STRONG_ID,
    record_type: 'private_rfp',
    source_domain: 'klinik-beispiel.de',
    source_url: 'https://klinik-beispiel.de/einkauf/hygiene',
    source_label: 'klinik-beispiel.de',
    company_name: 'Klinik Beispiel GmbH',
    company_type: 'hospitality_healthcare',
    title: 'Hygieneartikel und Müllsäcke für Klinikstandorte',
    description: 'Private Ausschreibung für Hygieneartikel und Müllsäcke.',
    street: 'Musterstraße 12',
    postal_code: '80331',
    city: 'München',
    bundesland: 'Bayern',
    country: 'DE',
    contact_email: 'einkauf@klinik-beispiel.de',
    contact_phone: '+49 89 123456',
    website: 'https://klinik-beispiel.de',
    portal_registration_url: 'https://klinik-beispiel.de/lieferantenportal',
    cpv_categories: ['waste_bags', 'cleaning_reinigung'],
    cpv_codes: ['19640000', '39830000'],
    matched_keywords: ['müllsäcke', 'hygiene'],
    deadline_date: '2026-04-15',
    estimated_volume_net: '250000.00',
    currency: 'EUR',
    status: 'new',
    qualification_score: 9,
    fit_verdict: 'pursue',
    fit_reasons: [
      {
        code: 'cpv_category_match',
        label: 'Core CPV category match',
        detail: 'The lead covers waste and refuse bags, a core profile category.',
      },
      {
        code: 'contact_channel',
        label: 'Actionable contact channel',
        detail: 'The lead exposes a direct e-mail/phone contact.',
      },
    ],
    risk_flags: [
      {
        code: 'deadline_tight',
        label: 'Tight deadline',
        detail: '12 day(s) remain before the deadline.',
      },
    ],
    qualification_summary: 'Worth pursuing (9/10): core CPV category match.',
    qualified_at: '2026-03-01T10:00:00Z',
    qualification_profile_version: 2,
    linked_supplier_id: null,
    linked_customer_id: null,
    outreach_draft_json: null,
    raw_metadata: {},
    discovered_at: '2026-03-01T09:00:00Z',
    created_at: '2026-03-01T09:00:00Z',
    updated_at: '2026-03-01T10:00:00Z',
    ...overrides,
  }
}

const WEAK = opportunity({
  id: WEAK_ID,
  record_type: 'private_supplier',
  source_domain: 'supplier-gmbh.de',
  source_url: 'https://supplier-gmbh.de/grosshandel',
  source_label: 'supplier-gmbh.de',
  company_name: 'Supplier GmbH',
  company_type: 'other',
  title: 'Schutzausrüstung',
  description: 'Allgemeine Schutzausrüstung.',
  contact_email: null,
  contact_phone: null,
  portal_registration_url: null,
  cpv_categories: ['ppe_safety'],
  cpv_codes: ['18100000'],
  matched_keywords: [],
  bundesland: 'Hamburg',
  city: 'Hamburg',
  deadline_date: null,
  estimated_volume_net: null,
  qualification_score: 2,
  fit_verdict: 'skip',
  fit_reasons: [],
  risk_flags: [
    {
      code: 'cpv_mismatch',
      label: 'No core CPV category match',
      detail: 'The lead lists ppe_safety, outside the company profile.',
    },
    {
      code: 'no_contact_channel',
      label: 'No actionable contact',
      detail: 'No e-mail, phone or portal registration link is stored for this lead.',
    },
  ],
  qualification_summary: 'Low fit (2/10): no core CPV category match; no actionable contact.',
})

function listPayload(url: URL) {
  const verdict = url.searchParams.get('fit_verdict')
  const rows = verdict === 'skip' ? [WEAK] : verdict === 'pursue' ? [opportunity()] : [opportunity(), WEAK]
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
      pursue: 1,
      review: 0,
      skip: 1,
      unqualified: 0,
      average_score: 5.5,
      top_bundeslaender: [{ bundesland: 'Bayern', count: 1 }],
    },
    filters: {},
  }
}

test('private qualification: score badge, filter, drawer reasons and re-evaluation', async ({
  page,
}) => {
  await login(page, fixtures.admin)

  const listUrls: string[] = []
  let batchCalls = 0
  let singleCalls = 0

  await page.route('**/api/v1/private-purchases**', async (route: Route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname
    if (path.endsWith('/sources')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ sources: [], count: 0, enabled: 0 }),
      })
      return
    }
    if (path.endsWith('/qualify')) {
      if (/\/[0-9a-f-]{36}\/qualify$/.test(path)) {
        singleCalls += 1
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify(
            opportunity({
              qualification_score: 10,
              fit_verdict: 'pursue',
              qualification_summary: 'Worth pursuing (10/10): re-evaluated.',
            }),
          ),
        })
      } else {
        batchCalls += 1
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            evaluated: 2,
            skipped: 0,
            errors: [],
            pursue: 1,
            review: 0,
            skip: 1,
            profile_version: 2,
          }),
        })
      }
      return
    }
    if (request.method() === 'GET' && path.endsWith('/private-purchases')) {
      listUrls.push(request.url())
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(listPayload(url)),
      })
      return
    }
    await route.fulfill({ status: 200, contentType: 'application/json', body: '{}' })
  })

  await page.goto('/private-sector')

  await expect(page.getByText('Worth pursuing · 9/10').first()).toBeVisible()
  await expect(page.getByText('Low fit · 2/10').first()).toBeVisible()
  await expect(page.getByText('Worth pursuing', { exact: true }).first()).toBeVisible()

  await page.getByRole('button', { name: 'View details for Klinik Beispiel GmbH' }).click()
  const drawer = page.getByRole('dialog')
  await expect(drawer.getByText('Qualification & Go/No-Go')).toBeVisible()
  await expect(drawer.getByText('Why pursue')).toBeVisible()
  await expect(drawer.getByText(/core profile category/)).toBeVisible()
  await expect(drawer.getByText('Why skip / risks')).toBeVisible()
  await expect(drawer.getByText(/12 day\(s\) remain/)).toBeVisible()

  await drawer.getByRole('button', { name: 'Re-evaluate fit' }).click()
  await expect(page.getByText('Worth pursuing · 10/10').first()).toBeVisible()
  expect(singleCalls).toBe(1)

  await drawer.getByRole('button', { name: 'Close', exact: true }).first().click()

  await page.getByLabel('Fit verdict').click()
  await page.getByRole('option', { name: 'Low fit' }).click()
  await expect
    .poll(() => listUrls.find((value) => value.includes('fit_verdict=skip')) !== undefined)
    .toBe(true)
  await expect(page.getByText('Low fit · 2/10').first()).toBeVisible()

  await page.getByRole('button', { name: 'Qualify Leads' }).click()
  await expect(page.getByText('Qualified 2 lead(s)')).toBeVisible()
  expect(batchCalls).toBe(1)
})
