import { chromium } from 'playwright-core'
import { strict as assert } from 'node:assert'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const out = resolve(process.env.OUT || 'dist/check')
mkdirSync(out, { recursive: true })
const url = pathToFileURL(resolve('dist/index.html')).href + '#office'
const browser = await chromium.launch({ executablePath: process.env.CHROME })
const page = await browser.newPage({
  viewport: { width: 1440, height: 940 },
  reducedMotion: 'reduce',
  offline: true,
})
const errors = []
page.on('pageerror', (e) => errors.push(e.message))
page.setDefaultTimeout(4000)
const toggle = async () => {
  await page.getByRole('button', { name: 'Settings', exact: true }).click()
  await page.locator('.settings-dialog[open]').waitFor()
}
const close = async () => {
  await page.keyboard.press('Escape')
  await page.locator('.settings-dialog').waitFor({ state: 'detached' })
}
const size = (name) => page.getByRole('radio', { name, exact: true }).check()
const go = async (label) => page.getByRole('button', { name: label, exact: true }).first().click()
const capture = async (name) => {
  await page.mouse.move(1, 1)
  await page.screenshot({ path: out + '/' + name + '.png' })
}
const choose = async (id) => {
  await page.getByRole('radio', { name: id, exact: true }).check()
  assert.equal(await page.locator('.studio').getAttribute('data-theme'), id.toLowerCase())
}
const themes = ['Original', 'Graphite', 'Apricot', 'Sage', 'Silver', 'Lagoon']
try {
  await page.goto(url)
  await page.waitForSelector('.floor')
  await page.evaluate(() => document.fonts.ready)
  await toggle()
  assert.equal(await page.locator('header .theme-toggle').count(), 0)
  assert.equal(
    await page.getByRole('radiogroup', { name: 'Color theme' }).getByRole('radio').count(),
    themes.length,
  )
  assert.ok(await page.getByRole('switch').isDisabled())
  assert.ok(await page.getByRole('switch').isChecked())
  assert.ok(await page.getByRole('button', { name: 'Restore defaults' }).isDisabled())
  assert.equal(await page.locator('.studio').getAttribute('data-theme'), 'original')
  assert.ok(await page.getByRole('radio', { name: 'Original' }).isChecked())
  await capture('picker')
  for (let i = 0; i < 8; i++) {
    await page.keyboard.press('Escape')
    await page.keyboard.press('Meta+,')
    await page.locator('.settings-dialog[open]').waitFor()
    assert.equal(await page.locator('.settings-dialog').count(), 1)
  }
  for (const theme of themes) {
    if (theme !== themes[0]) await toggle()
    await choose(theme)
    await close()
    await page.mouse.move(1, 1)
    const ratios = await page.evaluate(() => {
      const canvas = document.createElement('canvas').getContext('2d')
      function luminance(value) {
        canvas.fillStyle = value
        canvas.fillRect(0, 0, 1, 1)
        const rgb = canvas.getImageData(0, 0, 1, 1).data.slice(0, 3)
        return Array.from(rgb).reduce((total, c, i) => {
          const v = c / 255
          return (
            total +
            [0.2126, 0.7152, 0.0722][i] * (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
          )
        }, 0)
      }
      function contrast(fg, bg) {
        const a = luminance(fg),
          b = luminance(bg)
        return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)
      }
      const style = (s) => getComputedStyle(document.querySelector(s))
      const pair = (s, b = s) => contrast(style(s).color, style(b).backgroundColor)
      const role = (key) =>
        style('.studio')
          .getPropertyValue('--' + key)
          .trim()
      return {
        primary: pair('.new'),
        hover: contrast(role('on-button'), role('button-hover')),
        selected: pair('.rail .current'),
        link: pair('.decision strong', '.overview-side'),
        note: pair('.person small', '.overview-side'),
        body: pair('.team-summary span', '.studio'),
        placeholder: contrast(role('muted'), role('field')),
        replay: pair('.floor-plan .office-title button'),
      }
    })
    for (const [key, value] of Object.entries(ratios))
      assert.ok(value >= 4.5, theme + ' ' + key + ' ' + value)
    console.log(theme, Math.min(...Object.values(ratios)).toFixed(2), 'minimum ratio')
    await capture('office-' + theme)
    await go('Open CSV export')
    await page.locator('textarea').fill('Can we ship this change?')
    await capture('chat-' + theme)
    await toggle()
    await choose(theme === 'Silver' ? 'Sage' : 'Silver')
    assert.equal(await page.locator('textarea').inputValue(), 'Can we ship this change?')
    await choose(theme)
    await size('Larger')
    await close()
    for (const selector of ['.msg-text', '.composer textarea'])
      assert.equal(
        await page
          .locator(selector)
          .first()
          .evaluate((el) => getComputedStyle(el).fontSize),
        '18px',
      )
    await page.keyboard.press('Meta+,')
    await size('Default')
    await close()
    await page.locator('textarea').fill('')
    await go('Office')
  }
  await toggle()
  await choose('Sage')
  await size('Large')
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await page.locator('.motion-row input:enabled:not(:checked)').waitFor()
  await page.getByRole('switch').check()
  await page.waitForSelector('.studio[data-reduce-motion=true]')
  await page.reload()
  await page.waitForSelector('.studio[data-theme=sage][data-size=large][data-reduce-motion=true]')
  await go('Replay meeting')
  await page.waitForSelector('.meeting-caption', { timeout: 1300 })
  assert.equal(await page.locator('.walking').count(), 0)
  assert.equal(await page.locator('.seated').count(), 3)
  await page.reload()
  await page.waitForSelector('.floor')
  await toggle()
  await page.getByRole('radio', { name: 'Sage' }).focus()
  await page.keyboard.press('ArrowRight')
  await page.waitForSelector('.studio[data-theme=silver]')
  await go('Restore defaults')
  await page.waitForSelector(
    '.studio[data-theme=original][data-size=default][data-reduce-motion=false]',
  )
  await go('Close settings')
  await go('Open CSV export')
  await toggle()
  for (const width of [1280, 1152, 1071, 960, 800, 390, 320]) {
    await page.setViewportSize({ width, height: 800 })
    await choose('Graphite')
    const dims = await page
      .locator('.settings-dialog')
      .evaluate((el) => [el.scrollWidth, el.clientWidth])
    assert.equal(dims[0], dims[1])
    const layout = await page.evaluate(() => ({
      overflow: document.documentElement.scrollWidth > window.innerWidth,
      bar:
        document.querySelector('header').scrollWidth >
        document.querySelector('header').clientWidth + 1,
      inputs: [
        ...document.querySelectorAll(
          '.theme-grid input, .reading-choices input, .motion-row input',
        ),
      ].every((i) => i.getBoundingClientRect().right <= window.innerWidth),
    }))
    assert.deepEqual(layout, { overflow: false, bar: false, inputs: true }, 'width ' + width)
    if (width === 390 || width === 1152) await capture('picker-' + width)
  }
  await close()
  await page.getByRole('button', { name: 'Open navigation' }).click()
  await toggle()
  await go('Close settings')
  await page.evaluate(() => {
    localStorage.removeItem('crossmail.studio.appearance')
    localStorage.setItem('crossmail.studio.theme', 'lagoon')
  })
  await page.reload()
  await page.waitForSelector('.studio[data-theme=lagoon]')
  await page.goto(url.replace('#office', '?theme=apricot&appearance#office'))
  await page.waitForSelector('.studio[data-theme=apricot] .settings-dialog[open]')
  await choose('Silver')
  assert.equal(new URL(page.url()).searchParams.get('theme'), 'silver')
  await close()
  const blocked = await browser.newPage({ offline: true })
  await blocked.addInitScript(() =>
    Object.defineProperty(window, 'localStorage', {
      get() {
        throw new Error('disabled')
      },
    }),
  )
  await blocked.goto(url)
  await blocked.getByRole('button', { name: 'Settings', exact: true }).click()
  assert.ok(await blocked.getByRole('radio', { name: 'Original' }).isChecked())
  await blocked.getByRole('radio', { name: 'Apricot' }).check()
  await blocked.locator('.studio[data-theme=apricot] [role=status]').waitFor({ timeout: 3000 })
  await blocked.close()
  assert.deepEqual(errors, [])
  console.log(
    'OK: Settings, legacy preferences, six themes, accessibility, reduced motion, text size, drafts, shortcuts, responsive and offline layout.',
  )
} finally {
  await browser.close()
}
