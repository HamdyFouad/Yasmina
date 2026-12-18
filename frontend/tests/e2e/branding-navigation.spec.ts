import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

const CUSTOM_LOGO_PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
  'base64',
)

const EXPECTED_NAV_HREFS = [
  '/',
  '/company-profile',
  '/audit',
  '/tenders',
  '/market-intelligence',
  '/private-sector',
  '/offers',
  '/procurement',
  '/invoices',
  '/reporting',
  '/master-data/suppliers',
  '/master-data/customers',
  '/email-accounts',
  '/admin/catalog',
  '/admin/users',
  '/ops/outbox',
  '/ops/workers',
  '/settings',
]

test('navigation is grouped into ordered collapsible sections and shows By H & A', async ({
  page,
}) => {
  await page.goto('/forgot-password')
  await expect(page).toHaveTitle(/Yasmina · By H & A/)
  await expect(page.getByText('By H & A', { exact: true }).first()).toBeVisible()
  await expect(page.getByText(/Day 2 Operations/i)).toHaveCount(0)

  await login(page, fixtures.admin)
  const primaryNav = page.getByRole('navigation', { name: 'Primary' })
  await expect(primaryNav).toBeVisible()

  const sectionButtons = primaryNav.locator('h2 > button')
  await expect(sectionButtons).toHaveCount(4)
  await expect
    .poll(() => sectionButtons.allTextContents())
    .toEqual([
      'Overview',
      'Tenders & Market Intelligence',
      'Commercial & Operations',
      'Administration & Integrations',
    ])

  await expect
    .poll(() => primaryNav.locator('a').evaluateAll((links) => links.map((link) => link.getAttribute('href'))))
    .toEqual(EXPECTED_NAV_HREFS)

  // Subgroups keep Master Data and Ops / Outbox clearly labeled.
  await expect(primaryNav.getByText('Master Data', { exact: true })).toBeVisible()
  await expect(primaryNav.getByText('Ops / Outbox', { exact: true })).toBeVisible()

  // All sections start expanded and can be collapsed and reopened.
  const commercialButton = primaryNav.getByRole('button', {
    name: 'Commercial & Operations',
    exact: true,
  })
  await expect(commercialButton).toHaveAttribute('aria-expanded', 'true')
  await expect(primaryNav.getByRole('link', { name: 'Offers', exact: true })).toBeVisible()
  await commercialButton.click()
  await expect(commercialButton).toHaveAttribute('aria-expanded', 'false')
  await expect(primaryNav.getByRole('link', { name: 'Offers', exact: true })).toBeHidden()
  await commercialButton.click()
  await expect(commercialButton).toHaveAttribute('aria-expanded', 'true')
  await expect(primaryNav.getByRole('link', { name: 'Offers', exact: true })).toBeVisible()

  // Branding appears in both the sidebar and the top bar.
  await expect(page.locator('aside').getByText('By H & A', { exact: true }).first()).toBeVisible()
  await expect(page.locator('header').getByText('By H & A', { exact: true })).toBeVisible()
  await expect(page.getByText(/Day 2/i)).toHaveCount(0)

  // Overview exposes quick links to Bid Fit Profile and Audit Logs without breaking routes.
  const overviewNav = page.getByRole('navigation', { name: 'Overview sections' })
  await expect(overviewNav.getByRole('link', { name: 'Open Bid Fit Profile' })).toBeVisible()
  await overviewNav.getByRole('link', { name: 'Open Audit Logs' }).click()
  await expect(page.getByRole('heading', { name: 'Audit Logs', level: 1 })).toBeVisible()
  await page.goto('/')
  await page.getByRole('link', { name: 'Open Bid Fit Profile' }).click()
  await expect(page.getByRole('heading', { name: 'Bid fit profile', level: 1 })).toBeVisible()

  // Reporting remains reachable through the grouped nav and the actual-margin alias.
  await page.goto('/reporting/actual-margin')
  await expect(page.getByRole('heading', { name: 'Reporting', level: 1 })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Actual vs quoted margin', level: 2 })).toBeVisible()
})

test('grouped navigation hides admin-only links from sales users', async ({ page }) => {
  await login(page, fixtures.sales)
  const primaryNav = page.getByRole('navigation', { name: 'Primary' })
  await expect(primaryNav.getByRole('link', { name: 'Bid Fit Profile', exact: true })).toBeVisible()
  await expect(primaryNav.getByRole('link', { name: 'Audit Logs', exact: true })).toHaveCount(0)
  await expect(primaryNav.getByRole('link', { name: 'Users', exact: true })).toHaveCount(0)
  await expect(primaryNav.getByRole('link', { name: 'Catalog', exact: true })).toHaveCount(0)
  await expect(primaryNav.getByRole('link', { name: 'Workers & Ingestion', exact: true })).toHaveCount(0)
  await expect(primaryNav.getByRole('link', { name: 'Settings', exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Open Bid Fit Profile' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Open Audit Logs' })).toHaveCount(0)
})

test('admin uploads a custom logo that persists across reloads and resets to default', async ({
  browser,
  page,
}) => {
  await login(page, fixtures.admin)
  await page.getByRole('link', { name: 'Settings', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Account settings', level: 1 })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Branding', level: 3 })).toBeVisible()

  const resetButton = page.getByRole('button', { name: 'Reset to default' })
  if (await resetButton.isEnabled()) {
    await resetButton.click()
    await expect(page.getByText('Default Yasmina mark active')).toBeVisible()
  }
  await expect(resetButton).toBeDisabled()

  // Invalid type is rejected client-side before any upload request.
  await page.getByLabel('Logo file').setInputFiles({
    name: 'not-allowed.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from('not a logo'),
  })
  await page.getByRole('button', { name: 'Upload Logo' }).click()
  await expect(page.getByRole('alert')).toContainText('Use a PNG, JPG, WebP or SVG logo file.')

  await page.getByLabel('Logo file').setInputFiles({
    name: 'e2e-logo.png',
    mimeType: 'image/png',
    buffer: CUSTOM_LOGO_PNG,
  })
  await page.getByRole('button', { name: 'Upload Logo' }).click()
  await expect(page.getByText('Logo updated', { exact: true })).toBeVisible()
  await expect(page.getByText('Custom logo active')).toBeVisible()
  await expect(page.getByText('e2e-logo.png')).toBeVisible()

  const customLogos = page.locator('img[data-brand-logo="custom"]:visible')
  await expect(customLogos).toHaveCount(2)
  await expect(customLogos.first()).toHaveAttribute('src', /\/branding\/logo\?v=/)

  await page.reload()
  await expect(page.getByText('Custom logo active')).toBeVisible()
  await expect(page.locator('img[data-brand-logo="custom"]:visible')).toHaveCount(2)

  // A fresh browser context (separate device/session) also sees the stored logo on login.
  const secondContext = await browser.newContext()
  const secondPage = await secondContext.newPage()
  try {
    await secondPage.goto('/login')
    await expect(secondPage.getByText('By H & A', { exact: true }).first()).toBeVisible()
    await expect(
      secondPage.locator('img[data-brand-logo="custom"]:visible').first(),
    ).toBeVisible()
    const metadata = await secondPage.request.get('http://127.0.0.1:5173/api/v1/branding')
    expect(metadata.ok()).toBeTruthy()
    expect((await metadata.json()) as { has_custom_logo: boolean }).toMatchObject({
      has_custom_logo: true,
      tagline: 'By H & A',
    })
  } finally {
    await secondContext.close()
  }

  await page.getByRole('button', { name: 'Reset to default' }).click()
  await expect(page.getByText('Logo reset to default', { exact: true })).toBeVisible()
  await expect(page.getByText('Default Yasmina mark active')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Reset to default' })).toBeDisabled()
  await expect(page.locator('img[data-brand-logo="custom"]')).toHaveCount(0)

  const logoResponse = await page.request.get('http://127.0.0.1:5173/api/v1/branding/logo')
  expect(logoResponse.status()).toBe(404)
  const metadata = await page.request.get('http://127.0.0.1:5173/api/v1/branding')
  expect((await metadata.json()) as { has_custom_logo: boolean }).toMatchObject({
    has_custom_logo: false,
    tagline: 'By H & A',
  })
})
