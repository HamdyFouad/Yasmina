import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

test('supplier directory filters by country and product category', async ({ page }) => {
  const suffix = Date.now().toString()
  const supplierName = `E2E Filter Tissue ${suffix}`

  await login(page, fixtures.admin)
  await page.getByRole('link', { name: 'Suppliers', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Suppliers', level: 1 })).toBeVisible()

  await page.getByRole('button', { name: 'Create supplier' }).click()
  const dialog = page.getByRole('dialog', { name: 'Create supplier' })
  await expect(dialog).toBeVisible()
  await dialog.locator('#supplier-name').fill(supplierName)
  await dialog.locator('#contact-name-0').fill('E2E Filter Contact')
  await dialog.locator('#contact-email-0').fill('filter@example.de')
  await dialog.getByLabel('Product categories').fill('paper_towels')
  await dialog.getByRole('button', { name: 'Add', exact: true }).click()
  await dialog.getByRole('button', { name: 'Save supplier', exact: true }).click()
  await expect(page.getByText('Supplier created', { exact: true })).toBeVisible()
  await expect(dialog).toBeHidden()

  await page.getByLabel('Country', { exact: true }).click()
  await page.getByRole('option', { name: /^DE \(/ }).click()
  await page.getByLabel('Product category', { exact: true }).click()
  await page.getByRole('option', { name: /^Paper towels \(/ }).click()

  await expect(page.getByText('Country: DE', { exact: true })).toBeVisible()
  await expect(page.getByText('Category: Paper towels', { exact: true })).toBeVisible()
  const filteredRow = page.getByRole('row').filter({ hasText: supplierName })
  await expect(filteredRow).toBeVisible()
  await expect(filteredRow).toContainText('Paper towels')
  await expect(page.getByRole('row').filter({ hasText: 'E2E Hygiene Supplier' })).toHaveCount(0)

  await page.getByRole('button', { name: 'Clear filters', exact: true }).click()
  await expect(page.getByText('Country: DE', { exact: true })).toHaveCount(0)
  await expect(page.getByText('Category: Paper towels', { exact: true })).toHaveCount(0)
})
