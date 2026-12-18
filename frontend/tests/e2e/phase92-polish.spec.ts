import { expect, test, type Route } from '@playwright/test'

import { fixtures, login } from './fixtures'

const INVOICE_ID = '92222222-2222-4222-8222-222222222201'
const PO_ID = '92222222-2222-4222-8222-222222222211'
const PO_LINE_ID = '92222222-2222-4222-8222-222222222212'
const TENDER_ID = '92222222-2222-4222-8222-222222222221'
const TENDER_ITEM_ID = '92222222-2222-4222-8222-222222222222'
const TENDER_NUMBER = 'MAN-P92-CACHE'

function buildInvoice() {
  return {
    id: INVOICE_ID,
    offer_id: null,
    owner: fixtures.admin.username,
    invoice_number: 'INV-2026-0921',
    issue_date: '2026-03-01',
    due_date: '2026-03-31',
    status: 'ISSUED',
    currency: 'EUR',
    total_net: '100.00',
    total_vat: '19.00',
    total_gross: '119.00',
    paid_amount: '0.00',
    credited_amount: '0.00',
    paid_at: null,
    credit_note_number: null,
    dunning_level: 0,
    dunning_last_sent_at: null,
    buyer_email: 'einkauf@example.de',
    vat_breakdown: [{ rate: '0.1900', taxable_amount: '100.00', tax_amount: '19.00' }],
    lines: [
      {
        line_id: 1,
        name: 'Hygiene service',
        quantity: '1.0000',
        unit: 'STUECK',
        unit_price: '100.0000',
        line_total: '100.00',
        vat_rate: '0.1900',
      },
    ],
    artifacts: {},
  }
}

function buildPurchaseOrder() {
  return {
    id: PO_ID,
    po_number: 'PO-P92-0001',
    supplier_id: '95555555-5555-4555-8555-555555555559',
    supplier_name: 'Hygiene Gross GmbH',
    supplier_contact_email: 'sales@hygiene.example',
    tender_id: null,
    supplier_quote_id: null,
    customer_offer_id: null,
    status: 'SENT',
    currency: 'EUR',
    order_date: '2026-03-01',
    expected_delivery_date: '2026-03-10',
    sent_at: '2026-03-01T09:00:00Z',
    confirmed_at: null,
    delivered_at: null,
    cancelled_at: null,
    total_net: '200.00',
    notes: null,
    requested_by: fixtures.admin.username,
    lines: [
      {
        id: PO_LINE_ID,
        purchase_order_id: PO_ID,
        supplier_quote_line_id: '95555555-5555-4555-8555-555555555560',
        line_number: 1,
        description: 'Nitrilhandschuhe blau Gr. M',
        tender_item_id: null,
        quantity: '10.0000',
        unit: 'KARTON',
        unit_price_net: '20.0000',
        total_net: '200.00',
        received_quantity: '10.0000',
      },
    ],
    created_at: '2026-03-01T09:00:00Z',
    updated_at: '2026-03-01T09:00:00Z',
  }
}

function buildSupplierInvoice() {
  const po = buildPurchaseOrder()
  return {
    id: '92222222-2222-4222-8222-222222222231',
    purchase_order_id: PO_ID,
    po_number: po.po_number,
    supplier_id: po.supplier_id,
    supplier_name: po.supplier_name,
    invoice_number: 'SUP-P92-1',
    invoice_date: '2026-03-02',
    delivery_date: '2026-03-09',
    due_date: '2026-03-16',
    currency: 'EUR',
    total_net: '31.25',
    total_vat: '5.94',
    total_gross: '37.19',
    status: 'MATCHED',
    exception_codes: [],
    variance_net: '0.00',
    match_details: {},
    matched_at: '2026-03-02T10:00:00Z',
    notes: null,
    received_by: fixtures.admin.username,
    lines: [],
    created_at: '2026-03-02T09:00:00Z',
    updated_at: '2026-03-02T09:00:00Z',
  }
}

