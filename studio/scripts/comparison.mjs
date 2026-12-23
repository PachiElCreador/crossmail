import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const dir = resolve(process.env.OUT || 'dist/check')
mkdirSync(dir, { recursive: true })
const browser = await chromium.launch({ executablePath: process.env.CHROME })
const base = pathToFileURL(resolve('dist/index.html')).href
const page = await browser.newPage({
  offline: true,
  viewport: { width: 1440, height: 940 },
  reducedMotion: 'reduce',
})
const errors = []
page.on('pageerror', (e) => errors.push(e.message))
page.on('request', (r) => {
  if (/^https?:/.test(r.url())) errors.push('Network request')
})
page.setDefaultTimeout(4000)
const button = (name) => page.getByRole('button', { name, exact: true }).first()
const go = (name) => button(name).click()
const shot = async (label) => {
  await page.mouse.move(1, 1)
  await page.screenshot({ path: resolve(dir, label + '.png') })
  const overflow = await page.evaluate(() =>
    [
      ...document.querySelectorAll(
        'html, .compare, .compare-page, .response, .thread-top, .history, .modal, .work, .compare-footer, .batch-item',
      ),
    ].some((el) => el.scrollWidth > el.clientWidth + 1),
  )
  assert.equal(overflow, false, label)
}
const count = (selector) => page.locator(selector).count()
const names = ['Export lead', 'CSV writer', 'Export QA', 'Search lead', 'Index builder']
const texts = (selector) => page.locator(selector).allTextContents()
const messages = () => page.locator('.rail button:has-text("Messages")').first().click()
try {
  await page.goto(base)
  await page.waitForSelector('.floor')
  await page.evaluate(() => document.fonts.ready)
  assert.deepEqual(await texts('.nameplate'), names)
  assert.deepEqual(await texts('.overview-side .person b'), names)
  await messages()
  await shot('messages-compare')
  await page.locator('.batch-item').click()
  assert.equal(await count('.response-text'), 3)
  assert.ok(await button('Bring to table').isDisabled())
  await page.locator('.response input').first().focus()
  await page.keyboard.press('Space')
  await page.locator('.response label').nth(2).click()
  await shot('compare')
  await go('Bring to table')
  assert.equal(await count('.response'), 2)
  assert.equal(await count('.table-team img'), 3)
  assert.equal(await count('.channels button:has-text("Roundtable")'), 0)
  await go('Edit selection')
  assert.equal(await count('.response input:checked'), 2)
  await go('Bring to table')
  await shot('share')
  await go('Create room and share')
  await shot('room')
  assert.equal(await count('.msg'), 1)
  assert.deepEqual(await texts('.shared-quote b'), ['Export lead', 'Export QA'])
  assert.deepEqual(await texts('.context .person b'), names.slice(0, 3))
  assert.doesNotMatch(
    await page.locator('.history').innerText(),
    /manual join|coordinate the CSV review|two rows/,
  )
  await messages()
  await page.locator('.batch-item').click()
  assert.deepEqual(await texts('.shared-marker'), [
    'Shared at the table',
    'Kept private',
    'Shared at the table',
  ])
  await go('Open roundtable')
  assert.equal(await count('.channels button:has-text("Roundtable")'), 1)

  // Repeated prompts to identical recipients must not share a thread or a selection.
  for (const answer of ['First response', 'Second response']) {
    await go('New message')
    assert.deepEqual(await texts('.choice b'), names)
    for (const i of [0, 2, 3, 4]) await page.locator('.choice').nth(i).click()
    await page.locator('.format').selectOption('private')
    await page
      .locator('dialog textarea')
      .fill('**Same question**\n\n- First task\n- Check `cities.csv`')
    await page.locator('dialog .submit').click()
    await page.locator('dialog').getByRole('button', { name: 'Compare replies' }).click()
    assert.equal(await count('.response-text'), 0)
    assert.equal(await count('.pending-reply'), 4)
    assert.equal(await page.locator('.md-question strong').innerText(), 'Same question')
    assert.equal(await page.locator('.md-question li').count(), 2)
    await page.locator('.md-question-heading .md-source').click()
    assert.match(await page.locator('.md-question').innerText(), /\*\*Same question\*\*/)
    await page.locator('.md-question-heading .md-source').click()
    await go('Simulate reply')
    await page.locator('.response textarea').fill('   ')
    assert.ok(await button('Add reply').isDisabled())
    await page.locator('.response textarea').fill(answer)
    await go('Add reply')
    assert.deepEqual(await texts('.response-text'), [answer])
  }
  await page.locator('.response label').click()
  await go('Bring to table')
  await go('Create room and share')
  assert.deepEqual(await texts('.shared-quote'), ['Export leadSecond response'])
  await messages()
  await page.locator('.batch-item').first().click()
  await go('Simulate reply')
  await page.locator('.response textarea').fill('Late and private')
  await go('Add reply')
  await go('Open roundtable')
  assert.equal(await count('.shared-quote'), 1)
  assert.doesNotMatch(await page.locator('.history').innerText(), /Late and private|First response/)
  await messages()
  await page.locator('.batch-item').nth(1).click()
  assert.deepEqual(await texts('.response-text'), ['First response'])
  await go('Open direct chat with Export lead')
  assert.equal(await count('.compare-link'), 3)
  await page.locator('.compare-link').nth(1).click()
  assert.deepEqual(await texts('.response-text'), ['First response'])
  await go('Reset demo')
  await page.locator('.confirm .new').click()
  await messages()
  assert.equal(await count('.batch-item'), 1)
  assert.equal(await count('.channels button:has-text("Roundtable")'), 0)
  for (const width of [320, 390, 768, 1024, 1152, 1920]) {
    await page.setViewportSize({ width, height: width < 400 ? 844 : 850 })
    await page.goto(base + '?compare&width=' + width)
    await page.waitForSelector('.response')
    await page.locator('.response label').last().click()
    await page.locator('.compare-page').evaluate((el) => (el.scrollTop = 0))
    await shot('compare-' + width)
    await go('Bring to table')
    assert.equal(await page.locator('.compare-page').evaluate((el) => el.scrollTop), 0)
    await shot('share-' + width)
    await go('Create room and share')
    await shot('table-' + width)
  }
  assert.deepEqual(errors, [])
  console.log(
    'OK: private copies, exact reply links, share preview, selected quotes, late replies, reset, keyboard selection, session labels, six widths and no network.',
  )
} finally {
  await browser.close()
}
