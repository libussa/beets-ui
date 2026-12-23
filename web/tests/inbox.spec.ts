import { expect, test } from '@playwright/test'

test('inspect a recommendation and distinguish other review outcomes', async ({ page }) => {
  await page.goto('/')
  const details = page.getByRole('complementary')
  await expect(page.getByRole('button', { name: /Needs attention/ })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await expect(
    details.getByRole('region', { name: 'Outcome' }).getByText('No strong match'),
  ).toBeVisible()
  await details.getByText('83.7%').click()
  await expect(details.getByText('Differences — year, country, tracks')).toBeVisible()
  await details.getByText('Source details').click()
  await expect(details.getByText('medium')).toBeVisible()
  await page.getByRole('button', { name: /Parallel Lines/ }).click()
  await expect(details.getByText('Library IDs 487')).toBeVisible()
  await page.keyboard.press('/')
  await page.keyboard.type('Marin')
  await expect(
    details.getByRole('region', { name: 'Outcome' }).getByText('No candidates found'),
  ).toBeVisible()
  await page.getByRole('searchbox').fill('unmatched text')
  await expect(page.getByText('No matching results')).toBeVisible()
})

test('inbox sections, history, import health and a recent addition', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: /In progress/ }).click()
  await expect(page.getByRole('button', { name: /Eastbound/ })).toBeVisible()
  await page.getByRole('button', { name: /Ignored/ }).click()
  await expect(page.getByRole('button', { name: /Metric Sea/ })).toBeVisible()
  await page.getByRole('link', { name: 'Activity' }).click()
  await page.getByRole('combobox').selectOption('failed')
  const details = page.getByRole('complementary')
  await expect(
    details.getByRole('region', { name: 'Outcome' }).getByText('Metadata lookup failed'),
  ).toBeVisible()
  await details.getByText('Import timeline').click()
  await expect(details.getByText('Matching')).toBeVisible()
  await page.getByText('Demo mode').click()
  await expect(page.getByText('Connected', { exact: true })).toBeVisible()
  await page.getByRole('link', { name: 'Recently added' }).click()
  await page.locator('summary').filter({ hasText: 'Newest first' }).click()
  await page.getByRole('button', { name: 'Oldest first' }).click()
  await page.getByRole('main').getByRole('button').first().click()
  await expect(page.getByRole('dialog')).toContainText('Stations')
})

test('phone detail opens over the inbox and returns to the list', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 760 })
  await page.goto('/')
  await page.getByRole('button', { name: /Slow Current/ }).click()
  const modal = page.getByRole('dialog')
  await expect(
    modal.getByRole('region', { name: 'Outcome' }).getByText('Missing origin.yaml'),
  ).toBeVisible()
  await modal.getByRole('button', { name: 'Close details' }).click()
  await expect(modal).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(375)
})
