import { expect, test } from '@playwright/test'
import type { Route } from '@playwright/test'

import { fixtures, login } from './fixtures'

interface RecordedCall {
  method: string
  path: string
  params: URLSearchParams
  body: Record<string, unknown> | null
}

const ALPHA_KEY = 'alpha reinigung gmbh'
const BETA_KEY = 'beta hygiene ag'

const alphaWinner = {
  winner_normalized_key: ALPHA_KEY,
  winner_name: 'Alpha Reinigung GmbH',
  wins_count: 6,
  overall_wins_count: 6,
  win_share_count_pct: 60,
  total_awarded_value_net: '720000.00',
  overall_total_awarded_value_net: '720000.00',
  win_share_value_pct: 72,
  estimated_size_tier: 'large' as const,
  latest_award_date: '2026-03-12',
  latest_award_id: '11111111-1111-4111-8111-111111111111',
  bundesland_breakdown: [
    { bundesland: 'Bayern', count: 4, share_pct: 66.7, total_awarded_value_net: '520000.00' },
    { bundesland: 'Berlin', count: 2, share_pct: 33.3, total_awarded_value_net: '200000.00' },
  ],
  yearly_breakdown: [{ year: 2026, wins_count: 6, total_awarded_value_net: '720000.00' }],
  top_authorities: [
    { contracting_authority: 'Stadt München', wins_count: 3 },
    { contracting_authority: 'Freistaat Bayern', wins_count: 2 },
  ],
  linked_supplier_id: null,
  winner_email: 'kontakt@alpha-reinigung.de',
  winner_phone: null,
  winner_website: null,
  winner_street: 'Musterstraße 1',
  winner_postal_code: '80331',
  winner_city: 'München',
  winner_bundesland: 'Bayern',
  winner_country: 'DE',
}

const betaWinner = {
  winner_normalized_key: BETA_KEY,
  winner_name: 'Beta Hygiene AG',
  wins_count: 4,
  overall_wins_count: 4,
  win_share_count_pct: 40,
  total_awarded_value_net: '280000.00',
  overall_total_awarded_value_net: '280000.00',
  win_share_value_pct: 28,
  estimated_size_tier: 'medium' as const,
  latest_award_date: '2025-09-01',
  latest_award_id: '22222222-2222-4222-8222-222222222222',
  bundesland_breakdown: [
    { bundesland: 'Bayern', count: 4, share_pct: 100, total_awarded_value_net: '280000.00' },
  ],
  yearly_breakdown: [{ year: 2025, wins_count: 4, total_awarded_value_net: '280000.00' }],
  top_authorities: [{ contracting_authority: 'Stadt Nürnberg', wins_count: 4 }],
  linked_supplier_id: null,
  winner_email: null,
  winner_phone: null,
  winner_website: 'https://beta-hygiene.example.de',
  winner_street: null,
  winner_postal_code: null,
  winner_city: 'Nürnberg',
  winner_bundesland: 'Bayern',
  winner_country: 'DE',
}

const ALL_WINNERS = [alphaWinner, betaWinner]

function award(
  id: string,
  winner: typeof alphaWinner | typeof betaWinner,
  input: {
    title: string
    date: string
    value: string
    authority: string
    tier: 'large' | 'medium'
    noticeId: string
  },
) {
  return {
    id,
    source_portal: 'ted',
    source_notice_id: input.noticeId,
    tender_reference: input.noticeId,
    title: input.title,
    winner_name: winner.winner_name,
    winner_normalized_key: winner.winner_normalized_key,
    winner_city: winner.winner_city,
    winner_postal_code: winner.winner_postal_code,
    winner_bundesland: winner.winner_bundesland,
    winner_country: winner.winner_country,
    winner_email: winner.winner_email,
    winner_phone: winner.winner_phone,
    winner_website: winner.winner_website,
    winner_street: winner.winner_street,
    contracting_authority: input.authority,
    authority_city: null,
    authority_bundesland: 'Bayern',
    cpv_codes: ['90910000'],
    category_label: 'Cleaning services',
    award_date: input.date,
    award_year: Number(input.date.slice(0, 4)),
    awarded_value_net: input.value,
    currency: 'EUR',
    notice_url: `https://ted.europa.eu/de/notice/${input.noticeId}`,
    estimated_size_tier: input.tier,
    winner_overall_wins_count: winner.overall_wins_count,
    linked_supplier_id: null,
    has_outreach_draft: false,
  }
}

