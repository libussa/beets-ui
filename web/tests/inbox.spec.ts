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
  // Without opening it. The origin file agrees on the label and catalog number.
  await expect(details.locator('.differences').first()).toHaveText(
    '1 track differs in duration (up to 0:49), title · Year 2024 → 2023 · Country US → GB',
  )
  await details.getByText('83.7%').click()
  await details.getByText('Beets evidence').filter({ visible: true }).click()
  await expect(details.locator('pre').filter({ visible: true })).toContainText('"distance": 0.163')
  await expect(
    details.getByText('Score — track details −6.3, year −6.0, country −4.0'),
  ).toBeVisible()
  await expect(details.getByRole('row', { name: 'Year 2024 2024 2023 −6.0' })).toBeVisible()
  await expect(details.getByRole('row', { name: 'Catalog no. – SF-024 SF-024', exact: true })).toBeVisible()
  await details.getByText('10 matched', { exact: true }).click()
  await expect(details.getByRole('listitem').filter({ hasText: 'Extended Version' })).toContainText(
    'Differs in duration, title',
  )
  await details.getByText('79.8%').click()
  await details.getByText('10 matched · 3 missing').click()
  await expect(details.getByText('Missing from the files').filter({ visible: true })).toHaveCount(
    3,
  )
  await expect(details.getByRole('listitem').filter({ hasText: 'Outline' })).toContainText('2-1')
  await expect(details.getByRole('link', { name: 'catalog number' })).toHaveAttribute(
    'href',
    /query=catno%3A%22SF-024%22&type=release/,
  )
  await details.getByText('Source details').click()
  await expect(details.getByText('Recommendationmedium')).toBeVisible()
  await page.getByRole('button', { name: /Parallel Lines/ }).click()
  await expect(details.getByRole('link', { name: /Album #487/ })).toBeVisible()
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
  await page.getByRole('button', { name: /Metric Sea/ }).click()
  await expect(page.getByRole('complementary')).toContainText('no import of it was recorded')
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
})

test('browse, search and open an album, then follow it to its import', async ({ page }) => {
  await page.goto('/#library')
  const main = page.getByRole('main')
  const albums = main.locator('.grid button, .albums button')
  await expect(albums).toHaveCount(9)
  await expect(albums.first()).toContainText('Overland')
  await page.getByRole('combobox', { name: 'Order' }).selectOption('Artist A–Z')
  await expect(albums.first()).toContainText('Coast Signal')
  await page.keyboard.press('/')
  await page.keyboard.type('stations')
  await expect(albums).toHaveCount(1)
  await page.getByRole('searchbox').fill('nothing like this')
  await expect(page.getByText('No matching results')).toBeVisible()
  await page.getByRole('searchbox').fill('overland rosa')
  await page.getByRole('button', { name: 'List' }).click()
  await expect(albums).toHaveCount(1)
  await albums.click()
  const album = page.getByRole('dialog')
  await expect(album.getByRole('listitem').first()).toContainText('Threshold')
  await expect(album).toContainText('/music/Rosa Echo/')
  await expect(album).toContainText('16 bit · 44.1 kHz')
  await album.getByRole('link', { name: /See how it was imported/ }).click()
  const details = page.getByRole('complementary')
  await expect(details.getByRole('heading', { name: 'Overland' })).toBeVisible()
  await details.getByRole('link', { name: /in the library/ }).click()
  await expect(album.getByRole('heading', { name: 'Overland' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(album).toHaveCount(0)
  await expect(page).toHaveURL(/#library$/)
  await expect(page.locator('.albums')).toBeVisible()
  await page.goto('/#library/99999')
  await expect(album).toContainText('no longer in the library')
})

test('an album shows what its import changed', async ({ page }) => {
  await page.goto('/#library/692')
  const album = page.getByRole('dialog')
  await album.getByText('Where it came from').click()
  await expect(album).toContainText('/downloads/Rosa Echo - Overland')
  await expect(album.getByText('DecisionAutomatic')).toBeVisible()
  await expect(album.getByRole('row', { name: 'Album OVERLAND Overland' })).toHaveClass('differs')
  await expect(album.getByRole('row', { name: 'Media CD CD' })).not.toHaveClass('differs')
  await expect(album).toContainText('Contour → Contour (Extended Version)')
  await page.goto('/#library/487')
  await expect(album).toContainText('original tags and decision are unknown')
})

test('scan the library, then open an album from the findings', async ({ page }) => {
  await page.goto('/#library')
  await page.getByRole('link', { name: 'Library check' }).click()
  await page.getByRole('button', { name: 'Scan now' }).click()
  await expect(page.getByRole('button', { name: 'Scanning…' })).toBeDisabled()
  await expect(page.getByRole('status')).toContainText('9 albums')
  await page.getByText('Files outside the library').click()
  await expect(page.getByText('7 audio files · 2 other files · 214.0 MB')).toBeVisible()
  await page.getByText('Duplicate albums').click()
  await page.getByText('Other editions of one album').click()
  await expect(page.getByRole('row', { name: /^Tracks 1\d 1\d$/ })).toBeVisible()
  await expect(page.getByText(/Only in #\d+/).first()).toBeAttached()
  await page.getByText('Incomplete albums').click()
  const row = page.getByRole('button', { name: /Missing track 9, 11–12/ })
  await row.click()
  await expect(page.getByRole('dialog')).toContainText('Album #')
  await page.keyboard.press('Escape')
  await expect(page).toHaveURL(/#library\/check$/)
  await expect(row).toBeVisible()
  await page.getByText('Discogs albums also on MusicBrainz').click()
  await page.getByRole('button', { name: /Can be switched to MusicBrainz/ }).click()
  await expect(page).toHaveURL(/#library\/check\/689$/)
})

test('call two albums the same release only when one provider says so', async ({ page }) => {
  let providers = ['Discogs', 'Discogs']
  await page.route(/\/api\/library\/\d+$/, async (route) => {
    const album = await (await route.fetch()).json()
    await route.fulfill({ json: { ...album, release_id: '106', provider: providers[album.id % 2] } })
  })
  async function compare() {
    await page.goto('/#library/check')
    await page.reload()
    await page.getByText('Duplicate albums').click()
    await page.getByText('Other editions of one album').click()
    await expect(page.getByRole('row', { name: /^Tracks/ })).toBeVisible()
  }
  await compare()
  await expect(page.getByText('Both are the same release.')).toBeVisible()
  providers = ['Discogs', 'Deezer']
  await compare()
  await expect(page.getByText(/the same release|different releases/)).toHaveCount(0)
})

test('look for a cover and for the download of a missing file', async ({ page }) => {
  await page.goto('/#library/692')
  const album = page.getByRole('dialog')
  await expect(album).toContainText('1 of 12 files are gone from the disk, and it has no cover file.')
  await album.getByRole('button', { name: 'Fetch a cover' }).click()
  await expect(album).toContainText('No source has a cover for this album')
  await album.getByRole('button', { name: 'Find the download' }).click()
  await album.getByRole('link', { name: /Compare it/ }).click()
  const details = page.getByRole('complementary')
  await expect(details).toContainText('May have what the library lacks')
  await expect(details.getByRole('button', { name: 'Replace album #692' })).toBeVisible()
})

test('preview the changes to an album before they are written', async ({ page }) => {
  await page.goto('/#library/691')
  const album = page.getByRole('dialog')
  await album.getByText('Update metadata').click()
  await album.getByRole('button', { name: 'Look for changes' }).click()
  await expect(album.getByRole('row', { name: /Label/ })).toContainText('Sample Editions Ltd')
  await expect(album.getByRole('row', { name: /Comments/ })).toContainText('Only in the file')
  await album.getByText('2 different changes').click()
  await expect(album).toContainText('(Intro)')
  await expect(album.getByText('Work ID')).toBeHidden()
  await album.getByRole('button', { name: 'Write these changes' }).click()
  await expect(album).toContainText('The library and the files are up to date')
})

test('switch an album from Discogs to MusicBrainz', async ({ page }) => {
  await page.goto('/#library/691')
  const album = page.getByRole('dialog')
  const change = album.getByRole('button', { name: 'Switch to MusicBrainz' })
  await album.getByText('Update metadata').click()
  await expect(album.getByRole('button', { name: 'Look for changes' })).toBeVisible()
  await expect(change).toHaveCount(0)
  await page.goto('/#library/689')
  await album.getByText('Update metadata').click()
  await change.click()
  await expect(album).toContainText('MusicBrainz says that it is the same release')
  await expect(album.getByRole('row', { name: /Provider/ })).toContainText('DiscogsMusicBrainz')
  await album.getByRole('button', { name: 'Write these changes' }).click()
  await expect(album).toContainText('The library and the files are up to date')
})

test('covers start small, and the chosen size is remembered', async ({ page }) => {
  await page.goto('/#library')
  const width = async () => (await page.locator('.grid .cover').first().boundingBox())!.width
  const size = page.getByRole('combobox', { name: 'Cover size' })
  await expect(size).toHaveValue('small')
  const small = await width()
  expect(small).toBeLessThan(160)
  await size.selectOption('Large')
  const large = await width()
  expect(large).toBeGreaterThan(small)
  await page.reload()
  await expect(size).toHaveValue('large')
  expect(await width()).toBe(large)
  await page.getByRole('button', { name: 'List' }).click()
  await expect(size).toHaveCount(0)
})

test('the library falls back to the snapshot, and fits a phone', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 760 })
  await page.route(/api\/library/, (route) => route.fulfill({ status: 503, json: {} }))
  await page.goto('/#library')
  await expect(page.getByRole('status')).toContainText('cannot be read right now')
  await page.getByRole('button', { name: /Overland/ }).click()
  const album = page.getByRole('dialog')
  await expect(album).toContainText('Album #')
  await album.getByRole('button', { name: 'Close details' }).click()
  await page.unroute(/api\/library/)
  await expect(page.getByRole('searchbox')).toBeVisible({ timeout: 15000 })
  await page.getByRole('button', { name: 'List' }).click()
  const cover = await page.locator('.albums .cover').first().boundingBox()
  expect(cover!.width).toBeLessThan(50)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(375)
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
  await page.getByRole('button', { name: /Night Transit/ }).click()
  await modal.getByText('62.0%').click()
  await modal.getByText('5 matched · 5 extra').click()
  await expect(modal.getByText('Not on this release')).toHaveCount(5)
  expect(await modal.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(375)
})

test('match an album again and return to its new review', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: /Feu de nuit/ }).click()
  await page.getByRole('complementary').getByRole('button', { name: 'Match again' }).click()
  const status = page.getByRole('status')
  await expect(status).toContainText('Queued')
  await expect(status).toContainText('Needs review')
  const row = page.getByRole('button', { name: /Feu de nuit/ })
  await expect(row).toHaveCount(1)
  await expect(row).toHaveAttribute('aria-pressed', 'true')
  await expect(row).toContainText('Just now')
})

test('a single disc asks for the others', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: /Orchard Songs/ }).click()
  const details = page.getByRole('complementary')
  await expect(details).toContainText('Match again to review them together')
  await details.getByRole('button', { name: 'Match again' }).click()
  await expect(page.getByRole('status')).toContainText('Needs review')
  await expect(details).not.toContainText('Match again to review them together')
})

test('review a release from a pasted link', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: /Tidal Memory/ }).click()
  const details = page.getByRole('complementary')
  await expect(details).toContainText('The importer will try again after')
  await expect(details).toContainText('It imports a strong match')
  await details.getByRole('button', { name: 'Use a release link' }).click()
  const id = '00000000-0000-0000-0000-00000000002a'
  const input = details.getByRole('textbox', { name: 'Release link' })
  // Typing a slash here must not jump to the search.
  await input.pressSequentially('musicbrainz.org/release-group/' + id)
  await details.getByRole('button', { name: 'Review' }).click()
  await expect(details).toContainText('not to a release group')
  await input.fill(`https://musicbrainz.org/release/${id}?tport=8000`)
  await input.press('Enter')
  await expect(page.getByRole('status')).toContainText('Release loaded, ready to review')
  await expect(details).not.toContainText('try again after')
  await expect(details.getByRole('link', { name: 'MusicBrainz', exact: true })).toHaveAttribute(
    'href',
    'https://musicbrainz.org/release/' + id,
  )
  await details.getByRole('button', { name: 'Import this release' }).click()
  await expect(details.getByRole('group', { name: 'Confirm import' })).toContainText('as Tidal Memory')
})

