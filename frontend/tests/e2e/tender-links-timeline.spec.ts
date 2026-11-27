import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

const TENDER_ID = '11111111-1111-4111-8111-111111111111'
const ANNOUNCEMENT_ID = '22222222-2222-4222-8222-222222222222'
const FURTHER_ID = '33333333-3333-4333-8333-333333333333'

function isoOffset(days: number, hours = 0): string {
  return new Date(Date.now() + days * 86_400_000 + hours * 3_600_000).toISOString()
}

test('tender documents, links and timeline render with next-deadline highlight', async ({ page }) => {
  await login(page, fixtures.admin)

  const documents = [
    {
      id: ANNOUNCEMENT_ID,
      tender_id: TENDER_ID,
      parent_document_id: null,
      filename: 'Bekanntmachung.pdf',
      mime_type: 'application/pdf',
      byte_size: 19_456,
      sha256: 'a'.repeat(64),
      source: 'portal_auto',
      document_group: 'announcement',
      relative_path: 'Bekanntmachung.pdf',
      clamav_status: 'clean',
      extraction_status: 'extracted',
      extraction_metadata: {},
      extraction_error: null,
      has_extracted_text: true,
      created_at: isoOffset(-1),
    },
    {
      id: FURTHER_ID,
      tender_id: TENDER_ID,
      parent_document_id: null,
      filename: 'Leistungsverzeichnis.xlsx',
      mime_type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      byte_size: 392_806,
      sha256: 'b'.repeat(64),
      source: 'portal_auto',
      document_group: 'further_documents',
      relative_path: 'Vergabeunterlagen/Leistungsverzeichnis.xlsx',
      clamav_status: 'clean',
      extraction_status: 'extracted',
      extraction_metadata: {},
      extraction_error: null,
      has_extracted_text: true,
      created_at: isoOffset(-1),
    },
  ]

  const tender = {
    id: TENDER_ID,
    tender_number: 'E2E-DOC-1',
    title: 'Hygienepapier Rahmenvertrag',
    description: 'Lieferung von Hygienepapier.',
    client_name: 'Stadt Muster',
    client_contact_email: null,
    procedure: 'OPEN_PROCEDURE',
    source_format: 'PORTAL',
    source_reference: 'https://portal.example/notice/1',
    portal_url: 'https://portal.example/notice/1',
    documents_url: 'https://portal.example/notice/1/documents',
    owner: fixtures.admin.username,
    cpv_codes: ['39830000'],
    publication_date: isoOffset(-5).slice(0, 10),
    published_at: isoOffset(-5),
    questions_deadline_at: isoOffset(3),
    submission_deadline: isoOffset(10),
    bid_opening_at: isoOffset(10, 2),
    contract_start_at: isoOffset(20),
    contract_end_at: isoOffset(400),
    currency: 'EUR',
    status: 'PUBLISHED',
    vat_rate: '0.1900',
    items: [],
    metadata: {},
    created_at: isoOffset(-5),
    updated_at: isoOffset(-1),
    document_access_status: 'downloaded',
    document_count: 2,
    documents,
    qualification: null,
  }

  await page.route('**/api/v1/tenders?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: { tenders: [{ ...tender, documents: undefined }], count: 1, limit: 50, offset: 0 },
    })
  })
  await page.route(`**/api/v1/tenders/${TENDER_ID}`, async (route) => {
    await route.fulfill({
      status: 200,
      json: { tender, document: { filename: null, available: false } },
    })
  })
  await page.route('**/api/v1/offers?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: { offers: [], count: 0, limit: 200, offset: 0 },
    })
  })
  await page.route('**/api/v1/supplier-quotes?*', async (route) => {
    await route.fulfill({
      status: 200,
      json: { quotes: [], count: 0, limit: 50, offset: 0 },
    })
  })
  await page.route(`**/api/v1/tenders/${TENDER_ID}/documents/${ANNOUNCEMENT_ID}/download`, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/pdf',
      headers: { 'Content-Disposition': 'attachment; filename="Bekanntmachung.pdf"' },
      body: Buffer.from('%PDF-1.7 notice'),
    }),
  )
  await page.route(`**/api/v1/tenders/${TENDER_ID}/documents/download-all`, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/zip',
      headers: { 'Content-Disposition': 'attachment; filename="E2E-DOC-1-documents.zip"' },
      body: Buffer.from('PK\u0003\u0004'),
    }),
  )

  await page.goto('/tenders')
  const row = page.getByRole('row').filter({ hasText: 'E2E-DOC-1' })
  await expect(row).toBeVisible()
  await row.getByRole('button', { name: 'Open' }).click()

  const sheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(sheet.getByRole('heading', { name: 'Important Links & Documents' })).toBeVisible()
  const viewTender = sheet.getByRole('link', { name: 'View tender' })
  await expect(viewTender).toHaveAttribute('target', '_blank')
  await expect(viewTender).toHaveAttribute('rel', 'noopener noreferrer')
  await expect(sheet.getByRole('link', { name: 'Procurement documents' })).toHaveAttribute(
    'href',
    'https://portal.example/notice/1/documents',
  )

  await expect(sheet.getByText('Tender documents (2)')).toBeVisible()
  await expect(sheet.getByText('announcement', { exact: true })).toBeVisible()
  await expect(sheet.getByText('Further documents', { exact: true })).toBeVisible()
  await expect(sheet.getByText('Bekanntmachung.pdf')).toBeVisible()
  await expect(sheet.getByText('Leistungsverzeichnis.xlsx')).toBeVisible()
  await expect(sheet.getByText('19.0 KB')).toBeVisible()
  await expect(sheet.getByText('383.6 KB')).toBeVisible()

  const singleDownload = page.waitForEvent('download')
  await sheet.getByRole('button', { name: 'Download Bekanntmachung.pdf' }).click()
  expect((await singleDownload).suggestedFilename()).toBe('Bekanntmachung.pdf')

  const zipDownload = page.waitForEvent('download')
  await sheet.getByRole('button', { name: 'Download all as ZIP' }).click()
  expect((await zipDownload).suggestedFilename()).toBe('E2E-DOC-1-documents.zip')

  await expect(sheet.getByRole('heading', { name: 'Timeline' })).toBeVisible()
  const next = sheet.locator('[aria-current="step"]')
  await expect(next).toBeVisible()
  await expect(next.getByText('Deadline for questions')).toBeVisible()
  await expect(next.getByText('Next deadline')).toBeVisible()

  await sheet.getByText('announcement', { exact: true }).click()
  await expect(sheet.getByText('Bekanntmachung.pdf')).toBeHidden()
})
