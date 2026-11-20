import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

test('supplier bulk import downloads a template and submits a workbook', async ({ page }) => {
  await login(page, fixtures.admin)
  await page.goto('/master-data/suppliers')
  await expect(page.getByRole('heading', { name: 'Suppliers', level: 1 })).toBeVisible()

  await page.getByRole('button', { name: 'Import Excel' }).click()
  const dialog = page.getByRole('dialog', { name: 'Bulk import suppliers' })
  await expect(dialog).toBeVisible()

  await page.route('**/api/v1/suppliers/import/template', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      headers: {
        'Content-Disposition': 'attachment; filename="yasmina-supplier-import-template.xlsx"',
      },
      body: Buffer.from('e2e template'),
    })
  })
  await page.route('**/api/v1/suppliers/import', async (route) => {
    await route.fulfill({
      status: 201,
      contentType: 'application/json',
      body: JSON.stringify({ imported: 2, suppliers: [] }),
    })
  })

  const downloadPromise = page.waitForEvent('download')
  await dialog.getByRole('button', { name: 'Download template' }).click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toBe('yasmina-supplier-import-template.xlsx')

  await dialog.getByLabel('Supplier workbook').setInputFiles({
    name: 'suppliers.xlsx',
    mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    buffer: Buffer.from('e2e supplier workbook'),
  })
  await dialog.getByRole('button', { name: 'Import suppliers' }).click()

  await expect(page.getByText('Suppliers imported', { exact: true })).toBeVisible()
  await expect(page.getByText('2 supplier(s) created', { exact: true })).toBeVisible()
  await expect(dialog).toBeHidden()
})
