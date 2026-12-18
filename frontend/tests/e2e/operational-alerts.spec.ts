import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

const ALERTS = [
  {
    id: 'clamav-quarantine',
    severity: 'critical',
    title: 'ClamAV quarantines',
    message: '1 quarantined ingestion job(s) need review.',
    count: 1,
    href: '/ops/workers#ingestion-quarantine',
  },
  {
    id: 'dead-letter',
    severity: 'warning',
    title: 'Dead-letter queue',
    message: '1 ingestion job(s) exhausted their retry budget.',
    count: 1,
    href: '/ops/workers#ingestion-dead-letter',
  },
  {
    id: 'outbox-failures',
    severity: 'warning',
    title: 'ERPNext outbox failures',
    message: '1 quotation sync job(s) failed.',
    count: 1,
    href: '/ops/outbox?status=failed',
  },
  {
    id: 'supplier-replies',
    severity: 'warning',
    title: 'Supplier replies',
    message: '1 unread supplier reply/replies linked to tenders.',
    count: 1,
    href: '/email-accounts?filter=supplier&account=00000000-0000-4000-8000-000000000001&message=00000000-0000-4000-8000-000000000002',
  },
]

test('operational alerts deep-link to their remediation queues', async ({ page }) => {
  await page.route('**/api/v1/ops/notifications', (route) =>
    route.fulfill({
      status: 200,
      json: { alerts: ALERTS, count: 4, total_count: 4 },
    }),
  )

  await login(page, fixtures.admin)

  const openAlerts = async (): Promise<void> => {
    // Toasts can overlap the header action right after sign-in; dispatch the
    // button's click directly so the deep-link test is not timing-dependent.
    await page.getByRole('button', { name: 'Notifications (4)' }).evaluate((element) => {
      const button = element as HTMLButtonElement
      button.click()
    })
  }
  const clickAlert = async (name: RegExp): Promise<void> => {
    const link = page.getByRole('link', { name })
    await link.waitFor({ state: 'visible' })
    // The popover can extend past the viewport on smaller CI viewports.
    await link.evaluate((element) => {
      const anchor = element as HTMLAnchorElement
      anchor.click()
    })
  }
  await openAlerts()
  await clickAlert(/ClamAV quarantines/)
  await expect(page).toHaveURL(/\/ops\/workers#ingestion-quarantine$/)
  await expect(page.getByRole('heading', { name: 'Quarantined tenders' })).toBeVisible()

  await openAlerts()
  await clickAlert(/Dead-letter queue/)
  await expect(page).toHaveURL(/\/ops\/workers#ingestion-dead-letter$/)
  await expect(page.getByRole('heading', { name: 'Dead-letter queue' })).toBeVisible()

  await openAlerts()
  await clickAlert(/ERPNext outbox failures/)
  await expect(page).toHaveURL(/\/ops\/outbox\?status=failed$/)
  await expect(page.getByRole('combobox', { name: 'Status' })).toContainText('Failed')

  await openAlerts()
  await clickAlert(/Supplier replies/)
  await expect(page).toHaveURL(/\/email-accounts\?filter=supplier/)
  await expect(page.getByRole('heading', { name: 'Connected Email Accounts', level: 1 })).toBeVisible()
})