test('review and import a Discogs release', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: /Tidal Memory/ }).click()
  const details = page.getByRole('complementary')
  await details.getByRole('button', { name: 'Use a release link' }).click()
  const input = details.getByRole('textbox', { name: 'Release link' })
  await input.fill('https://www.discogs.com/master/42')
  await input.press('Enter')
  await expect(details).toContainText('not to a release group, master')
  await input.fill('www.discogs.com/release/42-Tidal-Memory')
  await input.press('Enter')
  await expect(page.getByRole('status')).toContainText('Release loaded, ready to review')
  const link = details.getByRole('link', { name: 'Discogs', exact: true })
  await expect(link).toHaveAttribute('href', 'https://www.discogs.com/release/42-Tidal-Memory')
  await details.getByRole('button', { name: 'Import this release' }).click()
  const confirm = details.getByRole('group', { name: 'Confirm import' })
  await expect(confirm).toContainText('from Discogs?')
  await confirm.getByRole('button', { name: 'Import' }).click()
  await expect(page.getByRole('status')).toContainText('Imported')
})

test('import an album without a release, keeping its tags', async ({ page }) => {
  await page.goto('/')
  const row = page.getByRole('button', { name: /Feu de nuit/ })
  await row.click()
  const details = page.getByRole('complementary')
  await details.getByRole('button', { name: 'Import as-is' }).click()
  const confirm = details.getByRole('group', { name: 'Confirm import' })
  await expect(confirm).toContainText(/Import \d+ files with their current tags, as Feu de nuit by Léo Marin\?/)
  await confirm.getByRole('button', { name: 'Cancel' }).click()
  await details.getByRole('button', { name: 'Import as-is' }).click()
  await confirm.getByRole('button', { name: 'Import' }).click()
  const status = page.getByRole('status')
  await expect(status).toContainText('Imported')
  await expect(row).toHaveCount(0)
  // Without verified files there is nothing to import.
  await page.getByRole('button', { name: /Parallel Lines/ }).click()
  await expect(details.getByRole('button', { name: 'Import as-is' })).toHaveCount(0)
})