const alphaAward = award('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', alphaWinner, {
  title: 'Rahmenvertrag Reinigung Stadt München',
  date: '2026-03-12',
  value: '520000.00',
  authority: 'Stadt München',
  tier: 'large',
  noticeId: '111111-2026',
})
const alphaBerlinAward = award('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', alphaWinner, {
  title: 'Unterhaltsreinigung Berlin-Mitte',
  date: '2024-05-08',
  value: '200000.00',
  authority: 'Land Berlin',
  tier: 'large',
  noticeId: '444444-2024',
})
const betaAward = award('cccccccc-cccc-4ccc-8ccc-cccccccccccc', betaWinner, {
  title: 'Hygieneartikel für bayerische Behörden',
  date: '2025-09-01',
  value: '280000.00',
  authority: 'Stadt Nürnberg',
  tier: 'medium',
  noticeId: '222222-2025',
})

const ALL_AWARDS = [alphaAward, alphaBerlinAward, betaAward]

function publishedDraft(language: 'de' | 'de_en') {
  const german = [
    'Sehr geehrte Damen und Herren,',
    '',
    'herzlichen Glückwunsch zum Zuschlag für „Rahmenvertrag Reinigung Stadt München“.',
    '',
    'Die OneEuro GmbH ist auf Hygiene- und Reinigungsbedarf für öffentliche Auftraggeber spezialisiert.',
    'Gerne unterstützen wir Sie als Partner bei der laufenden Belieferung.',
    '',
    'Mit freundlichen Grüßen',
    'OneEuro GmbH',
  ].join('\n')
  const english = [
    '',
    'Dear Sir or Madam,',
    '',
    'Congratulations on the award of “Rahmenvertrag Reinigung Stadt München”.',
    'OneEuro GmbH supplies hygiene and cleaning products to public buyers across Germany.',
    'We would be glad to support you as a delivery partner.',
    '',
    'Kind regards',
    'OneEuro GmbH',
  ].join('\n')

  return {
    recipient_email: 'kontakt@alpha-reinigung.de',
    recipient_name: 'Alpha Reinigung GmbH',
    subject:
      language === 'de_en'
        ? 'Partnerschaftsanfrage / Partnership – Rahmenvertrag Reinigung Stadt München'
        : 'Glückwunsch zum Zuschlag – Rahmenvertrag Reinigung Stadt München',
    body: language === 'de_en' ? `${german}\n${english}` : german,
    language,
    status: 'draft',
    generated_at: '2026-03-13T09:00:00Z',
    award_id: alphaAward.id,
    tender_reference: alphaAward.tender_reference,
    notice_url: alphaAward.notice_url,
    zoho_saved: false,
    zoho_error: null,
  }
}

function scopedWinners(params: URLSearchParams) {
  const year = params.get('year')
  const bundesland = params.get('bundesland')
  const sizeTier = params.get('size_tier')
  const search = params.get('search')?.toLowerCase() ?? ''

  let list = ALL_WINNERS
  if (year !== null) {
    list = list.filter((winner) =>
      winner.yearly_breakdown.some((item) => item.year === Number(year) && item.wins_count > 0),
    )
  }
  if (bundesland !== null) {
    list = list.filter((winner) =>
      winner.bundesland_breakdown.some((item) => item.bundesland === bundesland),
    )
  }
  if (sizeTier !== null) {
    list = list.filter((winner) => winner.estimated_size_tier === sizeTier)
  }
  if (search !== '') {
    list = list.filter((winner) => winner.winner_name.toLowerCase().includes(search))
  }

  // The backend scopes wins/volume to the active year or Bundesland, so a
  // winner's 6 overall wins can become 4 wins when filtered to one state.
  const scoped = list
    .map((winner) => {
      let wins = winner.wins_count
      let value = Number(winner.total_awarded_value_net)
      if (year !== null) {
        const item = winner.yearly_breakdown.find((entry) => entry.year === Number(year))
        wins = item?.wins_count ?? 0
        value = Number(item?.total_awarded_value_net ?? 0)
      } else if (bundesland !== null) {
        const item = winner.bundesland_breakdown.find(
          (entry) => entry.bundesland === bundesland,
        )
        wins = item?.count ?? 0
        value = Number(item?.total_awarded_value_net ?? 0)
      }
      return { ...winner, wins_count: wins, total_awarded_value_net: value.toFixed(2) }
    })
    .filter((winner) => winner.wins_count > 0)

  const totalWins = scoped.reduce((sum, winner) => sum + winner.wins_count, 0)
  const totalValue = scoped.reduce(
    (sum, winner) => sum + Number(winner.total_awarded_value_net),
    0,
  )

  const withShares = scoped.map((winner) => ({
    ...winner,
    win_share_count_pct:
      totalWins === 0 ? 0 : Math.round((winner.wins_count / totalWins) * 1000) / 10,
    win_share_value_pct:
      totalValue === 0
        ? 0
        : Math.round((Number(winner.total_awarded_value_net) / totalValue) * 1000) / 10,
  }))

  const sortBy = params.get('sort_by') ?? 'wins_count'
  const direction = params.get('sort_dir') === 'asc' ? 1 : -1
  withShares.sort((left, right) => {
    if (sortBy === 'winner_name') {
      return left.winner_name.localeCompare(right.winner_name) * direction
    }
    if (sortBy === 'total_awarded_value_net') {
      return (Number(left.total_awarded_value_net) - Number(right.total_awarded_value_net)) * direction
    }
    if (sortBy === 'latest_award_date') {
      return String(left.latest_award_date).localeCompare(String(right.latest_award_date)) * direction
    }
    const key = sortBy === 'win_share_count_pct' ? 'win_share_count_pct' : 'wins_count'
    return (left[key] - right[key]) * direction
  })
  return withShares
}

