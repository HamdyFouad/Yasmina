import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

const EXPORT_DATE = '2026-12-02'

interface ExportTarget {
  route: string
  heading: string
  filenameBase: string
}

const TARGETS: ExportTarget[] = [
  {
    route: '/market-intelligence',
    heading: 'Market Winners',
    filenameBase: 'yasmina-market-winners',
  },
  { route: '/master-data/suppliers', heading: 'Suppliers', filenameBase: 'yasmina-suppliers' },
  { route: '/master-data/customers', heading: 'Customers', filenameBase: 'yasmina-customers' },
  { route: '/tenders', heading: 'Tenders & pipeline', filenameBase: 'yasmina-tenders' },
]

for (const target of TARGETS) {
  test(`exports Excel and PDF from ${target.heading}`, async ({ page }) => {
    await page.route(/\/api\/v1\/(market-intelligence|suppliers|customers|tenders)\/export/, async (route) => {
      const format = new URL(route.request().url()).searchParams.get('format') === 'pdf' ? 'pdf' : 'xlsx'
      await route.fulfill({
        status: 200,
        headers: {
          'Content-Type':
            format === 'pdf'
              ? 'application/pdf'
              : 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
          'Content-Disposition': `attachment; filename="${target.filenameBase}-${EXPORT_DATE}.${format}"`,
          'X-Content-Type-Options': 'nosniff',
        },
        body:
          format === 'pdf'
            ? Buffer.from('%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n')
            : Buffer.from('PK\u0003\u0004yasmina-export'),
      })
    })

    await login(page, fixtures.admin)
    await page.goto(target.route)
    await expect(page.getByRole('heading', { name: target.heading, level: 1 })).toBeVisible()

    const exportButton = page.getByRole('button', { name: 'Export', exact: true })
    await expect(exportButton).toBeEnabled()

    await exportButton.click()
    const excelDownloadPromise = page.waitForEvent('download')
    await page.getByRole('menuitem', { name: 'Export Excel (.xlsx)' }).click()
    const excelDownload = await excelDownloadPromise
    expect(excelDownload.suggestedFilename()).toBe(`${target.filenameBase}-${EXPORT_DATE}.xlsx`)
    await expect(exportButton).toBeEnabled()

    await exportButton.click()
    const pdfDownloadPromise = page.waitForEvent('download')
    await page.getByRole('menuitem', { name: 'Export PDF' }).click()
    const pdfDownload = await pdfDownloadPromise
    expect(pdfDownload.suggestedFilename()).toBe(`${target.filenameBase}-${EXPORT_DATE}.pdf`)
    await expect(exportButton).toBeEnabled()
  })
}

test('Market Winners exports the active winners/awards scope', async ({ page }) => {
  const scopes: string[] = []
  await page.route(/\/api\/v1\/market-intelligence\/export/, async (route) => {
    const format = new URL(route.request().url()).searchParams.get('format') === 'pdf' ? 'pdf' : 'xlsx'
    scopes.push(new URL(route.request().url()).searchParams.get('scope') ?? '')
    await route.fulfill({
      status: 200,
      headers: {
        'Content-Type':
          format === 'pdf'
            ? 'application/pdf'
            : 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'Content-Disposition': `attachment; filename="yasmina-market-${scopes.at(-1)}.${format}"`,
      },
      body: format === 'pdf' ? Buffer.from('%PDF-1.4\n%%EOF\n') : Buffer.from('PK\u0003\u0004scope'),
    })
  })

  await login(page, fixtures.admin)
  await page.goto('/market-intelligence')
  await expect(page.getByRole('heading', { name: 'Market Winners', level: 1 })).toBeVisible()

  await page.getByRole('button', { name: 'By awarded tender' }).click()
  await page.getByRole('button', { name: 'Export', exact: true }).click()
  const downloadPromise = page.waitForEvent('download')
  await page.getByRole('menuitem', { name: 'Export Excel (.xlsx)' }).click()
  await downloadPromise

  expect(scopes).toEqual(['awards'])
})