test('ignore and defer albums, then bring one back', async ({ page }) => {
  await page.goto('/')
  const details = page.getByRole('complementary')
  const status = page.getByRole('status')
  const row = page.getByRole('button', { name: /Slow Current/ })
  await row.click()
  await page.route('**/decision', (route) => route.abort())
  await details.getByRole('button', { name: 'Ignore' }).click()
  await expect(details).toContainText('may not be saved')
  await page.unroute('**/decision')
  await details.getByRole('button', { name: 'Ignore' }).click()
  await expect(status).toContainText('Slow Current · Ignored until its files change')
  await expect(row).toHaveCount(0)
  // The next album is ready for a decision.
  await expect(details.getByRole('heading', { name: 'Night Transit' })).toBeVisible()
  await details.getByRole('button', { name: 'Defer for a week' }).click()
  await expect(status).toContainText('Night Transit · Deferred until')
  await page.getByRole('button', { name: /^Deferred/ }).click()
  await expect(page.getByRole('button', { name: /Night Transit/ })).toBeVisible()
  await expect(details.getByRole('button', { name: 'Match again' })).toHaveCount(0)
  await page.reload()
  await page.getByRole('button', { name: /^Ignored/ }).click()
  await row.click()
  await details.getByRole('button', { name: 'Move back to inbox' }).click()
  await expect(row).toHaveCount(0)
  await page.getByRole('button', { name: /^Needs attention/ }).click()
  await expect(row).toBeVisible()
})

