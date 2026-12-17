import { expect, test } from '@playwright/test'

import { fixtures, login } from './fixtures'

const TENDER_ID = '11111111-1111-4111-8111-111111111111'
const PDF_ID = '22222222-2222-4222-8222-222222222222'
const SHEET_ID = '33333333-3333-4333-8333-333333333333'

function isoOffset(days: number): string {
  return new Date(Date.now() + days * 86_400_000).toISOString()
}

function documentRecord(
  id: string,
  filename: string,
  mimeType: string,
  hasText: boolean,
): Record<string, unknown> {
  return {
    id,
    tender_id: TENDER_ID,
    parent_document_id: null,
    filename,
    mime_type: mimeType,
    byte_size: 19_456,
    sha256: 'a'.repeat(64),
    source: 'portal_auto',
    document_group: 'further_documents',
    relative_path: filename,
    clamav_status: 'clean',
    extraction_status: 'extracted',
    extraction_metadata: {},
    extraction_error: null,
    has_extracted_text: hasText,
    created_at: isoOffset(-1),
  }
}

const pdfDocument = documentRecord(PDF_ID, 'Bekanntmachung.pdf', 'application/pdf', false)
const sheetDocument = documentRecord(
  SHEET_ID,
  'Leistungsverzeichnis.xlsx',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  true,
)

const tender = {
  id: TENDER_ID,
  tender_number: 'E2E-VIEW-1',
  title: 'Hygienepapier Rahmenvertrag',
  description: null,
  client_name: 'Stadt Muster',
  client_contact_email: null,
  procedure: 'OPEN_PROCEDURE',
  source_format: 'PORTAL',
  source_reference: 'https://portal.example/notice/1',
  portal_url: 'https://portal.example/notice/1',
  documents_url: null,
  owner: fixtures.admin.username,
  cpv_codes: [],
  publication_date: isoOffset(-5).slice(0, 10),
  published_at: isoOffset(-5),
  questions_deadline_at: null,
  submission_deadline: isoOffset(10),
  bid_opening_at: null,
  contract_start_at: null,
  contract_end_at: null,
  currency: 'EUR',
  status: 'PUBLISHED',
  vat_rate: '0.1900',
  items: [],
  metadata: {},
  created_at: isoOffset(-5),
  updated_at: isoOffset(-1),
  document_access_status: 'error',
  document_access_reason: 'external document page blocked by robots.txt',
  document_count: 2,
  documents: [pdfDocument, sheetDocument],
  qualification: null,
}

test('double-click opens the in-app viewer without downloading the file', async ({ page }) => {
  let downloads = 0
  page.on('download', () => {
    downloads += 1
  })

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
    await route.fulfill({ status: 200, json: { offers: [], count: 0, limit: 200, offset: 0 } })
  })
  await page.route('**/api/v1/supplier-quotes?*', async (route) => {
    await route.fulfill({ status: 200, json: { quotes: [], count: 0, limit: 50, offset: 0 } })
  })
  await page.route(`**/api/v1/tenders/${TENDER_ID}/documents/${PDF_ID}/preview`, async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        document: pdfDocument,
        kind: 'pdf',
        filename: 'Bekanntmachung.pdf',
        mime_type: 'application/pdf',
        text: null,
        text_truncated: false,
        inline_path: `/tenders/${TENDER_ID}/documents/${PDF_ID}/view`,
        download_path: `/tenders/${TENDER_ID}/documents/${PDF_ID}/download`,
      },
    })
  })
  await page.route(`**/api/v1/tenders/${TENDER_ID}/documents/${PDF_ID}/view`, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/pdf',
      headers: { 'Content-Disposition': 'inline; filename="Bekanntmachung.pdf"' },
      body: Buffer.from('%PDF-1.7 inline preview'),
    })
  })
  await page.route(`**/api/v1/tenders/${TENDER_ID}/documents/${SHEET_ID}/preview`, async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        document: sheetDocument,
        kind: 'text',
        filename: 'Leistungsverzeichnis.xlsx',
        mime_type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        text: 'Pos. | Artikel | Menge\n1 | Papierhandtücher | 10',
        text_truncated: false,
        inline_path: `/tenders/${TENDER_ID}/documents/${SHEET_ID}/view`,
        download_path: `/tenders/${TENDER_ID}/documents/${SHEET_ID}/download`,
      },
    })
  })
  await page.route(`**/api/v1/tenders/${TENDER_ID}/documents/${PDF_ID}/download`, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/pdf',
      headers: { 'Content-Disposition': 'attachment; filename="Bekanntmachung.pdf"' },
      body: Buffer.from('%PDF-1.7 notice'),
    }),
  )

  await login(page, fixtures.admin)
  await page.goto('/tenders')
  const row = page.getByRole('row').filter({ hasText: 'E2E-VIEW-1' })
  await expect(row).toBeVisible()
  await row.getByRole('button', { name: 'Open' }).click()
  const sheet = page.getByRole('dialog', { name: 'Tender workspace' })
  await expect(
    sheet.getByTestId('document-access-reason'),
  ).toHaveText('external document page blocked by robots.txt')
  await expect(sheet.getByText('Bekanntmachung.pdf')).toBeVisible()

  await sheet.getByText('Bekanntmachung.pdf').dblclick()
  const viewer = page.getByRole('dialog', { name: 'Bekanntmachung.pdf' })
  await expect(viewer).toBeVisible()
  await expect(
    viewer.locator('iframe[title="Bekanntmachung.pdf preview"], canvas[aria-label="PDF page 1"]'),
  ).toBeVisible()
  await expect(viewer.getByRole('button', { name: 'Zoom in' })).toBeVisible()
  await expect(viewer.getByRole('button', { name: 'Open in new tab' })).toBeEnabled()
  expect(downloads).toBe(0)

  const viewerDownload = page.waitForEvent('download')
  await viewer.getByRole('button', { name: 'Download', exact: true }).click()
  expect((await viewerDownload).suggestedFilename()).toBe('Bekanntmachung.pdf')
  downloads = 0

  await viewer.getByRole('button', { name: 'Close document viewer' }).click()
  await expect(viewer).toBeHidden()

  const viewButton = sheet.getByRole('button', { name: 'View Bekanntmachung.pdf' })
  await expect(viewButton).toBeVisible()
  await viewButton.click()
  await expect(viewer).toBeVisible()
  await expect(
    viewer.locator('iframe[title="Bekanntmachung.pdf preview"], canvas[aria-label="PDF page 1"]'),
  ).toBeVisible()
  expect(downloads).toBe(0)
  await viewer.getByRole('button', { name: 'Close document viewer' }).click()
  await expect(viewer).toBeHidden()
  await expect(viewer).toHaveCount(0)
  await expect
    .poll(async () => {
      await viewButton.focus()
      return viewButton.evaluate((element) => document.activeElement === element)
    })
    .toBe(true)
  await expect(viewButton).toBeFocused()

  await viewButton.press('Enter')
  await expect(viewer).toBeVisible()
  expect(downloads).toBe(0)
  await viewer.getByRole('button', { name: 'Close document viewer' }).click()

  await sheet.getByText('Leistungsverzeichnis.xlsx').dblclick()
  const textViewer = page.getByRole('dialog', { name: 'Leistungsverzeichnis.xlsx' })
  await expect(textViewer).toBeVisible()
  await expect(textViewer.getByText('1 | Papierhandtücher | 10')).toBeVisible()
  await textViewer.getByRole('button', { name: 'Close document viewer' }).click()

  await expect(sheet.getByRole('button', { name: 'Download all as ZIP' })).toBeEnabled()
})
