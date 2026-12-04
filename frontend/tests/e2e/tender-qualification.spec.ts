import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

test('tender qualification: documents, hard blockers and bid-fit filtering', async ({ page }) => {
  await login(page, fixtures.admin)
  await page.getByRole('link', { name: 'Tenders', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Tenders & pipeline', level: 1 })).toBeVisible()

  await expect(page.getByRole('group', { name: 'Filter tenders by bid fit' })).toBeVisible()
  await page.getByRole('button', { name: 'Recommended', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Recommended', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await page.getByRole('button', { name: 'All', exact: true }).click()
  await page.getByLabel('Search tenders').fill(fixtures.tender_number)
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  const targetRow = page.getByRole('row').filter({ hasText: fixtures.tender_number })
  await expect(targetRow).toBeVisible()
  await targetRow.getByRole('button', { name: 'Open' }).click()
  const sheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(sheet).toBeVisible()
  await expect(sheet.getByRole('heading', { name: 'Bid fit & eligibility' })).toBeVisible()

  const evaluate = sheet.getByRole('button', { name: /Evaluate bid fit|Re-evaluate/ })
  await evaluate.click()
  await expect(page.getByText('Bid fit evaluated', { exact: true })).toBeVisible()
  await expect(sheet.getByText(/\d+\/10/).first()).toBeVisible()

  const eligibility = [
    'Eignungskriterien',
    'Der Bieter muss mindestens 3 vergleichbare öffentliche Referenzen nachweisen.',
    'Zertifizierung ISO 9001 ist zwingend erforderlich.',
  ].join('\n')
  await sheet.locator('input[type="file"]').setInputFiles({
    name: 'eignungskriterien.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(eligibility, 'utf8'),
  })
  await expect(page.getByText('Tender documents uploaded', { exact: true })).toBeVisible()
  await expect(sheet.getByText('eignungskriterien.csv', { exact: true }).first()).toBeVisible()
  // Windows resolves .csv to application/vnd.ms-excel; Linux to text/csv.
  await expect(sheet.getByText(/text\/csv|application\/vnd\.ms-excel/)).toBeVisible()
  // Clean documents intentionally show no scanner badge; only problems get one.
  await expect(sheet.getByText(/^ClamAV /)).toHaveCount(0)

  await sheet.getByRole('button', { name: 'Re-evaluate' }).click()
  await expect(sheet.getByText('Mandatory reference requirement not met')).toBeVisible()
  await expect(sheet.getByText('Required certification missing: iso 9001')).toBeVisible()
  await expect(sheet.getByText(/Hard blockers \(Ausschlusskriterien\)/)).toBeVisible()

  await page.keyboard.press('Escape')
  await page.getByRole('link', { name: 'Bid Fit Profile', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Bid fit profile', level: 1 })).toBeVisible()
  await expect(page.getByRole('radio', { name: /Startup/ })).toBeChecked()
  await expect(page.getByText('Supplier category coverage')).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Core product categories' })).toBeVisible()
})
