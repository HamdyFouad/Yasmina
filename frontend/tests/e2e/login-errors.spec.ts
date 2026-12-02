import { expect, test } from '@playwright/test'

test('shows a readable message when the sign-in API returns an empty detail', async ({ page }) => {
  await page.route('**/api/v1/auth/refresh', async (route) => {
    await route.fulfill({ status: 401, json: { detail: '' } })
  })
  await page.route('**/api/v1/auth/token', async (route) => {
    await route.fulfill({ status: 401, json: { detail: '' } })
  })

  await page.goto('/login')
  await page.getByLabel('Username').fill('admin')
  await page.getByLabel('Password').fill('wrong-password')
  await page.getByRole('button', { name: /sign in/i }).click()

  await expect(page.getByRole('alert')).toHaveText('Invalid username or password.')
})