test('confirm a release, follow its import and report a stopped worker', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: /Soft Geometry/ }).click()
  const details = page.getByRole('complementary')
  await details.getByText('79.8%').click()
  await details.getByRole('button', { name: 'Import this release' }).click()
  const confirm = details.getByRole('group', { name: 'Confirm import' })
  await expect(confirm).toContainText('Import 10 files as Soft Geometry (Deluxe) by Mira Vale, from MusicBrainz?')
  await expect(confirm).toContainText('The release has 3 more')
  await page.route('**/accept', (route) =>
    route.fulfill({ status: 503, json: { detail: 'worker_unavailable' } }),
  )
  await confirm.getByRole('button', { name: 'Import' }).click()
  await expect(confirm).toContainText('Nothing was imported')
  await page.unroute('**/accept')
  await confirm.getByRole('button', { name: 'Try again' }).click()
  const status = page.getByRole('status').filter({ hasText: 'Soft Geometry' })
  await expect(status).toContainText('Imported')
  await expect(page.getByRole('button', { name: /Soft Geometry/ })).toHaveCount(0)
  // Another provider's release has no accept action.
  await page.getByRole('link', { name: 'Activity' }).click()
  await page.getByRole('button', { name: /Soft Geometry.*Needs review/ }).click()
  await expect(details.getByRole('button', { name: 'Import this release' })).toHaveCount(0)
})

