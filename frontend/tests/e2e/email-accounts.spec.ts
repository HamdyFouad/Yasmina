import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

const ACCOUNT_ID = '44444444-4444-4444-8444-444444444444'
const MESSAGE_ID = '55555555-5555-4555-8555-555555555555'
const TENDER_ID = '66666666-6666-4666-8666-666666666666'

const account = {
  id: ACCOUNT_ID,
  provider: 'zoho_mail',
  region_domain: 'eu',
  email_address: 'sales@oneeuro.net',
  display_name: 'Sales',
  provider_account_id: '42',
  scopes: ['ZohoMail.accounts.READ', 'ZohoMail.messages.ALL'],
  token_expires_at: '2099-01-01T00:00:00Z',
  sync_cursor: null,
  status: 'active',
  last_error: null,
  last_synced_at: '2026-11-28T10:00:00Z',
  is_default_sender: true,
  connected_by: fixtures.admin.username,
  created_at: '2026-11-28T09:00:00Z',
  updated_at: '2026-11-28T10:00:00Z',
  message_count: 1,
}

const message = {
  id: MESSAGE_ID,
  account_id: ACCOUNT_ID,
  provider_message_id: 'zoho-m-1',
  provider_thread_id: 'zoho-t-1',
  folder_id: 'inbox',
  direction: 'inbound',
  from_email: 'supplier@example.de',
  from_name: 'Supplier GmbH',
  to_emails: ['sales@oneeuro.net'],
  cc_emails: [],
  subject: 'RFQ TENDER-E2E-1',
  snippet: 'We can offer the requested hygiene paper.',
  body_text: 'We can offer the requested hygiene paper.',
  received_at: '2026-11-28T10:15:00Z',
  is_unread: true,
  has_attachments: false,
  parsed_quote: null,
  quote_parse_status: null,
  draft_offer_id: null,
  draft_offer_number: null,
  draft_offer_status: null,
  matched_supplier_id: '77777777-7777-4777-8777-777777777777',
  matched_supplier_name: 'Supplier GmbH',
  matched_tender_id: TENDER_ID,
  matched_tender_number: 'TENDER-E2E-1',
  created_at: '2026-11-28T10:15:00Z',
}