function buildTender() {
  return {
    id: TENDER_ID,
    tender_number: TENDER_NUMBER,
    title: 'P92 cache tender',
    description: 'Cache invalidation test tender',
    client_name: 'Klinik Muster GmbH',
    client_contact_email: 'einkauf@klinik-muster.de',
    procedure: 'DIRECT_AWARD',
    source_format: 'MANUAL',
    source_reference: 'MANUAL',
    owner: fixtures.sales.username,
    cpv_codes: ['19640000-4'],
    publication_date: '2026-12-12',
    submission_deadline: '2026-12-26T23:59:00Z',
    currency: 'EUR',
    status: 'PUBLISHED',
    vat_rate: '0.1900',
    items: [
      {
        id: TENDER_ITEM_ID,
        tender_id: TENDER_ID,
        position_number: '1',
        lot: null,
        short_text: 'Muellsaecke 120L LDPE blau',
        long_text: null,
        quantity: '100.0000',
        unit: 'KARTON',
        glove_size: 'NOT_APPLICABLE',
        material: null,
        color: null,
        thickness_mm: null,
        dimensions: null,
        pack_size: null,
        packs_per_carton: null,
        packaging_description: null,
        delivery_location: null,
        requested_delivery_date: null,
        cpv_code: '19640000-4',
        is_alternative_allowed: false,
        notes: null,
        source_reference: null,
        attributes: {},
      },
    ],
    metadata: { source_portal: 'MANUAL' },
    created_at: '2026-12-12T10:00:00Z',
    updated_at: '2026-12-12T10:00:00Z',
    document_access_status: 'not_checked',
    document_access_reason: null,
    document_count: 0,
    documents: [],
    qualification: null,
  }
}

