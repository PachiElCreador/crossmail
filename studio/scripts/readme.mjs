// Records the office scene of the offline demo for the README, one frame at a time, so every run gives the same film.
// Needs `pnpm build`, CHROME and img2webp (libwebp). Writes ../assets/office.webp and office-still.webp.
import { chromium } from 'playwright-core'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const step = 1000 / 15
const assets = resolve('../assets')
const dir = mkdtempSync(join(tmpdir(), 'crossmail-film-'))
const browser = await chromium.launch({ executablePath: process.env.CHROME })
try {
  const page = await browser.newPage({
    viewport: { width: 1360, height: 940 },
    deviceScaleFactor: 2,
  })
  await page.clock.install({ time: new Date('2026-01-01T09:41:00') })
  await page.goto(pathToFileURL(resolve('dist/index.html')).href + '#office')
  await page.waitForSelector('.floor')
  await page.evaluate(() => document.fonts.ready)
  await page.clock.pauseAt(new Date('2026-01-01T09:42:00'))
  await page.addStyleTag({
    content:
      '*:has(.floor) { background: transparent !important } .table-spot { visibility: hidden }',
  })
  const frames = []
  let shots = 0
  const shoot = async (ms) => {
    const file = join(dir, String(shots++).padStart(4, '0') + '.png')
    await page.locator('.floor').screenshot({ path: file, omitBackground: true })
    frames.push([file, Math.round(ms)])
  }
  // CSS animations ignore the fake clock: hold each one at the time this film has reached.
  const advance = async () => {
    await page.clock.runFor(step)
    await page.evaluate((step) => {
      const seen = (window.filmed ??= new Map())
      for (const a of document.getAnimations()) {
        a.pause()
        seen.set(a, (seen.get(a) ?? 0) + step)
        a.currentTime = seen.get(a)
      }
    }, step)
  }
  const caption = () => page.locator('.meeting-caption').count()
  const walk = async (until, pace = 1) => {
    for (let i = 0; i < 150 && !(await until()); i++) {
      for (let n = 0; n < pace; n++) await advance()
      await shoot(step * 0.8)
    }
  }
  const walking = () => page.locator('.walking').count()
  await advance()
  await shoot(1100)
  await page.getByRole('button', { name: 'Replay meeting', exact: true }).first().click()
  await page.mouse.move(5, 5)
  await walk(async () => (await caption()) > 0)
  for (let turn = 1; turn <= 3; turn++) {
    const text = await page.locator('.meeting-caption').innerText()
    for (let i = 0; i < 5; i++) await advance() // Let the bubble settle before holding it.
    await shoot(2900)
    for (let i = 0; i < 90; i++) {
      if (!(await caption()) || (await page.locator('.meeting-caption').innerText()) !== text) break
      await advance()
    }
  }
  while (!(await walking())) await advance()
  await walk(async () => !(await walking()), 2) // The way back tells nothing new: show it twice as fast.
  await advance()
  await shoot(900)
  const total = frames.reduce((sum, [, ms]) => sum + ms, 0)
  const args = frames.flatMap(([file, ms]) => ['-d', String(ms), file])
  execFileSync('img2webp', [
    '-loop',
    '0',
    '-lossy',
    '-q',
    '82',
    '-m',
    '6',
    ...args,
    '-o',
    join(assets, 'office.webp'),
  ])
  const still = frames.filter(([, ms]) => ms === 2900)[2][0]
  execFileSync('img2webp', [
    '-lossy',
    '-q',
    '88',
    '-m',
    '6',
    still,
    '-o',
    join(assets, 'office-still.webp'),
  ])
  console.log(frames.length + ' frames, ' + (total / 1000).toFixed(1) + ' s')
  if (process.env.KEEP) console.log(dir)
} finally {
  await browser.close()
  if (!process.env.KEEP) rmSync(dir, { recursive: true, force: true })
}