test('delete an album only after confirming it', async ({ page }) => {
  await page.goto('/#library')
  await page.getByRole('button', { name: /Cobalt/ }).click()
  const album = page.getByRole('dialog')
  await album.getByRole('button', { name: 'Delete album' }).click()
  const confirm = album.getByRole('group', { name: 'Confirm deletion' })
  await expect(confirm).toContainText(/Cobalt by Tomas Gray, \d+ tracks, [\d.]+ MB/)
  await expect(confirm).toContainText('This cannot be undone here. This also deletes origin.yaml.')
  await expect(confirm).toContainText(/if you still have it, is not touched: \/downloads\//)
  await confirm.getByRole('button', { name: 'Cancel' }).click()
  await expect(confirm).toHaveCount(0)

  await page.route('**/delete', (route) => route.fulfill({ status: 409, json: { detail: 'album_changed' } }))
  await album.getByRole('button', { name: 'Delete album' }).click()
  await confirm.getByRole('button', { name: 'Delete for good' }).click()
  await expect(confirm).toContainText('This album changed since you opened it')
  await page.unroute('**/delete')
  await confirm.getByRole('button', { name: 'Delete for good' }).click()
  await expect(album).toHaveCount(0)
  const status = page.getByRole('status')
  await expect(status).toContainText('Waiting to delete Cobalt')
  await expect(status).toContainText('Deleted Cobalt')
  await status.getByText('Other files left in the folder: 1').click()
  await expect(status).toContainText('rip.log')
  await expect(page.locator('.grid button').filter({ hasText: 'Cobalt' })).toHaveCount(0)

  await page.getByRole('link', { name: 'Activity' }).click()
  await page.getByText('Deletions').click()
  await expect(page.locator('.removals')).toContainText('Deleted Cobalt by Tomas Gray')
  await page.getByRole('button', { name: /Cobalt/ }).click()
  const details = page.getByRole('complementary')
  await expect(details).toContainText('Deleted from the library on')
  await details.getByRole('button', { name: 'Match again' }).click()
  await expect(status).toContainText('Needs review')
})

test('compare a duplicate, then keep both or replace the old album', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 760 })
  await page.goto('/')
  await page.getByRole('button', { name: /Parallel Lines/ }).click()
  const details = page.getByRole('dialog')
  await expect(details.getByRole('row', { name: 'Bit depth 24 bit 16 bit' })).toBeVisible()
  await expect(details.getByRole('row', { name: 'Sample rate 96 kHz 44.1 kHz' })).toBeVisible()
  await details.getByText('1 of 11 differ').click()
  await expect(details.getByRole('listitem').filter({ hasText: 'Alternate Take' })).toContainText(
    '“Second Shape” in the library',
  )
  expect(await details.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0)
  await expect(details.getByRole('button', { name: 'Keep existing' })).toBeVisible()

  const sent: unknown[] = []
  await page.route('**/accept', (route) => {
    sent.push(route.request().postDataJSON().existing)
    return route.fulfill({ status: 409, json: { detail: 'unknown_album' } })
  })
  const confirm = details.getByRole('group', { name: 'Confirm import' })
  await details.getByRole('button', { name: 'Keep both' }).click()
  await confirm.getByRole('button', { name: 'Import', exact: true }).click()
  await expect(confirm).toContainText('no longer one of the duplicates')
  await confirm.getByRole('button', { name: 'Cancel' }).click()
  expect(sent).toEqual(['keep'])
  await page.unroute('**/accept')

  await details.getByRole('button', { name: 'Replace album #487' }).click()
  await expect(confirm).toContainText(/then delete Parallel Lines by North Arcade \(album #487, 11 tracks, [\d.]+ MB\)/)
  await expect(confirm).toContainText('This also deletes origin.yaml.')
  await confirm.getByRole('button', { name: 'Import and replace' }).click()
  await expect(details).toHaveCount(0)
  await page.goto('/#activity')
  await page.getByRole('button', { name: /Parallel Lines.*Imported/ }).click({ timeout: 10000 })
  await expect(details).toContainText('Deleted Parallel Lines by North Arcade', { timeout: 10000 })
})