test('deep link opens and marks a linked supplier reply read', async ({ page }) => {
  let marked = false
  const readCalls: string[] = []

  await login(page, fixtures.admin)
  await page.route('**/api/v1/email-accounts', async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        oauth_configured: true,
        provider: 'zoho_mail',
        region_domain: 'eu',
        accounts_domain: 'https://accounts.zoho.eu',
        mail_api_base: 'https://mail.zoho.eu/api',
        redirect_uri: 'http://127.0.0.1:8000/api/v1/email-accounts/zoho/callback',
        scopes: ['ZohoMail.accounts.READ', 'ZohoMail.messages.ALL'],
        accounts: [account],
      },
    })
  })
  await page.route('**/api/v1/email-accounts/sync-status', async (route) => {
    await route.fulfill({ status: 200, json: { sync_due_after_seconds: 120, accounts: [] } })
  })
  await page.route('**/api/v1/email-accounts/messages?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        messages: [{ ...message, is_unread: !marked }],
        count: 1,
        limit: 100,
        offset: 0,
      },
    })
  })
  await page.route(`**/api/v1/email-accounts/messages/${MESSAGE_ID}/read`, async (route) => {
    marked = true
    readCalls.push(MESSAGE_ID)
    await route.fulfill({ status: 200, json: { id: MESSAGE_ID, is_unread: false } })
  })

  await page.goto(
    `/email-accounts?filter=supplier&account=${ACCOUNT_ID}&message=${MESSAGE_ID}`,
  )
  await expect(page.getByText('RFQ TENDER-E2E-1')).toBeVisible()
  await expect(page.locator(`#email-message-${MESSAGE_ID}`)).toHaveClass(/ring-2/)
  await expect.poll(() => readCalls).toEqual([MESSAGE_ID])
  await expect(page.getByText('Unread', { exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Mark read' })).toHaveCount(0)
  const filter = page.getByRole('radio', { name: 'Supplier replies' })
  await expect(filter).toBeChecked()
})

test('connects Zoho, shows synced replies and sends an inline reply', async ({ page }) => {
  await login(page, fixtures.admin)

  await page.route('**/api/v1/email-accounts', async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        oauth_configured: true,
        provider: 'zoho_mail',
        region_domain: 'eu',
        accounts_domain: 'https://accounts.zoho.eu',
        mail_api_base: 'https://mail.zoho.eu/api',
        redirect_uri: 'http://127.0.0.1:8000/api/v1/email-accounts/zoho/callback',
        scopes: ['ZohoMail.accounts.READ', 'ZohoMail.messages.ALL'],
        accounts: [account],
      },
    })
  })
  await page.route('**/api/v1/email-accounts/zoho/authorize', async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        authorization_url:
          'https://accounts.zoho.eu/oauth/v2/auth?scope=ZohoMail.accounts.READ%2CZohoMail.messages.ALL&response_type=code&access_type=offline&prompt=consent&state=signed-state',
        state: 'signed-state',
        expires_in: 600,
        scopes: ['ZohoMail.accounts.READ', 'ZohoMail.messages.ALL'],
        region_domain: 'eu',
      },
    })
  })
  await page.route('**/api/v1/email-accounts/sync-status', async (route) => {
    await route.fulfill({
      status: 200,
      json: { sync_due_after_seconds: 120, accounts: [] },
    })
  })
  await page.route('**/api/v1/email-accounts/messages?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: { messages: [message], count: 1, limit: 100, offset: 0 },
    })
  })
  await page.route(`**/api/v1/email-accounts/${ACCOUNT_ID}/send`, async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        status: 'sent',
        message: { ...message, id: '88888888-8888-4888-8888-888888888888', direction: 'outbound' },
      },
    })
  })
  await page.route('https://accounts.zoho.eu/**', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'text/html',
      body: '<html><body><h1>Zoho consent</h1></body></html>',
    })
  })

  await page.goto('/email-accounts?connected=1')
  await expect(page.getByRole('heading', { name: 'Connected Email Accounts' })).toBeVisible()
  await expect(page.getByText('Zoho Mail connected')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'sales@oneeuro.net' })).toBeVisible()
  await expect(page.getByText('Zoho EU')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Connect Zoho Mail (EU)' })).toBeVisible()

  await page.getByRole('button', { name: 'Connect Zoho Mail (EU)' }).click()
  await page.waitForURL(/accounts\.zoho\.eu/)
  const consentUrl = new URL(page.url())
  expect(consentUrl.searchParams.get('access_type')).toBe('offline')
  expect(consentUrl.searchParams.get('prompt')).toBe('consent')
  expect(consentUrl.searchParams.get('state')).toBe('signed-state')

  await page.goto('/email-accounts?connected=1')
  await expect(page.getByText('RFQ TENDER-E2E-1')).toBeVisible()
  await expect(page.getByText('Supplier: Supplier GmbH')).toBeVisible()
  await expect(page.getByText('Tender: TENDER-E2E-1')).toBeVisible()

  await page.getByRole('button', { name: 'Reply' }).click()
  const dialog = page.getByRole('dialog', { name: 'Reply via Zoho Mail' })
  await expect(dialog).toBeVisible()
  await dialog.getByLabel('Message').fill('Thank you for your offer.')
  await dialog.getByRole('button', { name: 'Send email' }).click()
  await expect(page.getByText('Reply sent')).toBeVisible()
})

test('send test email uses the selected mailbox in multi-account setups', async ({ page }) => {
  const secondAccount = {
    ...account,
    id: '44444444-4444-4444-8444-444444444455',
    email_address: 'billing@oneeuro.net',
    display_name: 'Billing',
    provider_account_id: '43',
    is_default_sender: false,
  }
  const sendPaths: string[] = []

  await login(page, fixtures.admin)
  await page.route('**/api/v1/email-accounts', async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        oauth_configured: true,
        provider: 'zoho_mail',
        region_domain: 'eu',
        accounts_domain: 'https://accounts.zoho.eu',
        mail_api_base: 'https://mail.zoho.eu/api',
        redirect_uri: 'http://127.0.0.1:8000/api/v1/email-accounts/zoho/callback',
        scopes: ['ZohoMail.accounts.READ', 'ZohoMail.messages.ALL'],
        accounts: [account, secondAccount],
      },
    })
  })
  await page.route('**/api/v1/email-accounts/sync-status', (route) =>
    route.fulfill({ status: 200, json: { sync_due_after_seconds: 120, accounts: [] } }),
  )
  await page.route('**/api/v1/email-accounts/messages?*', (route) =>
    route.fulfill({ status: 200, json: { messages: [], count: 0, limit: 100, offset: 0 } }),
  )
  await page.route('**/api/v1/email-accounts/*/send', async (route) => {
    sendPaths.push(new URL(route.request().url()).pathname)
    await route.fulfill({
      status: 200,
      json: { status: 'sent', message: { ...message, direction: 'outbound' } },
    })
  })

  await page.goto('/email-accounts')
  await expect(page.getByRole('heading', { name: 'Connected Email Accounts' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'billing@oneeuro.net' })).toBeVisible()
  await page.getByRole('button', { name: 'Send test email' }).nth(1).click()
  const dialog = page.getByRole('dialog', { name: 'Send test email' })
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: 'Send email' }).click()

  await expect.poll(() => sendPaths).toEqual([
    `/api/v1/email-accounts/${secondAccount.id}/send`,
  ])
  await expect(page.getByText('Email sent', { exact: true })).toBeVisible()
})