function analyticsFor(winners: ReturnType<typeof scopedWinners>, params: URLSearchParams) {
  const totalTenders = winners.reduce((sum, winner) => sum + winner.wins_count, 0)
  const totalValue = winners.reduce(
    (sum, winner) => sum + Number(winner.total_awarded_value_net),
    0,
  )
  const top = winners[0]

  const selectedBundesland = params.get('bundesland')
  const distribution = new Map<string, { count: number; value: number }>()
  for (const winner of winners) {
    for (const item of winner.bundesland_breakdown) {
      if (selectedBundesland !== null && item.bundesland !== selectedBundesland) continue
      const current = distribution.get(item.bundesland) ?? { count: 0, value: 0 }
      current.count += item.count
      current.value += Number(item.total_awarded_value_net)
      distribution.set(item.bundesland, current)
    }
  }
  const distributionTotal = [...distribution.values()].reduce((sum, item) => sum + item.count, 0)

  return {
    summary: {
      total_awarded_tenders: totalTenders,
      unique_winners: winners.length,
      total_awarded_value_net: totalValue.toFixed(2),
      top_winner:
        top === undefined
          ? null
          : {
              winner_name: top.winner_name,
              wins_count: top.wins_count,
              win_share_count_pct: top.win_share_count_pct,
              estimated_size_tier: top.estimated_size_tier,
            },
    },
    bundesland_distribution: [...distribution.entries()]
      .map(([bundesland, item]) => ({
        bundesland,
        count: item.count,
        share_pct:
          distributionTotal === 0
            ? 0
            : Math.round((item.count / distributionTotal) * 1000) / 10,
        total_awarded_value_net: item.value.toFixed(2),
      }))
      .sort((left, right) => right.count - left.count),
    size_distribution: [
      { size_tier: 'small' as const, winners_count: 0 },
      {
        size_tier: 'medium' as const,
        winners_count: winners.filter((winner) => winner.estimated_size_tier === 'medium').length,
      },
      {
        size_tier: 'large' as const,
        winners_count: winners.filter((winner) => winner.estimated_size_tier === 'large').length,
      },
    ],
    filters: {
      ...(params.get('year') !== null ? { year: Number(params.get('year')) } : {}),
      ...(params.get('bundesland') !== null ? { bundesland: params.get('bundesland') } : {}),
      ...(params.get('size_tier') !== null ? { size_tier: params.get('size_tier') } : {}),
    },
  }
}

function scopedAwards(params: URLSearchParams) {
  const search = params.get('search')?.toLowerCase() ?? ''
  let list = ALL_AWARDS
  if (search.includes('alpha')) {
    list = [alphaAward, alphaBerlinAward]
  } else if (search.includes('beta')) {
    list = [betaAward]
  } else {
    const year = params.get('year')
    const bundesland = params.get('bundesland')
    const sizeTier = params.get('size_tier')
    if (year !== null) {
      list = list.filter((item) => item.award_year === Number(year))
    }
    if (bundesland !== null) {
      list = list.filter((item) => item.winner_bundesland === bundesland)
    }
    if (sizeTier !== null) {
      list = list.filter((item) => item.estimated_size_tier === sizeTier)
    }
  }

  const sortBy = params.get('sort_by') ?? 'award_date'
  const direction = params.get('sort_dir') === 'asc' ? 1 : -1
  return [...list].sort((left, right) => {
    if (sortBy === 'winner_name') {
      return left.winner_name.localeCompare(right.winner_name) * direction
    }
    if (sortBy === 'awarded_value_net') {
      return (Number(left.awarded_value_net) - Number(right.awarded_value_net)) * direction
    }
    if (sortBy === 'title') {
      return left.title.localeCompare(right.title) * direction
    }
    if (sortBy === 'winner_bundesland') {
      return String(left.winner_bundesland).localeCompare(String(right.winner_bundesland)) * direction
    }
    return String(left.award_date).localeCompare(String(right.award_date)) * direction
  })
}

