import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

test('tender CPV filters narrow the board and persist in the URL', async ({ page }) => {
  await login(page, fixtures.admin)
  await page.getByRole('link', { name: 'Tenders', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Tenders & pipeline', level: 1 })).toBeVisible()

  const selectAll = page.getByRole('checkbox', { name: /Select all categories/ })
  await expect(selectAll).toBeChecked()
  await expect(page.getByText(/All \d+ CPV codes selected\./)).toBeVisible()

  await selectAll.click()
  await expect(selectAll).not.toBeChecked()
  await expect(page.getByText('No tenders match the selected status, bid-fit and CPV filters.')).toBeVisible()
  await expect(page).toHaveURL(/cpv_select=none/)

  await page.getByRole('button', { name: 'Choose codes' }).click()
  await page.getByText('Waste and refuse bags', { exact: true }).click()
  const wasteCategory = page.getByRole('checkbox', {
    name: 'Select all Waste and refuse bags',
  })
  await expect(wasteCategory).not.toBeChecked()
  await wasteCategory.click()
  await expect(wasteCategory).toBeChecked()
  await expect(selectAll).toHaveJSProperty('indeterminate', true)
  await expect(page).toHaveURL(/cpv_categories=waste_bags/)

  await expect(page.getByRole('row').filter({ hasText: fixtures.tender_number })).toBeVisible()
  await expect(
    page.getByRole('row').filter({ hasText: fixtures.quarantine_tender_number }),
  ).toHaveCount(0)

  await page.getByRole('button', { name: 'Select all', exact: true }).click()
  await expect(selectAll).toBeChecked()
  await expect(page).not.toHaveURL(/cpv_(select|categories|codes)=/)
  await expect(
    page.getByRole('row').filter({ hasText: fixtures.quarantine_tender_number }),
  ).toBeVisible()
})
