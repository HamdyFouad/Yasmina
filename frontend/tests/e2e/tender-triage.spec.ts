import { expect, test, type APIRequestContext } from '@playwright/test'

import { fixtures, login } from './fixtures'

async function createUnscoredTender(request: APIRequestContext): Promise<string> {
  const tokenResponse = await request.post('/api/v1/auth/token', {
    data: { username: fixtures.admin.username, password: fixtures.admin.password },
  })
  expect(tokenResponse.ok()).toBeTruthy()
  const { access_token: token } = (await tokenResponse.json()) as { access_token: string }

  const tenderNumber = `E2E-TRIAGE-${Date.now()}`
  const response = await request.post('/api/v1/tenders', {
    headers: { Authorization: `Bearer ${token}` },
    data: {
      title: `E2E Triage ${tenderNumber}`,
      buyer_name: 'E2E Triage Buyer',
      tender_number: tenderNumber,
      deadline_at: '2030-06-30T12:00:00Z',
      positions: [
        {
          pos_nr: '1',
          short_text: 'Nitrilhandschuhe blau Gr. M',
          quantity: '100.0000',
          unit: 'STUECK',
        },
      ],
    },
  })
  expect(response.ok()).toBeTruthy()
  const payload = (await response.json()) as { tender: { tender_number: string } }
  return payload.tender.tender_number
}

test('tender triage: missing links, readiness badges and bulk qualification', async ({
  page,
  request,
}) => {
  const triageTenderNumber = await createUnscoredTender(request)

  await login(page, fixtures.admin)
  await page.getByRole('link', { name: 'Tenders', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Tenders & pipeline', level: 1 })).toBeVisible()

  // Isolate the quarantine tender: it has no positions, documents or portal links.
  await page.getByLabel('Search tenders').fill(fixtures.quarantine_tender_number)
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  const missingRow = page.getByRole('row').filter({ hasText: fixtures.quarantine_tender_number })
  await expect(missingRow).toBeVisible()

  await expect(missingRow.getByText('0 docs', { exact: true })).toBeVisible()
  await expect(missingRow.getByText('0 pos', { exact: true })).toBeVisible()
  await expect(missingRow.getByText('No portal link', { exact: true })).toBeVisible()
  await expect(missingRow.getByText('No document URL', { exact: true })).toBeVisible()

  await missingRow.getByRole('button', { name: 'Open' }).click()
  const sheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(sheet).toBeVisible()

  const readiness = sheet.getByRole('group', { name: 'Tender readiness' })
  await expect(readiness).toContainText('0 positions')
  await expect(readiness).toContainText('0 docs')
  await expect(readiness.getByText('No portal link', { exact: true })).toBeVisible()
  await expect(readiness.getByText('No document URL', { exact: true })).toBeVisible()

  await expect(sheet.getByRole('button', { name: 'No portal link', exact: true })).toBeDisabled()
  await expect(sheet.getByRole('button', { name: 'No document URL', exact: true })).toBeDisabled()
  await expect(sheet.getByText('No positions were extracted.')).toBeVisible()

  await page.keyboard.press('Escape')
  await expect(sheet).toBeHidden()

  // A freshly created tender is guaranteed unscored and appears in the batch.
  await page.getByLabel('Search tenders').fill(triageTenderNumber)
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  const unscoredRow = page.getByRole('row').filter({ hasText: triageTenderNumber })
  await expect(unscoredRow).toBeVisible()
  await expect(unscoredRow.getByText('Unscored', { exact: true })).toBeVisible()

  // Bulk qualification scores every stale/unscored tender and switches the board
  // to the best-fit ranking.
  await page.getByRole('button', { name: 'Qualify unscored' }).click()
  await expect(page.getByText(/Unscored tenders qualified/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Best fit first' })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await expect(unscoredRow.getByText('Unscored', { exact: true })).toHaveCount(0)

  const readinessFilter = page.getByRole('group', { name: 'Filter tenders by readiness' })
  await readinessFilter.getByRole('button', { name: 'Missing docs', exact: true }).click()
  await expect(
    readinessFilter.getByRole('button', { name: 'Missing docs', exact: true }),
  ).toHaveAttribute('aria-pressed', 'true')
  await expect(unscoredRow).toBeVisible()

  await readinessFilter.getByRole('button', { name: 'Ready', exact: true }).click()
  await expect(
    readinessFilter.getByRole('button', { name: 'Ready', exact: true }),
  ).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByText('No tenders found')).toBeVisible()

  await readinessFilter.getByRole('button', { name: 'All readiness', exact: true }).click()
  await expect(unscoredRow).toBeVisible()
})