test('market winners analytics, filters, profile and outreach flow', async ({ page }) => {
  const calls: RecordedCall[] = []
  const syncBodies: Record<string, unknown>[] = []

  const handler = async (route: Route): Promise<void> => {
    const request = route.request()
    const method = request.method()
    const url = new URL(request.url())
    const path = url.pathname.replace('/api/v1/market-intelligence/', '')
    const params = url.searchParams
    let body: Record<string, unknown> | null = null
    const raw = request.postData()
    if (raw !== null && raw !== '') {
      body = JSON.parse(raw) as Record<string, unknown>
    }
    calls.push({ method, path, params, body })

    const json = async (payload: unknown): Promise<void> => {
      await route.fulfill({ status: 200, json: payload })
    }

    if (method === 'GET' && path === 'years') {
      await json({ years: [2026, 2025, 2024] })
      return
    }

    if (method === 'GET' && path === 'winners') {
      const winners = scopedWinners(params)
      await json({ winners, count: winners.length, limit: 25, offset: 0 })
      return
    }

    if (method === 'GET' && path === 'awards') {
      const awards = scopedAwards(params)
      await json({ awards, count: awards.length, limit: 25, offset: 0 })
      return
    }

    if (method === 'GET' && path === 'analytics') {
      await json(analyticsFor(scopedWinners(params), params))
      return
    }

    if (method === 'POST' && path === 'sync') {
      syncBodies.push(body ?? {})
      await json({
        years: body !== null && typeof body['year'] === 'number' ? [body['year']] : [2026, 2025],
        fetched: 12,
        inserted: 3,
        updated: 9,
        errors: [],
      })
      return
    }

    if (method === 'POST' && path.endsWith('/promote-supplier')) {
      await json({
        supplier: {
          id: '33333333-3333-4333-8333-333333333333',
          name: 'Alpha Reinigung GmbH',
          relationship_type: 'subcontracting_partner',
        },
        linked_awards: 2,
        created: true,
      })
      return
    }

    if (method === 'POST' && path.endsWith('/draft-outreach')) {
      const language = body?.['language'] === 'de_en' ? 'de_en' : 'de'
      await json(publishedDraft(language))
      return
    }

    if (method === 'PUT' && path.endsWith('/draft-outreach')) {
      const language = body?.['language'] === 'de_en' ? 'de_en' : 'de'
      const draft = publishedDraft(language)
      await json({
        ...draft,
        subject: String(body?.['subject'] ?? draft.subject),
        body: String(body?.['body'] ?? draft.body),
        status: 'pending_review',
        zoho_saved: false,
        zoho_error: null,
      })
      return
    }

    if (method === 'POST' && path.endsWith('/draft-outreach/send')) {
      await json({ status: 'sent' })
      return
    }

    await route.fulfill({ status: 404, json: { detail: `Unhandled ${method} ${path}` } })
  }

  await page.route(/\/api\/v1\/market-intelligence\//, handler)

  await login(page, fixtures.admin)
  await page.getByRole('link', { name: 'Market Winners', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Market Winners', level: 1 })).toBeVisible()

  // KPI strip and the default winner view.
  await expect(page.getByText('Total awarded tenders', { exact: true })).toBeVisible()
  await expect(page.getByText('10', { exact: true })).toBeVisible()
  await expect(page.getByText('Unique winners', { exact: true })).toBeVisible()
  await expect(page.getByText('1.000.000,00 €', { exact: true })).toBeVisible()
  await expect(page.getByText('Top winner in filter', { exact: true })).toBeVisible()
  await expect(page.getByText('6 wins · 60% share · Large', { exact: true })).toBeVisible()
  await expect(page.getByText('Bundesland distribution', { exact: true })).toBeVisible()
  await expect(page.getByText('Winning companies (2)', { exact: true })).toBeVisible()

  // Hierarchical CPV filter: Select All, category selection, URL state and sync.
  const cpvFilter = page.getByRole('search', { name: 'CPV award categories' })
  await expect(cpvFilter).toBeVisible()
  const selectAllCpv = cpvFilter.getByRole('checkbox', { name: /Select all categories/ })
  await expect(selectAllCpv).toBeChecked()
  await selectAllCpv.click()
  await expect(page).toHaveURL(/cpv_select=none/)
  await expect
    .poll(() => calls.filter((call) => call.path === 'winners').at(-1)?.params.get('select_all'))
    .toBe('false')
  await cpvFilter.getByRole('button', { name: 'Choose codes' }).click()
  await cpvFilter.getByText('Waste and refuse bags', { exact: true }).click()
  await cpvFilter.getByRole('checkbox', { name: 'Select all Waste and refuse bags' }).click()
  await expect(page).toHaveURL(/cpv_categories=waste_bags/)
  await expect
    .poll(() => calls.filter((call) => call.path === 'winners').at(-1)?.params.get('cpv_categories'))
    .toBe('waste_bags')
  await page.getByRole('button', { name: 'Sync Last 5 Years' }).click()
  await expect
    .poll(() => syncBodies.at(-1)?.['cpv_categories'])
    .toEqual(['waste_bags'])
  syncBodies.length = 0
  await cpvFilter.getByRole('button', { name: 'Select all', exact: true }).click()
  await expect(page).not.toHaveURL(/cpv_(select|categories|codes)=/)
  await expect(selectAllCpv).toBeChecked()

  const alphaRow = page.getByRole('row').filter({ hasText: 'Alpha Reinigung GmbH' })
  await expect(alphaRow).toBeVisible()
  await expect(alphaRow.getByText('Large', { exact: true })).toBeVisible()
  await expect(alphaRow.getByText('Bayern (66.7%)', { exact: false })).toBeVisible()
  await expect(alphaRow.getByRole('progressbar', { name: 'Win share' })).toHaveAttribute(
    'aria-valuenow',
    '60',
  )
  const betaRow = page.getByRole('row').filter({ hasText: 'Beta Hygiene AG' })
  await expect(betaRow.getByText('Medium', { exact: true })).toBeVisible()

  // Bundesland filter: request and KPI scope update.
  await page.getByLabel('Bundesland', { exact: true }).click()
  await page.getByRole('option', { name: 'Bayern', exact: true }).click()
  await expect
    .poll(() => calls.filter((call) => call.path === 'winners').at(-1)?.params.get('bundesland'))
    .toBe('Bayern')
  await expect(page.getByText('Top winner in Bayern', { exact: true })).toBeVisible()
  await expect(page.getByText('4 wins · 50% share · Large', { exact: true })).toBeVisible()

  await page.getByRole('button', { name: 'Clear filters', exact: true }).click()
  await expect(page.getByText('Top winner in filter', { exact: true })).toBeVisible()

  // Year filter: only the 2025 winner remains.
  await page.getByLabel('Year', { exact: true }).click()
  await page.getByRole('option', { name: '2025', exact: true }).click()
  await expect
    .poll(() => calls.filter((call) => call.path === 'winners').at(-1)?.params.get('year'))
    .toBe('2025')
  await expect(page.getByText('Winning companies (1)', { exact: true })).toBeVisible()
  await expect(page.getByRole('row').filter({ hasText: 'Beta Hygiene AG' })).toBeVisible()
  await expect(page.getByRole('row').filter({ hasText: 'Alpha Reinigung GmbH' })).toHaveCount(0)

  await page.getByRole('button', { name: 'Clear filters', exact: true }).click()

  // Awarded tender view and its independent sorting.
  await page.getByRole('button', { name: 'By awarded tender', exact: true }).click()
  await expect(page.getByText('Awarded tenders (3)', { exact: true })).toBeVisible()
  const alphaAwardRow = page.getByRole('row').filter({ hasText: 'Rahmenvertrag Reinigung Stadt München' })
  await expect(alphaAwardRow).toBeVisible()
  await expect(alphaAwardRow.getByText('Large', { exact: true })).toBeVisible()

  await page.getByLabel('Sort by', { exact: true }).click()
  await page.getByRole('option', { name: 'Awarded value', exact: true }).click()
  await expect
    .poll(() => calls.filter((call) => call.path === 'awards').at(-1)?.params.get('sort_by'))
    .toBe('awarded_value_net')
  await expect(page.getByRole('row').nth(1)).toContainText('Rahmenvertrag Reinigung Stadt München')

  await page.getByRole('button', { name: 'By winner company', exact: true }).click()
  await page.getByLabel('Sort by', { exact: true }).click()
  await page.getByRole('option', { name: 'Contract value', exact: true }).click()
  await expect
    .poll(() => calls.filter((call) => call.path === 'winners').at(-1)?.params.get('sort_by'))
    .toBe('total_awarded_value_net')

  // Winner profile drawer with state, year and authority breakdowns.
  await page.getByRole('button', { name: 'Alpha Reinigung GmbH', exact: true }).click()
  const drawer = page.getByRole('dialog')
  await expect(drawer).toBeVisible()
  await expect(drawer.getByRole('heading', { name: 'State-by-state breakdown' })).toBeVisible()
  await expect(drawer.getByRole('heading', { name: 'Year-by-year trend' })).toBeVisible()
  await expect(drawer.getByRole('heading', { name: 'Top contracting authorities' })).toBeVisible()
  await expect(drawer.getByRole('heading', { name: 'All awarded tenders' })).toBeVisible()
  await expect(drawer.getByText('Stadt München').first()).toBeVisible()
  await expect(drawer.getByText('Rahmenvertrag Reinigung Stadt München')).toBeVisible()

  await drawer
    .getByRole('row')
    .filter({ hasText: 'Rahmenvertrag Reinigung Stadt München' })
    .getByRole('button', { name: 'Promote Alpha Reinigung GmbH' })
    .click()
  await expect(page.getByText('Winner promoted to supplier directory', { exact: true })).toBeVisible()
  await expect(page.getByText('Alpha Reinigung GmbH · 2 awarded tender(s) linked.')).toBeVisible()

  await drawer.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(drawer).toBeHidden()

  // Outreach draft: generate, switch language, save, then explicitly send.
  await page
    .getByRole('row')
    .filter({ hasText: 'Alpha Reinigung GmbH' })
    .getByRole('button', { name: 'Draft email' })
    .click()
  const outreach = page.getByRole('dialog', { name: 'Partnership outreach draft' })
  await expect(outreach).toBeVisible()
  await expect(outreach.getByLabel('To (winner contact)')).toHaveValue(
    'kontakt@alpha-reinigung.de',
  )
  await expect(outreach.getByLabel('Subject')).toHaveValue(
    'Glückwunsch zum Zuschlag – Rahmenvertrag Reinigung Stadt München',
  )
  await expect(outreach.getByLabel('Body')).toHaveValue(/Glückwunsch zum Zuschlag/)

  await outreach.getByLabel('Language', { exact: true }).selectOption('de_en')
  await expect
    .poll(() => calls.filter((call) => call.method === 'POST' && call.path.endsWith('/draft-outreach')).at(-1)?.body?.['language'])
    .toBe('de_en')
  await expect(outreach.getByLabel('Body')).toHaveValue(/Congratulations on the award/)
  await expect(outreach.getByLabel('Subject')).toHaveValue(/Partnership – Rahmenvertrag/)

  await outreach.getByRole('button', { name: 'Save Draft', exact: true }).click()
  await expect
    .poll(() => calls.filter((call) => call.method === 'PUT').at(-1)?.body?.['status'])
    .toBe('pending_review')
  await expect(page.getByText('Draft saved for review', { exact: true })).toBeVisible()

  await outreach.getByRole('button', { name: 'Send Now', exact: true }).click()
  await expect(
    outreach.getByText('Draft only · review before sending · nothing is sent automatically.'),
  ).toBeVisible()
  await outreach.getByRole('button', { name: 'Confirm send now', exact: true }).click()
  await expect
    .poll(() => calls.filter((call) => call.path.endsWith('/draft-outreach/send')).at(-1)?.body?.['confirm'])
    .toBe(true)
  await expect(page.getByText('Outreach e-mail sent', { exact: true })).toBeVisible()
  await expect(outreach).toBeHidden()

  // Sync controls: rolling five-year default and additive year backfill.
  await page.getByRole('button', { name: 'Sync Last 5 Years', exact: true }).click()
  await expect.poll(() => syncBodies.length).toBe(1)
  expect(syncBodies[0]).toEqual({ select_all: true })
  await expect(page.getByText('Award notices synced', { exact: true }).first()).toBeVisible()
  await expect(page.getByText('12 fetched, 3 new, 9 updated.').first()).toBeVisible()

  await page.getByLabel('Specific year (optional)').fill('2021')
  await page.getByRole('button', { name: 'Backfill 2021', exact: true }).click()
  await expect.poll(() => syncBodies.length).toBe(2)
  expect(syncBodies[1]).toEqual({ year: 2021, select_all: true })
})

test('market winners cross-page winner profile, sync controls and post-send invalidation', async ({
  page,
}) => {
  const calls: RecordedCall[] = []
  const syncBodies: Record<string, unknown>[] = []

  await page.route('**/api/v1/tenders/cpv-categories', (route) =>
    route.fulfill({ status: 200, json: { categories: [], total_codes: 0, default_select_all: true } }),
  )
  await page.route(/\/api\/v1\/market-intelligence\//, async (route: Route) => {
    const request = route.request()
    const method = request.method()
    const url = new URL(request.url())
    const path = url.pathname.replace('/api/v1/market-intelligence/', '')
    const params = url.searchParams
    const body =
      request.postData() !== null && request.postData() !== ''
        ? (JSON.parse(request.postData() ?? '{}') as Record<string, unknown>)
        : null
    calls.push({ method, path, params, body })
    const json = async (payload: unknown): Promise<void> => {
      await route.fulfill({ status: 200, json: payload })
    }

    if (method === 'GET' && path === 'years') {
      await json({ years: [2026, 2025, 2024] })
      return
    }
    if (method === 'GET' && path === 'winners') {
      const search = params.get('search')?.toLowerCase() ?? ''
      if (search.includes('alpha')) {
        await json({ winners: [alphaWinner], count: 1, limit: 25, offset: 0 })
      } else {
        // Simulate the default 25-row page slice not containing the Alpha winner.
        await json({ winners: [betaWinner], count: 2, limit: 25, offset: 0 })
      }
      return
    }
    if (method === 'GET' && path === 'awards') {
      await json({ awards: ALL_AWARDS, count: ALL_AWARDS.length, limit: 25, offset: 0 })
      return
    }
    if (method === 'GET' && path === 'analytics') {
      await json(analyticsFor(ALL_WINNERS, params))
      return
    }
    if (method === 'POST' && path === 'sync') {
      syncBodies.push(body ?? {})
      await json({
        years: [2026, 2025, 2024, 2023, 2022],
        fetched: 5,
        inserted: 1,
        updated: 4,
        errors: [],
      })
      return
    }
    if (method === 'POST' && path.endsWith('/draft-outreach/send')) {
      await json({ status: 'sent' })
      return
    }
    if (method === 'POST' && path.endsWith('/draft-outreach')) {
      const language = body?.['language'] === 'de_en' ? 'de_en' : 'de'
      await json(publishedDraft(language))
      return
    }
    await route.fulfill({ status: 404, json: { detail: `Unhandled ${method} ${path}` } })
  })

  await login(page, fixtures.admin)
  await page.goto('/market-intelligence')
  await expect(page.getByRole('heading', { name: 'Market Winners', level: 1 })).toBeVisible()

  await page.getByRole('button', { name: 'By awarded tender', exact: true }).click()
  await expect(page.getByText('Awarded tenders (3)', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Alpha Reinigung GmbH', exact: true }).first().click()
  await expect
    .poll(() =>
      calls.some(
        (call) =>
          call.method === 'GET' &&
          call.path === 'winners' &&
          call.params.get('search') === 'Alpha Reinigung GmbH',
      ),
    )
    .toBe(true)
  const drawer = page.getByRole('dialog')
  await expect(drawer).toBeVisible()
  await expect(drawer.getByRole('heading', { name: 'Alpha Reinigung GmbH' })).toBeVisible()
  await drawer.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(drawer).toBeHidden()

  const preSyncAwards = calls.filter(
    (call) => call.method === 'GET' && call.path === 'awards',
  ).length
  const preSyncAnalytics = calls.filter(
    (call) => call.method === 'GET' && call.path === 'analytics',
  ).length
  await page.getByLabel('Keyword (optional)').fill('  Reinigung  ')
  await page.getByRole('button', { name: 'Sync Last 5 Years', exact: true }).click()
  await expect.poll(() => syncBodies.length).toBe(1)
  expect(syncBodies[0]['keyword']).toBe('Reinigung')
  expect(syncBodies[0]['year']).toBeUndefined()
  await expect(page.getByText('Award notices synced', { exact: true }).first()).toBeVisible()
  await expect
    .poll(() => calls.filter((call) => call.method === 'GET' && call.path === 'awards').length)
    .toBeGreaterThan(preSyncAwards)
  await expect
    .poll(() => calls.filter((call) => call.method === 'GET' && call.path === 'analytics').length)
    .toBeGreaterThan(preSyncAnalytics)

  await page.getByLabel('Specific year (optional)').fill('1999')
  await expect(page.getByRole('button', { name: 'Backfill 1999', exact: true })).toBeDisabled()
  await expect(page.getByText('Enter a 4-digit year between 2000 and 2100.')).toBeVisible()
  await page.getByLabel('Specific year (optional)').fill('2021')
  await expect(page.getByRole('button', { name: 'Backfill 2021', exact: true })).toBeEnabled()

  const awardsBefore = calls.filter((call) => call.method === 'GET' && call.path === 'awards').length
  const analyticsBefore = calls.filter(
    (call) => call.method === 'GET' && call.path === 'analytics',
  ).length
  await page
    .getByRole('row')
    .filter({ hasText: 'Hygieneartikel für bayerische Behörden' })
    .getByRole('button', { name: 'Draft email' })
    .click()
  const outreach = page.getByRole('dialog', { name: 'Partnership outreach draft' })
  await expect(outreach).toBeVisible()
  await outreach.getByRole('button', { name: 'Send Now', exact: true }).click()
  await outreach.getByRole('button', { name: 'Confirm send now', exact: true }).click()
  await expect(page.getByText('Outreach e-mail sent', { exact: true })).toBeVisible()
  await expect(outreach).toBeHidden()
  await expect
    .poll(() => calls.filter((call) => call.method === 'GET' && call.path === 'awards').length)
    .toBeGreaterThan(awardsBefore)
  await expect
    .poll(() => calls.filter((call) => call.method === 'GET' && call.path === 'analytics').length)
    .toBeGreaterThan(analyticsBefore)
})

test('winner promotion invalidates master-data caches', async ({ page }) => {
  const facetsCalls: string[] = []
  await page.route('**/api/v1/tenders/cpv-categories', (route) =>
    route.fulfill({ status: 200, json: { categories: [], total_codes: 0, default_select_all: true } }),
  )
  await page.route('**/api/v1/suppliers/facets', async (route) => {
    facetsCalls.push(route.request().url())
    await route.fulfill({ status: 200, json: { countries: [], categories: [] } })
  })
  await page.route('**/api/v1/suppliers?*', (route) =>
    route.fulfill({
      status: 200,
      json: { suppliers: [], count: 0, limit: 25, offset: 0 },
    }),
  )
  await page.route(/\/api\/v1\/market-intelligence\//, async (route: Route) => {
    const request = route.request()
    const method = request.method()
    const url = new URL(request.url())
    const path = url.pathname.replace('/api/v1/market-intelligence/', '')
    const params = url.searchParams
    if (method === 'GET' && path === 'years') {
      await route.fulfill({ status: 200, json: { years: [2026, 2025] } })
      return
    }
    if (method === 'GET' && path === 'winners') {
      const winners = scopedWinners(params)
      await route.fulfill({
        status: 200,
        json: { winners, count: winners.length, limit: 25, offset: 0 },
      })
      return
    }
    if (method === 'GET' && path === 'awards') {
      await route.fulfill({
        status: 200,
        json: { awards: ALL_AWARDS, count: ALL_AWARDS.length, limit: 25, offset: 0 },
      })
      return
    }
    if (method === 'GET' && path === 'analytics') {
      await route.fulfill({
        status: 200,
        json: analyticsFor(scopedWinners(params), params),
      })
      return
    }
    if (method === 'POST' && path.endsWith('/promote-supplier')) {
      await route.fulfill({
        status: 200,
        json: {
          supplier: {
            id: '33333333-3333-4333-8333-333333333333',
            name: 'Alpha Reinigung GmbH',
            relationship_type: 'subcontracting_partner',
          },
          linked_awards: 2,
          winner_normalized_key: ALPHA_KEY,
          created: true,
        },
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: `Unhandled ${method} ${path}` } })
  })

  await login(page, fixtures.admin)
  await page.goto('/master-data/suppliers')
  await expect(page.getByRole('heading', { name: 'Suppliers', level: 1 })).toBeVisible()
  await expect.poll(() => facetsCalls.length).toBeGreaterThanOrEqual(1)
  const initialFacetsCalls = facetsCalls.length

  await page.getByRole('link', { name: 'Market Winners', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Market Winners', level: 1 })).toBeVisible()
  await page
    .getByRole('row')
    .filter({ hasText: 'Alpha Reinigung GmbH' })
    .getByRole('button', { name: 'Promote', exact: true })
    .click()
  await expect(page.getByText('Winner promoted to supplier directory', { exact: true })).toBeVisible()

  await page.getByRole('link', { name: 'Suppliers', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Suppliers', level: 1 })).toBeVisible()
  await expect.poll(() => facetsCalls.length).toBeGreaterThan(initialFacetsCalls)
})