test('payment dialog accepts German comma amounts and posts normalized decimals', async ({
  page,
}) => {
  const invoice = buildInvoice()
  const paymentBodies: Record<string, unknown>[] = []

  await page.route('**/api/v1/invoices**', async (route: Route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/invoices/seller-profile') {
      await route.fulfill({
        status: 200,
        json: {
          complete: true,
          missing_fields: [],
          required_fields: ['COMPANY_NAME', 'COMPANY_STREET', 'COMPANY_POSTAL_CODE', 'COMPANY_CITY'],
          company_name: 'Yasmina GmbH',
          street: 'Hauptstr. 1',
          postal_code: '10115',
          city: 'Berlin',
          country_code: 'DE',
          email: 'sales@example.com',
          phone: '+49 30 123456',
          vat_id: 'DE123456789',
          message: null,
        },
      })
      return
    }
    if (path === '/api/v1/invoices' && request.method() === 'GET') {
      await route.fulfill({
        status: 200,
        json: { invoices: [invoice], count: 1, limit: 10, offset: 0 },
      })
      return
    }
    if (path === `/api/v1/invoices/${INVOICE_ID}/payments` && request.method() === 'POST') {
      paymentBodies.push(request.postDataJSON() as Record<string, unknown>)
      await route.fulfill({
        status: 200,
        json: {
          invoice: { ...invoice, paid_amount: '50.75', status: 'PARTIALLY_PAID' },
          events: [],
        },
      })
      return
    }
    await route.fulfill({ status: 404, json: { detail: 'unmocked invoice request' } })
  })

  await login(page, fixtures.admin)
  await page.goto('/invoices')
  const row = page.getByRole('row', { name: /INV-2026-0921/ })
  await expect(row).toBeVisible()
  await row.getByRole('button', { name: 'Mark as paid', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Mark invoice as paid' })
  await expect(dialog).toBeVisible()

  const amountInput = dialog.getByLabel('Amount (EUR)')
  await amountInput.fill('50,75,1')
  await dialog.getByRole('button', { name: 'Record payment', exact: true }).click()
  await expect(dialog.getByRole('alert')).toContainText(
    'Enter a positive payment amount with up to two decimal places.',
  )
  expect(paymentBodies).toHaveLength(0)

  await amountInput.fill('50,75')
  await dialog.getByRole('button', { name: 'Record payment', exact: true }).click()
  await expect.poll(() => paymentBodies.length).toBe(1)
  expect(paymentBodies[0]).toEqual({ amount: '50.75' })
})

test('supplier invoice dialog normalizes German commas in preview, validation and payload', async ({
  page,
}) => {
  const po = buildPurchaseOrder()
  const createdInvoice = buildSupplierInvoice()
  const createdBodies: Record<string, unknown>[] = []

  await page.route('**/api/v1/procurement/**', async (route: Route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path.endsWith('/health')) {
      await route.fulfill({ status: 200, json: { purchase_orders: 1, exceptions: 0 } })
      return
    }
    if (path.endsWith('/margins')) {
      await route.fulfill({ status: 200, json: { margins: [], count: 0, limit: 50, offset: 0 } })
      return
    }
    if (path.endsWith('/purchase-orders') && request.method() === 'GET') {
      await route.fulfill({
        status: 200,
        json: { purchase_orders: [po], count: 1, limit: 20, offset: 0 },
      })
      return
    }
    if (path.endsWith('/supplier-invoices') && request.method() === 'GET') {
      const url = new URL(request.url())
      await route.fulfill({
        status: 200,
        json: {
          supplier_invoices: [],
          count: 0,
          limit: url.searchParams.get('exception_only') === 'true' ? 10 : 20,
          offset: 0,
        },
      })
      return
    }
    if (path.endsWith('/supplier-invoices') && request.method() === 'POST') {
      createdBodies.push(request.postDataJSON() as Record<string, unknown>)
      await route.fulfill({ status: 201, json: { supplier_invoice: createdInvoice } })
      return
    }
    await route.fulfill({ status: 404, json: { detail: `unmocked ${path}` } })
  })

  await login(page, fixtures.admin)
  await page.goto('/procurement')
  await page
    .getByRole('button', { name: 'Record supplier invoice for PO-P92-0001', exact: true })
    .click()
  const dialog = page.getByRole('dialog', { name: 'Record supplier invoice' })
  await expect(dialog).toBeVisible()
  await dialog.getByLabel('Invoice number', { exact: true }).fill('SUP-P92-1')

  const quantityInput = dialog.getByLabel('Quantity', { exact: true })
  const priceInput = dialog.getByLabel('Unit price net', { exact: true })
  const vatInput = dialog.getByLabel('VAT rate', { exact: true })
  await quantityInput.fill('2,5,1')
  await priceInput.fill('12,50')
  await vatInput.fill('0,19')
  await dialog.getByRole('button', { name: 'Record and match invoice', exact: true }).click()
  await expect(dialog.getByRole('alert')).toContainText('Quantity must be greater than zero.')
  expect(createdBodies).toHaveLength(0)

  await quantityInput.fill('2,5')
  const totalCard = dialog.getByText('Invoice total net', { exact: true }).locator('..')
  await expect(totalCard).toContainText('31,25')

  await dialog.getByRole('button', { name: 'Record and match invoice', exact: true }).click()
  await expect.poll(() => createdBodies.length).toBe(1)
  expect(createdBodies[0]).toMatchObject({
    purchase_order_id: PO_ID,
    invoice_number: 'SUP-P92-1',
    total_net: '31.25',
    vat_rate: '0.19',
    lines: [
      {
        purchase_order_line_id: PO_LINE_ID,
        quantity: '2.5',
        unit_price_net: '12.50',
      },
    ],
  })
})

function userSummary(
  username: string,
  roles: string[],
  active = true,
) {
  return {
    id: `user-${username}`,
    username,
    email: `${username}@example.test`,
    roles,
    is_active: active,
    mfa_enabled: false,
    failed_login_attempts: 0,
    locked_until: null,
    last_login_at: null,
  }
}

