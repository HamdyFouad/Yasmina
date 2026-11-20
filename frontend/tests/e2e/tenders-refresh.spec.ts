import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

test('tenders refresh confirms a completed reload', async ({ page }) => {
  await login(page, fixtures.admin)

  await page.getByRole('link', { name: 'Tenders', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Tenders & pipeline', level: 1 })).toBeVisible()

  await page.getByRole('button', { name: 'Refresh', exact: true }).click()

  const toast = page.locator('[data-sonner-toast]').filter({ hasText: 'Tenders refreshed' })
  await expect(toast).toBeVisible()
  await expect(toast).toContainText(/tender\(s\) visible/)
})
