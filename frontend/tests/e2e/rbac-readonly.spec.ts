import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

test('sales users get read-only master data, email and private-sector access', async ({ page }) => {
  await login(page, fixtures.sales)

  await page.getByRole('link', { name: 'Suppliers', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Suppliers', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Create supplier' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Import Excel' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^Edit supplier / })).toHaveCount(0)

  await page.getByRole('link', { name: 'Customers', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Customers', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Create customer' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^Edit customer / })).toHaveCount(0)

  await page.getByRole('link', { name: 'Email Accounts', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Connected Email Accounts', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Connect Zoho Mail (EU)' })).toHaveCount(0)

  await page.getByRole('link', { name: 'Private Sector', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Private Sector', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add Source URL' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Import CSV' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Run Private Discovery & Fetch' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Qualify Leads' })).toBeVisible()

  await page.getByRole('link', { name: 'Market Winners', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Market Winners', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Sync Last 5 Years' })).toBeVisible()

  await page.getByRole('link', { name: 'Tenders', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Hide hard blockers', exact: true })).toBeVisible()
  await expect(
    page.getByRole('button', { name: 'Notifications', exact: false }).first(),
  ).toBeVisible()
})

test('approvers get read-only actions on master data, email, private sector and market', async ({
  page,
}) => {
  await login(page, fixtures.approver)

  await page.getByRole('link', { name: 'Suppliers', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Suppliers', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Create supplier' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^Edit supplier / })).toHaveCount(0)

  await page.getByRole('link', { name: 'Email Accounts', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Connected Email Accounts', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Connect Zoho Mail (EU)' })).toHaveCount(0)

  await page.getByRole('link', { name: 'Private Sector', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Private Sector', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add Source URL' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Import CSV' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Run Private Discovery & Fetch' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Qualify Leads' })).toHaveCount(0)

  await page.getByRole('link', { name: 'Market Winners', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Market Winners', level: 1 })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Sync Last 5 Years' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Promote', exact: true })).toHaveCount(0)

  await expect(
    page.getByRole('button', { name: 'Notifications', exact: false }).first(),
  ).toBeVisible()
})
