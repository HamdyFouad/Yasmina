import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

const REQUIRED_FIELDS = [
  'COMPANY_NAME',
  'COMPANY_STREET',
  'COMPANY_POSTAL_CODE',
  'COMPANY_CITY',
]

test('shows the invoice sender warning until the company address is complete', async ({
  page,
}) => {
  let complete = false

  await page.route('**/api/v1/invoices**', async (route) => {
    const url = new URL(route.request().url())
    if (url.pathname.endsWith('/seller-profile')) {
      await route.fulfill({
        status: 200,
        json: {
          complete,
          missing_fields: complete ? [] : ['COMPANY_STREET', 'COMPANY_POSTAL_CODE'],
          required_fields: REQUIRED_FIELDS,
          company_name: 'OneEuro',
          street: complete ? 'Wohltbergstr. 21' : null,
          postal_code: complete ? '38440' : null,
          city: 'Wolfsburg',
          country_code: 'DE',
          email: 'sales@oneeuro.net',
          phone: '+49 177 1815223',
          vat_id: null,
          message: complete
            ? null
            : 'Official invoice generation is blocked: missing required company address settings (COMPANY_STREET, COMPANY_POSTAL_CODE).',
        },
      })
      return
    }
    await route.fulfill({
      status: 200,
      json: { invoices: [], count: 0, limit: 10, offset: 0 },
    })
  })

  await login(page, fixtures.admin)
  await page.goto('/invoices')

  const warning = page
    .getByRole('status')
    .filter({ hasText: 'Official invoice generation is blocked' })
  await expect(warning).toBeVisible()
  await expect(warning).toContainText('COMPANY_STREET, COMPANY_POSTAL_CODE')

  complete = true
  await page.reload()
  await expect(warning).toBeHidden()
})