test('owner selectors share the auth users cache and refresh after create, lock and unlock', async ({
  page,
}) => {
  const newUsername = `e2e-owner-p92-${Date.now().toString(36)}`
  let users = [
    userSummary(fixtures.admin.username, ['admin']),
    userSummary(fixtures.approver.username, ['approver']),
    userSummary(fixtures.sales.username, ['sales']),
  ]
  const tender = buildTender()

  await page.route('**/api/v1/auth/users**', async (route: Route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/auth/users' && request.method() === 'GET') {
      await route.fulfill({ status: 200, json: { users, count: users.length } })
      return
    }
    if (path === '/api/v1/auth/users' && request.method() === 'POST') {
      const body = request.postDataJSON() as {
        username: string
        email?: string
        roles: string[]
      }
      const created = userSummary(body.username, body.roles)
      created.email = body.email ?? created.email
      users = [...users, created]
      await route.fulfill({ status: 201, json: { user: created } })
      return
    }
    const lockMatch = /^\/api\/v1\/auth\/users\/([^/]+)\/(lock|unlock)$/.exec(path)
    if (lockMatch !== null && request.method() === 'POST') {
      const username = decodeURIComponent(lockMatch[1] ?? '')
      const action = lockMatch[2]
      let updated: ReturnType<typeof userSummary> | null = null
      users = users.map((user) => {
        if (user.username !== username) {
          return user
        }
        updated = { ...user, is_active: action === 'unlock' }
        return updated
      })
      await route.fulfill({ status: 200, json: { user: updated } })
      return
    }
    await route.fulfill({ status: 404, json: { detail: `unmocked ${path}` } })
  })
  await page.route('**/api/v1/tenders/cpv-categories', (route) =>
    route.fulfill({ status: 200, json: { categories: [], total_codes: 0, default_select_all: true } }),
  )
  await page.route('**/api/v1/tenders?*', (route) =>
    route.fulfill({ status: 200, json: { tenders: [tender], count: 1, limit: 10, offset: 0 } }),
  )
  await page.route(`**/api/v1/tenders/${TENDER_ID}`, (route) =>
    route.fulfill({
      status: 200,
      json: {
        tender,
        document: { available: false, filename: null, source_format: 'MANUAL' },
      },
    }),
  )
  await page.route('**/api/v1/supplier-quotes?*', (route) =>
    route.fulfill({ status: 200, json: { quotes: [], count: 0, limit: 50, offset: 0 } }),
  )
  await page.route('**/api/v1/offers?*', (route) =>
    route.fulfill({ status: 200, json: { offers: [], count: 0, limit: 200, offset: 0 } }),
  )
  await page.route('**/api/v1/email-accounts/messages?*', (route) =>
    route.fulfill({ status: 200, json: { messages: [], count: 0, limit: 50, offset: 0 } }),
  )
  await page.route('**/api/v1/email-accounts/sync-status', (route) =>
    route.fulfill({ status: 200, json: { sync_due_after_seconds: 120, accounts: [] } }),
  )
  await page.route('**/api/v1/email-accounts', (route) =>
    route.fulfill({ status: 200, json: { oauth_configured: true, accounts: [] } }),
  )

  const checkManualOwner = async (expected: boolean): Promise<void> => {
    await page.getByRole('link', { name: 'Tenders', exact: true }).click()
    await expect(page.getByRole('heading', { name: 'Tenders & pipeline', level: 1 })).toBeVisible()
    await page.getByRole('button', { name: 'New Manual Tender / Inquiry' }).click()
    const dialog = page.getByRole('dialog', { name: 'New Manual Tender / Inquiry' })
    await expect(dialog).toBeVisible()
    await dialog.getByRole('combobox', { name: 'Owner' }).click()
    await expect(
      page.getByRole('option', { name: new RegExp(fixtures.sales.username) }),
    ).toBeVisible()
    const newOption = page.getByRole('option', { name: new RegExp(newUsername) })
    if (expected) {
      await expect(newOption).toBeVisible()
    } else {
      await expect(newOption).toHaveCount(0)
    }
    await page.keyboard.press('Escape')
    if (await dialog.isVisible()) {
      await dialog.getByRole('button', { name: 'Cancel', exact: true }).click()
    }
    await expect(dialog).toBeHidden()
  }

  const checkTenderOwner = async (expected: boolean): Promise<void> => {
    const row = page.getByRole('row').filter({ hasText: TENDER_NUMBER })
    await row.getByRole('button', { name: 'Open', exact: true }).click()
    const sheet = page.getByRole('dialog', { name: 'Tender workspace' })
    await expect(sheet).toBeVisible()
    await sheet.getByRole('combobox', { name: 'Tender owner' }).click()
    await expect(
      page.getByRole('option', { name: new RegExp(fixtures.sales.username) }),
    ).toBeVisible()
    const newOption = page.getByRole('option', { name: new RegExp(newUsername) })
    if (expected) {
      await expect(newOption).toBeVisible()
    } else {
      await expect(newOption).toHaveCount(0)
    }
    await page.keyboard.press('Escape')
    if (await sheet.isVisible()) {
      await sheet.getByRole('button', { name: 'Close' }).click()
    }
    await expect(sheet).toBeHidden()
  }

  await login(page, fixtures.admin)
  await page.getByRole('link', { name: 'Tenders', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Tenders & pipeline', level: 1 })).toBeVisible()
  await checkManualOwner(false)
  await checkTenderOwner(false)

  await page.getByRole('link', { name: 'Users', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Users', level: 1 })).toBeVisible()
  await page.getByRole('button', { name: 'Create user', exact: true }).click()
  const createDialog = page.getByRole('dialog', { name: 'Create user' })
  await expect(createDialog).toBeVisible()
  await createDialog.getByLabel('Username', { exact: true }).fill(newUsername)
  await createDialog.getByLabel(/E-mail/).fill(`${newUsername}@example.test`)
  await createDialog.getByLabel('Initial password', { exact: true }).fill('E2E-Cache-Owner-2026!')
  await createDialog.getByLabel('Sales', { exact: true }).check()
  await createDialog.getByRole('button', { name: 'Create user', exact: true }).click()
  await expect(createDialog).toBeHidden()
  await expect(page.getByText('User created', { exact: true })).toBeVisible()

  await checkManualOwner(true)
  await checkTenderOwner(true)

  const usersTable = page.getByRole('region', { name: /User accounts with roles/ })
  const userRow = usersTable.getByRole('row', { name: new RegExp(newUsername) })
  await page.getByRole('link', { name: 'Users', exact: true }).click()
  await expect(usersTable).toBeVisible()
  await expect(userRow).toHaveCount(1)
  await userRow.getByRole('button', { name: `Lock account ${newUsername}`, exact: true }).click()
  const lockDialog = page.getByRole('dialog', { name: `Lock ${newUsername}?` })
  await lockDialog.getByRole('button', { name: 'Lock account', exact: true }).click()
  await expect(lockDialog).toBeHidden()
  await expect(page.getByText('Account locked', { exact: true })).toBeVisible()

  await checkManualOwner(false)
  await checkTenderOwner(false)

  await page.getByRole('link', { name: 'Users', exact: true }).click()
  await expect(usersTable).toBeVisible()
  await userRow
    .getByRole('button', { name: `Unlock account ${newUsername}`, exact: true })
    .click()
  const unlockDialog = page.getByRole('dialog', { name: `Unlock ${newUsername}?` })
  await unlockDialog.getByRole('button', { name: 'Unlock account', exact: true }).click()
  await expect(unlockDialog).toBeHidden()
  await expect(page.getByText('Account unlocked', { exact: true })).toBeVisible()

  await checkManualOwner(true)
  await checkTenderOwner(true)
})