test('match everything that was never matched, and stop when the worker is down', async ({ page }) => {
  await page.route('**/api/state', async (route) => {
    const response = await route.fetch()
    const data = await response.json()
    const open = data.jobs.filter((job: { retryable: boolean; status: string }) => job.retryable && job.status !== 'imported')
    open.forEach((job: { reason: string }, index: number) => (job.reason = index < 3 ? 'missed' : 'weak'))
    await route.fulfill({ response, json: data })
  })
  const sent: string[] = []
  let status = 503
  await page.route('**/retry', (route) => {
    sent.push(route.request().url())
    return route.fulfill({ status, json: { attempt: 'x', detail: 'worker_unavailable' } })
  })
  await page.goto('/')
  const bar = page.locator('.bulk')
  await bar.getByRole('button', { name: 'Match all 3' }).click()
  await expect(bar).toContainText('The importer is not running')
  expect(sent).toHaveLength(1)
  status = 202
  await bar.getByRole('button', { name: 'Match all 3' }).click()
  await expect.poll(() => sent.length).toBe(4)
  expect(new Set(sent).size).toBe(3)
  await expect(bar).toContainText('3 albums are not matched yet')
  await page.screenshot({ path: 'test-results/all.png' })
})

test('say when a pause does not hold, and when an import may be stuck', async ({ page }) => {
  let importer: string | null = null
  await page.route('**/api/state', async (route) => {
    const state = await (await route.fetch()).json()
    const job = state.jobs.find((job: { status: string }) => job.status === 'importing')
    if (importer === 'down') job.updated = new Date(Date.now() - 31 * 60000).toISOString()
    await route.fulfill({ json: { ...state, paused: true, importer } })
  })
  await page.goto('/')
  await expect(page.getByText('A pause was asked for.')).toBeVisible()
  await expect(page.getByText('Imports are paused')).toHaveCount(0)
  importer = 'free'
  await page.reload()
  await expect(page.getByText('Pausing imports…')).toBeVisible()
  await expect(page.getByText('An import may be stuck.')).toHaveCount(0)
  importer = 'down'
  await page.reload()
  await expect(page.getByText('Your pause does not hold new downloads back')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Resume imports' })).toHaveCount(0)
  await expect(page.getByText('An import may be stuck.')).toBeVisible()
  await page.getByRole('link', { name: 'Show it' }).click()
  await expect(page.getByRole('complementary')).toBeVisible()
})

test('warn when the plugins in Beets have another version', async ({ page }) => {
  await page.goto('/')
  const banner = page.getByRole('status').filter({ hasText: 'Update the UI and its plugins together.' })
  await expect(page.getByRole('heading').first()).toBeVisible()
  await expect(banner).toHaveCount(0)
  await page.route('**/api/state', async (route) => {
    const state = await (await route.fetch()).json()
    await route.fulfill({ json: { ...state, version: '0.12.0', plugins: '0.11.0 or older' } })
  })
  await page.reload()
  await expect(banner).toContainText('The UI is version 0.12.0, the plugins in Beets are 0.11.0 or older.')
  await page.screenshot({ path: 'test-results/versions.png' })
})

test('say when new downloads are not watched', async ({ page }) => {
  await page.goto('/')
  await page.locator('.health summary').click()
  await expect(page.locator('.health')).toContainText('New downloadsWatched')
  const banner = page.getByRole('status').filter({ hasText: 'New downloads are not imported right now.' })
  await expect(banner).toHaveCount(0)
  await page.route('**/api/state', async (route) => {
    const state = await (await route.fetch()).json()
    const watch = { error: 'missing', folder: '/downloads', at: '2026-07-01T10:00:00Z' }
    await route.fulfill({ json: { ...state, watch } })
  })
  await page.reload()
  await expect(banner).toContainText('/downloads cannot be found. Is its disk mounted? Last seen on')
  await page.screenshot({ path: 'test-results/unwatched.png' })
})

test('pause and resume imports', async ({ page }) => {
  await page.goto('/')
  const banner = page.getByRole('status').filter({ hasText: 'Imports are paused' })
  await expect(banner).toHaveCount(0)
  await page.route('**/api/pause', (route) => route.fulfill({ status: 503, json: { detail: 'worker_unavailable' } }))
  await page.locator('.health summary').click()
  await page.getByRole('button', { name: 'Pause imports' }).click()
  await expect(page.locator('.health')).toContainText('The importer is not running')
  await page.unroute('**/api/pause')
  await page.getByRole('button', { name: 'Pause imports' }).click()
  await expect(banner).toBeVisible()
  await expect(page.getByRole('button', { name: 'Pause imports' })).toHaveCount(0)
  await page.screenshot({ path: 'test-results/paused.png' })
  await banner.getByRole('button', { name: 'Resume imports' }).click()
  await expect(banner).toHaveCount(0)
})

test('bring back the ignored albums that a search shows', async ({ page }) => {
  await page.goto('/')
  const details = page.getByRole('complementary')
  const ignored = page.getByRole('button', { name: /^Ignored/ })
  const names: string[] = []
  for (const count of [1, 2]) {
    names.push(await page.locator('.row strong').first().innerText())
    await page.locator('.row').first().click()
    await details.getByRole('button', { name: /^(Ignore|Keep existing)$/ }).click()
    await expect(ignored).toContainText(String(count))
  }
  await ignored.click()
  const bar = page.locator('.bulk')
  await expect(bar.getByRole('button', { name: 'Move back all 2' })).toBeVisible()
  await page.screenshot({ path: 'test-results/ignored.png' })
  await page.getByLabel('Search').fill(names[0])
  await expect(bar).toHaveCount(0)
  await page.getByLabel('Search').fill('')
  await bar.getByRole('button').click()
  await expect(ignored).toContainText('0')
  await page.getByRole('button', { name: /^Needs attention/ }).click()
  for (const name of names) await expect(page.getByRole('button', { name }).first()).toBeVisible()
})

test('choose what this browser is notified about, and open an import from a link', async ({ page }) => {
  // The browser of the tests has no push service.
  await page.addInitScript(() => {
    let current: object | null = null
    const endpoint = 'https://push.test/browser'
    const made = { options: {}, unsubscribe: async () => (current = null), toJSON: () => ({ endpoint }) }
    PushManager.prototype.getSubscription = async () => current as PushSubscription
    PushManager.prototype.subscribe = async () => (current = made) as unknown as PushSubscription
    Notification.requestPermission = async () => (localStorage.getItem('blocked') ? 'denied' : 'granted')
  })
  const sent: object[] = []
  await page.route('**/api/push', async (route) => {
    if (route.request().method() === 'GET') return route.continue()
    sent.push(route.request().postDataJSON())
    await route.fulfill({ json: {} })
  })
  await page.goto('/')
  const menu = page.locator('.notify')
  await menu.locator('summary').click()
  const review = menu.getByRole('checkbox', { name: 'Imports that need you' })
  await page.evaluate(() => localStorage.setItem('blocked', '1'))
  await review.click()
  await expect(menu.getByRole('alert')).toContainText('This browser blocks notifications')
  await expect(review).not.toBeChecked()
  await page.evaluate(() => localStorage.removeItem('blocked'))
  await review.click()
  await expect(review).toBeChecked()
  await menu.getByRole('checkbox', { name: 'Automatic imports' }).click()
  await expect(menu.getByRole('checkbox', { name: 'Automatic imports' })).toBeChecked()
  await page.screenshot({ path: 'test-results/notify.png' })
  const subscription = { endpoint: 'https://push.test/browser' }
  expect(sent).toEqual([
    { subscription, topics: ['review'] },
    { subscription, topics: ['review', 'imported'] },
  ])
  // The demo server does not know this browser, as its answer was invented here.
  const attempt = menu.getByRole('button', { name: 'Send a test' })
  await attempt.click()
  await expect(menu.getByRole('alert')).toContainText('no longer registered')
  await page.route('**/api/push/test', (route) => route.fulfill({ status: 502, json: { detail: 'push_failed' } }))
  await attempt.click()
  await expect(menu.getByRole('alert')).toContainText('Does the server have access to the internet?')
  await page.route('**/api/push/test', (route) => route.fulfill({ json: {} }))
  await attempt.click()
  await expect(menu.getByRole('status')).toContainText('Sent.')
  await expect(menu.getByRole('alert')).toHaveCount(0)
  const { jobs } = await (await page.request.get('/api/state')).json()
  const job = jobs.find((j: { title: string }) => j.title === 'Orchard Songs')
  await page.evaluate((id) => (location.hash = 'inbox/' + id), job.id)
  await expect(page.getByRole('complementary').getByRole('heading', { name: 'Orchard Songs' }).first()).toBeVisible()
})

test('say when an album was matched without MusicBrainz', async ({ page }) => {
  const { jobs } = await (await page.request.get('/api/state')).json()
  const job = jobs.find((j: { unanswered: string | null }) => j.unanswered)
  await page.goto('/#activity/' + job.id)
  const outcome = page.getByRole('complementary').getByRole('region', { name: 'Outcome' })
  await expect(outcome).toContainText('MusicBrainz did not answer, so this was matched without it.')
  await expect(outcome.getByRole('link', { name: 'artist and album' })).toBeVisible()
})
