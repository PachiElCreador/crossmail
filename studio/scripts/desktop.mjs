// Local Chromium + the actual private bridge. Never reads user settings or the live project.
import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import readline from 'node:readline'
import { chromium } from 'playwright-core'
import {
  mkdirSync,
  mkdtempSync,
  rmSync,
  existsSync,
  readFileSync,
  readdirSync,
  writeFileSync,
  renameSync,
} from 'node:fs'
import { tmpdir } from 'node:os'
import { resolve, join } from 'node:path'
import { pathToFileURL } from 'node:url'

const folder = mkdtempSync(join(tmpdir(), 'crossmail-studio-test-'))
const out = resolve(process.env.OUT || '.build/qa')
mkdirSync(out, { recursive: true })
const py = process.env.PYTHON || '../.venv/bin/python'
const fixture = JSON.parse(
  execFileSync(py, ['-B', 'tests/fixture.py', join(folder, 'demo')], { encoding: 'utf8' }),
)
const [a, b, c, d] = fixture.addresses
const testIndex = join(folder, '.codex')
mkdirSync(testIndex)
execFileSync(py, [
  '-B',
  '-c',
  `import sqlite3, time, sys
db=sqlite3.connect(sys.argv[1])
db.execute("CREATE TABLE threads (id, name, updated_at, source, agent_role, archived, cwd)")
for sid, label in [(sys.argv[3], "Export engine"), ("00000000-0000-4000-8000-00000000c0de", "Release design")]:
    db.execute("INSERT INTO threads VALUES (?,?,?,'vscode',NULL,0,?)", (sid,label,int(time.time()),sys.argv[2]))
db.commit()
db.close()`,
  join(testIndex, 'state_5.sqlite'),
  fixture.project,
  b.split(':')[1],
])
const hostURL = pathToFileURL(resolve('.build/web/desktop.html')).href
const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME || undefined,
})
const page = await browser.newPage({
  viewport: { width: 1440, height: 940 },
  reducedMotion: 'reduce',
})
page.setDefaultTimeout(12000)
const failures = [],
  ops = []
page.on('pageerror', (e) => {
  failures.push(e.message)
  console.log(e.message)
})
page.on('console', (msg) => {
  if (msg.type() === 'error') failures.push(msg.text().slice(0, 300))
})
page.on('request', (r) => {
  if (!r.url().startsWith('data:') && !r.url().startsWith('file:'))
    failures.push(r.url().slice(0, 120))
})
let child
let answers = []
function start() {
  child = spawn(py, ['-B', '-I', '-S', '-u', 'bridge/main.py', fixture.home, '--offline'], {
    env: { ...process.env, HOME: folder },
    stdio: ['pipe', 'pipe', 'pipe'],
  })
  child.stderr.on('data', (data) => console.log('Bridge:', String(data)))
  readline
    .createInterface({ input: child.stdout })
    .on('line', (line) => answers.shift()?.(JSON.parse(line)))
}
start()
async function stop() {
  if (child.exitCode !== null || child.signalCode !== null) return
  const ended = new Promise((resolve) => child.once('exit', resolve))
  child.stdin.end()
  await ended
}
let welcome = true
let offerProject = false
let failDraft = false
let failNext = ''
let postponePreview
let loseConfirmation = false
let chosen = []
await page.exposeFunction('nativeCall', async (req) => {
  ops.push(req.op)
  if (req.op === failNext) {
    return { ok: false, error: 'The test helper was briefly unavailable.' }
  }
  if (welcome && req.op === 'restore')
    return {
      ok: true,
      result: offerProject ? { suggested: fixture.project, mailbox: false } : null,
    }
  if (req.op === 'choose') {
    req = { op: 'open', data: { path: fixture.project } }
    welcome = false
  }
  if (req.op === 'chooseFiles') {
    if (!chosen.length) return { ok: true, result: null }
    req = { op: 'stageFiles', data: { ...req.data, paths: chosen.splice(0) } }
  }
  if (req.op === 'previewFile') req.op = 'filePreview'
  if (req.op === 'draft' && failDraft) return { ok: false, error: 'Test disk is unavailable.' }
  const answer = await new Promise((resolve) => {
    answers.push(resolve)
    child.stdin.write(JSON.stringify(req) + '\n')
  })
  if (req.op === 'filePreview' && answer.ok) {
    assert.ok(answer.result.includes('/asset.'))
    assert.ok(existsSync(answer.result))
    return { ok: true, result: true }
  }
  if (req.op === 'preview' && postponePreview) await postponePreview()
  if (req.op === 'confirm' && loseConfirmation) {
    assert.equal(answer.ok, true)
    // A committed write can be followed by a lost response.
    loseConfirmation = false
    return { ok: false, error: 'The connection ended after saving.' }
  }
  return answer
})
await page.addInitScript(() => {
  window.webkit = { messageHandlers: { studio: { postMessage: window.nativeCall } } }
})
const button = (name, base = page) => base.getByRole('button', { name, exact: true })
const click = async (name, base = page) => button(name, base).click()
const dialog = () => page.locator('dialog[open]').last()
const shot = async (name) => {
  await page.evaluate(() => document.fonts.ready)
  await page.screenshot({ path: join(out, name + '.png'), animations: 'disabled' })
  await sizeCheck(name)
}
async function sizeCheck(stage) {
  const widths = await page.evaluate(() =>
    Array.from(
      document.querySelectorAll(
        '.studio, main, .panels, .overview, .history, .setup-inner, .work, dialog[open], .modal, .compare-page, .floor-plan, .context, .rail, .floor',
      ),
    )
      .filter((n) => n.clientWidth && n.scrollWidth > n.clientWidth + 3)
      .map((n) => [n.className, n.clientWidth, n.scrollWidth]),
  )
  if (widths.length) failures.push([stage, 'horizontal overflow', widths])
}
const wait = async (sel) => page.locator(sel).first().waitFor()
const resize = async (width, height) => {
  await page.setViewportSize({ width, height })
  await page.evaluate(
    () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
  )
}
const go = async (name) =>
  page
    .locator('nav')
    .getByRole('button', { name: new RegExp('^' + name) })
    .first()
    .click()
const office = async () => {
  await wait('.floor')
  await dialog().waitFor({ state: 'hidden' })
}
async function extended() {
  await page.goto('about:blank')
  await stop()
  start()
  await page.goto(hostURL)
  await office()
  await go('Messages')
  assert.equal(await page.locator('.batch-item').count(), 2)
  await sameProjectNames()
  await directAndDraft()
  await editRecovery()
  await liveUpdates()
  await partialSend()
  await lanesAndRooms()
  await attachmentsCheck()
  await searchAndSize()
  await historyCheck()
  await markdownCheck()
  await manySessions()
}

const inboxDir = (addr) => join(fixture.project, '.agents', 'mail', addr.replace(':', '_'), 'inbox')
function inbox(addr) {
  const dir = inboxDir(addr)
  if (!existsSync(dir)) return []
  return readdirSync(dir)
    .filter((f) => f.endsWith('.json'))
    .map((f) => JSON.parse(readFileSync(join(dir, f), 'utf8')))
}
async function reopen() {
  await page.goto('about:blank')
  await stop()
  start()
  await page.goto(hostURL)
  await office()
}
async function approve(name) {
  await wait('dialog[open] .confirm .new svg.lucide-arrow-right')
  await click(name, dialog())
  await dialog().waitFor({ state: 'hidden' })
}
const selectByName = async (label) =>
  page.locator('.recipient-picker .choice').filter({ hasText: label }).click()
const messageField = () => page.getByLabel('Write a message', { exact: true })
const navItem = async (label) =>
  page.locator('nav .channels button').filter({ hasText: label }).first().click()
const waitForText = (value) => page.getByText(value, { exact: true }).first().waitFor()
async function sameProjectNames() {
  console.log('Shared session name across providers, reversible local aliases')
  const approvals = ops.filter((op) => op === 'confirm').length
  async function renameSession(label, next) {
    await navItem(label)
    await page.getByLabel('Local nickname').fill(next)
    await click('Save')
    await page.locator('.session-card b').filter({ hasText: next }).waitFor()
  }
  await renameSession('Export lead', 'Export crew')
  await renameSession('CSV writer', 'Export crew')
  await go('Office')
  await office()
  const labels = await page.locator('.channels .rail-identity').evaluateAll((rows) =>
    rows.map((el) =>
      Array.from(el.children)
        .map((child) => child.textContent)
        .join(' · '),
    ),
  )
  assert.ok(labels.some((l) => l === 'Export crew · Claude Code'))
  assert.ok(labels.some((l) => l === 'Export crew · Codex'))
  assert.ok(labels.some((l) => l.includes('Claude Code') && l.includes('Codex')))
  for (const w of [1460, 1180, 950, 720]) {
    await resize(w, w === 720 ? 520 : 840)
    const stats = await page
      .locator('.worker .nameplate')
      .evaluateAll((rows) =>
        rows
          .filter((el) => el.innerText.startsWith('Export crew'))
          .map((el) => [el.innerText, el.clientWidth, el.scrollWidth]),
      )
    assert.equal(stats.length, 2)
    assert.notEqual(stats[0][0], stats[1][0])
    assert.ok(
      stats.every(([, w, t]) => w >= t),
      'both provider names fit on the desks',
    )
    if (w === 1460) await shot('same-name')
  }
  await resize(1340, 820)
  await page.locator('.worker').first().hover()
  const profile = await page.locator('.worker .profile').innerText()
  assert.equal(profile.split('Claude Code').length, 2)
  await page.mouse.move(2, 2)
  await renameSession('Export crew', 'Export lead')
  await renameSession('Export crew', 'CSV writer')
  assert.equal(await page.locator('.channels .rail-identity').count(), 0)
  assert.equal(ops.filter((op) => op === 'confirm').length, approvals)
}
async function directAndDraft() {
  console.log('Drafts, explicit receipts and linked replies')
  const rows = inbox(fixture.me)
  const question = rows.find((q) => q.from === d && q.kind === 'question')
  assert.ok(question)
  await navItem('Search lead')
  await wait('.composer')
  await click('Dismiss request')
  await waitForText('Restore request')
  await click('Restore request')
  await waitForText('Dismiss request')
  await click('Inspect message')
  await shot('details')
  await click('Mark as received', dialog())
  await click('Back', dialog())
  await click('Close', dialog())
  assert.deepEqual(inbox(fixture.me), rows, 'Reading and dismissing never issue receipts')
  await click('Inspect message')
  await click('Mark as received', dialog())
  await approve('Mark as received')
  await waitForText('Receipt recorded')
  await click('Reply')
  await wait('.quoting')
  const reply = 'Yes. Keep the original city name for display.'
  await messageField().fill(reply)
  await go('Office')
  await navItem('Search lead')
  await wait('.quoting')
  assert.equal(await messageField().inputValue(), reply)
  await click('New message')
  await selectByName('Export lead')
  await selectByName('CSV writer')
  await click('Answer separately')
  await dialog().getByLabel('Delivery').selectOption('fyi')
  await dialog().locator('textarea').fill('Would this work on a 40,000-row export?')
  await dialog().locator('.saved-draft').waitFor({ state: 'attached' })
  await page.keyboard.press('Escape')
  await dialog().waitFor({ state: 'hidden' })
  await reopen()
  await go('Messages')
  await page.locator('.draft-list .result').filter({ hasText: '40,000-row' }).click()
  await wait('.recipient-picker')
  assert.equal(
    await dialog().locator('textarea').inputValue(),
    'Would this work on a 40,000-row export?',
  )
  assert.equal(await button('Answer separately', dialog()).getAttribute('aria-pressed'), 'true')
  assert.equal(await dialog().getByLabel('Delivery').inputValue(), 'fyi')
  assert.equal(await dialog().locator('.choice[aria-pressed=true]').count(), 2)
  await click('Discard draft')
  await navItem('Search lead')
  await wait('.quoting')
  assert.equal(await messageField().inputValue(), reply)
  assert.equal(await page.locator('.quoting span').textContent(), question.body)
  await shot('reply')
  await messageField().press('Enter')
  await page.locator('.msg-text').getByText(reply, { exact: true }).waitFor()
  const sent = inbox(d).filter((m) => m.body === reply)
  assert.equal(sent.length, 1)
  assert.equal(sent[0].in_reply_to, question.id)
  const quoted = page.locator('.quote-link').filter({ hasText: question.body })
  await quoted.click()
  await page.locator('[data-highlight=true]').filter({ hasText: question.body }).waitFor()
  assert.equal(await button('Dismiss request').count(), 0)
  await page.getByLabel('Local nickname').fill('Local search')
  await click('Save')
  await waitForText('Local search')
  await reopen()
  await navItem('Local search')
  await wait('.composer')
  assert.equal(await messageField().inputValue(), '')
  await waitForText(reply)
}
async function editRecovery() {
  console.log('Failed draft across navigation, blocked quit and typing during preview')
  const v1 = 'First, keep the order stable.'
  const v2 = 'Second, check the blank row.'
  failDraft = true
  await page.getByLabel('Message type').selectOption('question')
  await messageField().fill(v1)
  await go('Office')
  await waitForText('Got it')
  await click('Got it', dialog())
  await navItem('Local search')
  await waitForText('Retry save')
  assert.equal(await messageField().inputValue(), v1)
  assert.equal(await page.getByText('Draft saved', { exact: true }).count(), 0)
  assert.equal(await page.evaluate(() => window.studioSaveBeforeQuit()), false)
  await click('Got it', dialog())
  failDraft = false
  await click('Retry save')
  await page.locator('.composer .saved-draft').first().waitFor({ state: 'attached' })
  let resolvePreview, notify
  const pending = new Promise((r) => {
    notify = r
  })
  postponePreview = () =>
    new Promise((r) => {
      resolvePreview = r
      notify()
    })
  await click('Review message')
  await pending
  await messageField().fill(v2)
  resolvePreview()
  postponePreview = undefined
  await wait('.review-body')
  assert.equal((await page.locator('.review-body').innerText()).trim(), v1)
  await approve('Send message')
  await page.locator('.composer .saved-draft').first().waitFor({ state: 'attached' })
  assert.equal(await messageField().inputValue(), v2)
  await reopen()
  await navItem('Local search')
  await wait('.composer')
  assert.equal(await messageField().inputValue(), v2)
  assert.equal(inbox(d).filter((m) => m.body === v1).length, 1)
  assert.equal(inbox(d).filter((m) => m.body === v2).length, 0)
  loseConfirmation = true
  await click('Review message')
  await approve('Send message')
  await waitForText('Confirmed after reconnecting')
  assert.equal(await messageField().inputValue(), '')
  assert.equal(inbox(d).filter((m) => m.body === v2).length, 1)
  // Typing on while a message is being sent leaves only the new part in the editor.
  const v3 = 'Third, compare the headers.'
  await messageField().fill(v3)
  await page.locator('.composer .saved-draft').first().waitFor({ state: 'attached' })
  const held = new Promise((r) => {
    notify = r
  })
  postponePreview = () =>
    new Promise((r) => {
      resolvePreview = r
      notify()
    })
  await messageField().press('Enter')
  await held
  await messageField().fill(v3 + ' And the footers?')
  resolvePreview()
  postponePreview = undefined
  await page.locator('.msg-text').getByText(v3, { exact: true }).waitFor()
  await page.locator('.composer .saved-draft').first().waitFor({ state: 'attached' })
  assert.equal(await messageField().inputValue(), 'And the footers?')
  assert.equal(inbox(d).filter((m) => m.body === v3).length, 1)
  await messageField().fill('')
  await go('Office')
}
async function liveUpdates() {
  console.log('Live arrivals, presence loss and workspace identity')
  await go('Office')
  await office()
  const sendFixture = (id, body, from, to, extra = {}) => {
    const dir = inboxDir(to)
    assert.ok(existsSync(join(fixture.project, '.studio-fixture')))
    mkdirSync(dir, { recursive: true })
    const row = {
      id,
      from,
      to,
      ts: new Date(Date.now() + 8000).toISOString(),
      kind: 'message',
      body,
      subject: 'Progress report',
      meta: { urgency: 'fyi' },
      ...extra,
    }
    writeFileSync(join(dir, id + '.partial'), JSON.stringify(row))
    renameSync(join(dir, id + '.partial'), join(dir, id + '.json'))
  }
  const before = ops.filter((o) => o === 'confirm').length
  sendFixture('last-draft-1', 'I added a regression test for quoted cities.', b, a, {
    thread: 'Regression',
  })
  await page.mouse.move(5, 5)
  await wait('.incoming.anchored')
  await shot('arrival')
  await page.locator('.incoming.anchored').click()
  await wait('.msg[data-highlight=true]')
  assert.equal(await messageField().count(), 0, 'An agent-only conversation is read-only')
  await waitForText('I added a regression test for quoted cities.')
  const thread = page.getByLabel('Filter by thread')
  await thread.selectOption({ label: 'Regression (1)' })
  await page.locator('.thread-filter button').waitFor()
  assert.equal(await page.locator('.history .msg').count(), 1)
  await shot('filtered')
  await click('Clear')
  await waitForText('Can we reuse the writer without changing the column order?')
  await page.keyboard.press('Meta+[')
  await page.locator('.thread-filter button').waitFor()
  assert.equal(await page.locator('.history .msg').count(), 1)
  await page.keyboard.press('Meta+]')
  await waitForText('Can we reuse the writer without changing the column order?')
  sendFixture('last-draft-3', 'Confirm the test still passes on this version.', a, b, {
    kind: 'dispatch',
    thread: 'Regression',
    subject: 'Check the latest export',
  })
  await go('Requests')
  await wait('.peer-requests .result')
  assert.equal(await page.locator('.peer-requests .result').count(), 1)
  await shot('delegated')
  await page.locator('.peer-requests .result').first().click()
  await wait('.msg[data-highlight=true]')
  assert.ok(
    (await page.locator('.msg[data-highlight=true]').innerText()).includes('Confirm the test'),
  )
  assert.equal(await messageField().count(), 0)
  await navItem('Export lead')
  await wait('.composer')
  const text = 'I am still writing this reply.'
  await messageField().fill(text)
  await page.locator('.composer .saved-draft').first().waitFor({ state: 'attached' })
  sendFixture('last-draft-2', 'I checked the first 12 items.', a, fixture.me)
  await waitForText('I checked the first 12 items.')
  assert.equal(await messageField().inputValue(), text)
  assert.equal(await messageField().evaluate((el) => document.activeElement === el), true)
  assert.equal(ops.filter((o) => o === 'confirm').length, before)
  const root = join(fixture.project, '.agents', 'mail')
  assert.ok(existsSync(join(fixture.project, '.studio-fixture')))
  renameSync(root, root + '-paused')
  try {
    await page.keyboard.press('Meta+r')
    await wait('.offline')
    await shot('disconnected')
  } finally {
    renameSync(root + '-paused', root)
  }
  await click('Retry')
  await page.locator('.offline').waitFor({ state: 'hidden' })
  assert.equal(await messageField().inputValue(), text)
  await messageField().fill('')
  await go('Office')
}
async function partialSend() {
  console.log('Partial multi-send, shutdown and exact retry')
  const question = 'Do the commas survive a round trip?'
  await click('New message')
  await selectByName('Export lead')
  await selectByName('CSV writer')
  await click('Answer separately')
  await dialog().locator('textarea').fill(question)
  await click('Review message', dialog())
  await wait('.review-body')
  const dir = inboxDir(b)
  assert.ok(
    dir.startsWith(fixture.project + '/') && existsSync(join(fixture.project, '.studio-fixture')),
  )
  renameSync(dir, dir + '-unavailable')
  writeFileSync(dir, 'Synthetic I/O failure')
  try {
    await approve('Send separately')
    await waitForText('Review and retry')
    await waitForText('1 / 2 copies verified')
    await shot('outbox')
    assert.equal(inbox(a).filter((m) => m.body === question).length, 1)
  } finally {
    rmSync(dir)
    renameSync(dir + '-unavailable', dir)
  }
  await reopen()
  await go('Requests')
  await waitForText('Review and retry')
  await click('View saved message')
  assert.equal(await dialog().locator('.review-body').textContent(), question)
  await click('Close', dialog())
  assert.equal(inbox(b).filter((m) => m.body === question).length, 0)
  await click('Review and retry')
  await wait('.review-body')
  await shot('retry')
  await approve('Retry same send')
  await wait('.pending-reply')
  for (const addr of [a, b]) assert.equal(inbox(addr).filter((m) => m.body === question).length, 1)
  assert.equal(inbox(c).filter((m) => m.body === question).length, 0)
}
async function lanesAndRooms() {
  console.log('Work lanes, owner invitation, room and outcome')
  await go('Work lanes')
  await click('New lane')
  await dialog().getByLabel('Lane name').fill('data-parity')
  await click('Review lane')
  await approve('Create lane')
  await waitForText('Invite an owner')
  await click('Invite an owner')
  await dialog().locator('button.person').filter({ hasText: 'Export QA' }).click()
  await approve('Send invitation')
  await go('Work lanes')
  const lane = page.locator('.lane').filter({ hasText: 'data-parity' }).first()
  await lane.getByText('Unassigned').waitFor()
  await click('Open lane', lane)
  await messageField().fill('Compare the imported and original headers.')
  await page.getByLabel('Message type').selectOption('dispatch')
  await click('Review message')
  await approve('Leave in lane')
  await waitForText('Compare the imported and original headers.')
  await shot('lane-discussion')
  await click('New message')
  await selectByName('Local search')
  await selectByName('Export QA')
  await dialog().getByLabel('Room name').fill('Search compatibility')
  await dialog().getByLabel('First reply').selectOption(c)
  await dialog().locator('textarea').fill('Can we test the city export and search together?')
  await click('Review message', dialog())
  await approve('Create room and send')
  await waitForText('Can we test the city export and search together?')
  const opened = inbox(c).find((m) => m.body === 'Can we test the city export and search together?')
  const talk = join(fixture.project, '.agents', 'mail', '.talks', opened.meta.talk + '.json')
  const paused = JSON.parse(readFileSync(talk, 'utf8'))
  paused.until = 1
  writeFileSync(talk, JSON.stringify(paused))
  await page.keyboard.press('Meta+r')
  await waitForText('Agents paused')
  await wait('.composer textarea')
  await click('New message')
  await selectByName('Local search')
  await selectByName('Export QA')
  await dialog()
    .getByText(/already in this room/)
    .waitFor()
  assert.equal(await dialog().getByLabel('Room name').count(), 0)
  await dialog().getByLabel('Ask to reply').selectOption(c)
  await dialog().locator('textarea').fill('Use the open room instead of creating another one.')
  await shot('continue-room')
  await click('Review message', dialog())
  await approve('Send to room')
  await waitForText('Use the open room instead of creating another one.')
  assert.ok(JSON.parse(readFileSync(talk, 'utf8')).until > Date.now() / 1000)
  assert.equal(await page.getByText('Agents paused', { exact: true }).count(), 0)
  assert.equal(
    await page.locator('nav .channels button').filter({ hasText: 'Search compatibility' }).count(),
    1,
  )
  await exerciseRoom(opened.meta.talk)
  await messageField().fill('Please check the import together.')
  await messageField().press('Enter')
  await page
    .locator('.msg-text')
    .getByText('Please check the import together.', { exact: true })
    .waitFor()
  await messageField().fill('Keep this for another conversation.')
  await page.locator('.composer .saved-draft').first().waitFor({ state: 'attached' })
  await click('Record outcome and close')
  await dialog().getByLabel('Outcome').fill('The city should retain its original name.')
  await click('Review outcome')
  await approve('Close and share outcome')
  await waitForText('The city should retain its original name.')
  assert.equal(
    await page.getByLabel('Unsent draft', { exact: true }).inputValue(),
    'Keep this for another conversation.',
  )
  await shot('closed-room')
  await click('Discard draft')
  await page.getByLabel('Unsent draft', { exact: true }).waitFor({ state: 'hidden' })
  assert.equal(await messageField().count(), 0)
}
async function attachmentsCheck() {
  console.log('Local file picker, cancel, draft recovery, review and delivery')
  const count = () => ops.filter((op) => op === 'confirm').length
  const before = count()
  const photo = join(folder, 'Layout proposal.png')
  const film = join(folder, 'Walkthrough · 01.mov')
  const notes = join(folder, 'Long name bonus · ' + 'release-notes-'.repeat(8) + '.md')
  writeFileSync(photo, 'private screenshot')
  writeFileSync(film, 'a'.repeat(2704103))
  writeFileSync(notes, 'sample only')
  await navItem('Local search')
  await wait('.composer')
  await click('Attach files')
  await button('Attach files').waitFor()
  assert.equal(await page.locator('.file-preview').count(), 0)
  chosen = [photo, film, notes]
  await click('Attach files')
  await wait('.composer .file-preview')
  await click('Preview Layout proposal.png')
  await page.locator('.composer .file-preview:not(:disabled)').first().waitFor()
  assert.equal(ops.at(-1) === 'previewFile' || ops.includes('previewFile'), true)
  await click('Remove ' + notes.split('/').pop())
  await page.locator('.composer .saved-draft').first().waitFor({ state: 'attached' })
  await reopen()
  await navItem('Local search')
  await wait('.composer .file-preview')
  assert.equal(await page.locator('.composer .file-preview').count(), 2)
  await resize(720, 520)
  await shot('file-small')
  await resize(1470, 920)
  await messageField().fill('Does the video match the screenshot?')
  await shot('file-draft')
  await messageField().press('Enter')
  await wait('.review-body')
  await shot('file-review')
  assert.equal(await dialog().locator('.file-preview').count(), 2)
  assert.equal(count(), before)
  await click('Back', dialog())
  await dialog().waitFor({ state: 'hidden' })
  await messageField().fill('')
  await click('Review message')
  await wait('.review-body')
  assert.equal((await page.locator('.review-body').innerText()).trim(), '2 attachments')
  await approve('Send message')
  await wait('.msg .file-preview')
  assert.equal(count(), before + 1)
  assert.equal(await page.locator('.composer .file-preview').count(), 0)
  await shot('file-sent')
  const saved = inbox(d).filter((m) => m.refs?.length === 2)
  assert.equal(saved.length, 1)
  assert.equal(readFileSync(saved[0].refs[0], 'utf8'), 'private screenshot')
  assert.ok(!saved[0].body.includes(folder + '/Layout'))
  await go('Office')
  await click('New message')
  await selectByName('Export lead')
  chosen = [photo]
  await click('Attach files', dialog())
  await wait('dialog .file-preview')
  await click('Review message', dialog())
  await wait('.review-body')
  assert.equal(await dialog().locator('.file-preview').count(), 1)
  await click('Back', dialog())
  await click('Discard draft', dialog())
  await dialog().waitFor({ state: 'hidden' })
  assert.equal(count(), before + 1)
}
function sayInRoom(address, sender, other, body, key) {
  const mailRoot = join(fixture.project, '.agents', 'mail')
  execFileSync(
    py,
    [
      '-B',
      '-c',
      `
import sys
from pathlib import Path
sys.path.insert(0, "tests")
from harness import Participant, talks
root, room, sender, target, studio, actor3, body, key = sys.argv[1:]
actor=Participant(Path(root), sender, [studio, target, actor3])
talks.say(actor, room, body, key, target)
`,
      mailRoot,
      address,
      sender,
      d,
      fixture.me,
      other,
      body,
      key,
    ],
    { env: { ...process.env, CROSSMAIL_ROOT: mailRoot } },
  )
}
async function exerciseRoom(address) {
  const field = messageField()
  const height = () => field.evaluate((el) => el.clientHeight)
  const small = await height()
  await field.fill('This message should neatly wrap at the edge of the editor. '.repeat(12))
  assert.ok((await height()) > small, 'grows on wrapped lines')
  await field.fill('row\n'.repeat(100))
  assert.ok(
    await field.evaluate(
      (el) => el.offsetHeight <= innerHeight * 0.25 + 1 && el.scrollHeight > el.clientHeight,
    ),
    'long messages scroll inside a capped editor',
  )
  await field.fill('One')
  assert.equal(await height(), small)
  await field.press('End')
  await field.press('Shift+Enter')
  assert.equal(await field.inputValue(), 'One\n')
  await field.fill('@')
  await page.getByRole('listbox').waitFor()
  assert.equal(await page.locator('.mention-menu [role=option]').count(), 2)
  await field.press('ArrowDown')
  await shot('mention')
  const selected = await page.locator('.mention-menu [aria-selected=true] small').textContent()
  await field.press('Enter')
  assert.ok((await field.inputValue()).startsWith('@'))
  assert.ok(selected.includes((await page.getByLabel('Ask to reply').inputValue()).slice(-6)))
  await field.fill('sales@example.test')
  assert.equal(await page.locator('.mention-menu').count(), 0)
  await field.fill('')
  await go('Office')
  await office()
  sayInRoom(address, c, b, 'We should also test Lima.', 'first-review')
  await wait('.meeting-caption')
  await shot('meeting')
  await page.locator('.meeting-caption').click()
  await waitForText('We should also test Lima.')
  const prior = inbox(b).length
  await click('Invite a session')
  await selectByName('CSV writer')
  await dialog().getByLabel('Introduction').fill('Can you verify the exported files?')
  await shot('add-member')
  await click('Review invitation')
  await wait('.review-body')
  assert.equal(await page.locator('dialog .review-addresses code').count(), 3)
  assert.equal(inbox(b).length, prior)
  await dialog()
    .getByText(/will see the room name above/)
    .waitFor()
  assert.equal(await dialog().locator('.review-room').innerText(), 'Search compatibility')
  await shot('invite-review')
  await approve('Invite to room')
  await waitForText('Invited CSV writer')
  assert.equal(inbox(b).length, prior + 1)
  const added = inbox(b).find((m) => m.body === 'Can you verify the exported files?')
  assert.ok(added)
  assert.equal(added.meta.talk, address)
  const earlier = page.locator('.msg').filter({ hasText: 'We should also test Lima.' })
  await earlier.hover()
  await earlier.getByRole('button', { name: 'Reply to message' }).click()
  await field.fill('Keep the original city name.')
  await field.press('Enter')
  await dialog()
    .getByText(/joined after the original/)
    .waitFor()
  assert.equal(inbox(b).length, prior + 1)
  await shot('new-audience')
  await click('Back', dialog())
  await click('Remove reply')
  await field.fill('')
  sayInRoom(address, b, c, 'The city export is ready.', 'feedback')
  const row = page.locator('.msg').filter({ hasText: 'The city export is ready.' })
  await row.waitFor()
  assert.equal(await button('Dismiss request').count(), 0)
  await wait('.context [data-speaking]')
  await shot('room-arrival')
  await field.fill('My unsent thought.')
  const selectExcerpt = async () => {
    await row.locator('[data-quote-key]').evaluate((el) => {
      const node = document.createTreeWalker(el, NodeFilter.SHOW_TEXT).nextNode()
      const range = document.createRange()
      range.setStart(node, 4)
      range.setEnd(node, 15)
      window.getSelection().removeAllRanges()
      window.getSelection().addRange(range)
    })
    await wait('.quote-selection')
  }
  await selectExcerpt()
  await page.keyboard.press('Escape')
  assert.equal(await button('Quote selection').count(), 0)
  await selectExcerpt()
  await shot('quote-selection')
  await click('Quote selection')
  await page.locator('.reply-target').filter({ hasText: 'To CSV writer' }).waitFor()
  assert.equal(await field.inputValue(), '> city export\n\nMy unsent thought.')
  await shot('quoted')
  await click('Remove reply')
  await field.fill('')
  await row.hover()
  await row.getByRole('button', { name: 'Reply to message' }).click()
  await page.locator('.reply-target').filter({ hasText: 'To CSV writer' }).waitFor()
  await field.fill('Thanks, use the same column order.')
  await shot('room-reply')
  await field.press('Enter')
  await page.locator('.quote-link').filter({ hasText: 'The city export is ready.' }).waitFor()
  const reply = inbox(b).find((m) => m.body === 'Thanks, use the same column order.')
  assert.equal(
    reply.in_reply_to,
    inbox(fixture.me).find((m) => m.body === 'The city export is ready.').id,
  )
  await click('Settings')
  await click('Messages', dialog())
  await dialog().getByRole('switch', { name: 'Enter to send' }).click()
  await click('Close settings')
  await field.fill('First line')
  await field.press('End')
  await field.press('Enter')
  assert.equal(await field.inputValue(), 'First line\n')
  await field.press('Shift+Enter')
  await page.locator('.msg-text').getByText('First line', { exact: true }).waitFor()
  await click('Settings')
  await click('Messages', dialog())
  await dialog().getByRole('switch', { name: 'Enter to send' }).click()
  await click('Close settings')
}

async function checkReadingPosition() {
  const history = page.locator('.history')
  const note = history.locator('.msg').filter({ hasText: 'Historical message 45' }).first()
  await note.evaluate((el) => el.scrollIntoView({ block: 'center' }))
  const firstVisible = () =>
    history.evaluate((el) => {
      const top = el.getBoundingClientRect().top
      const msg = Array.from(el.querySelectorAll('.msg')).find(
        (x) => x.getBoundingClientRect().bottom > top,
      )
      return [
        msg.querySelector('.msg-text').textContent,
        Math.round(msg.getBoundingClientRect().top - top),
      ]
    })
  const resizeText = async (name) => {
    await page.keyboard.press('Meta+,')
    await dialog().getByRole('radio', { name, exact: true }).check()
    await page.keyboard.press('Escape')
    await dialog().waitFor({ state: 'hidden' })
  }
  const before = await firstVisible()
  await resizeText('Larger')
  const after = await firstVisible()
  assert.equal(after[0], before[0], 'Resizing should keep the current message in view')
  assert.ok(
    Math.abs(after[1] - before[1]) <= 2,
    'Resizing should preserve the offset of the visible message',
  )
  await resizeText('Default')
  await history.evaluate((el) => (el.scrollTop = el.scrollHeight))
  await resizeText('Larger')
  assert.ok(
    await history.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight < 2),
    'Keep latest visible at the bottom',
  )
  await resizeText('Default')
}

async function historyCheck() {
  console.log('Search hit, full text, bidirectional history and quiet reading')
  await resize(1330, 810)
  assert.ok(existsSync(join(fixture.project, '.studio-fixture')))
  const dir = inboxDir(fixture.me)
  function publish(i) {
    const id = 'past-' + i
    const row = {
      id,
      from: c,
      to: fixture.me,
      kind: 'message',
      ts: new Date(Date.now() - 920000 + i * 9500).toISOString(),
      body:
        i === 17
          ? 'Long body. ' + 'A line about this task. '.repeat(2800) + 'Unique token: café'
          : 'Historical message ' + i,
      subject: 'Progress ' + i,
      meta: { urgency: 'fyi' },
    }
    writeFileSync(join(dir, id + '.json'), JSON.stringify(row))
  }
  for (let i = 0; i < 90; i++) publish(i)
  await reopen()
  await go('Messages')
  await page.getByLabel('Search messages').fill('Unique token: café')
  await page.locator('.search-results .result').first().click()
  await wait('.msg[data-highlight=true]')
  await click('Read full message')
  await waitForText('Part 1 of 2')
  await click('Next part')
  await waitForText('Part 2 of 2')
  assert.ok((await dialog().locator('.reading-pane').innerText()).endsWith('Unique token: café'))
  await click('Previous part')
  await waitForText('Part 1 of 2')
  await click('Close', dialog())
  await click('Load later messages')
  await waitForText('Historical message 89')
  await page.keyboard.press('Meta+[')
  await wait('.search-results .result')
  assert.equal(await page.getByLabel('Search messages').inputValue(), 'Unique token: café')
  await page.keyboard.press('Meta+]')
  await wait('.msg[data-highlight=true]')
  await click('Jump to latest')
  await waitForText('Load earlier messages')
  await click('Load earlier messages')
  await waitForText('Historical message 0')
  await checkReadingPosition()
  await page.locator('.history').evaluate((el) => (el.scrollTop = 0))
  await page.waitForFunction(() => document.querySelector('.history').scrollTop < 5)
  publish(111)
  await page.keyboard.press('Meta+r')
  await waitForText('Jump to latest')
  await waitForText('Historical message 0')
  await click('Jump to latest')
  await waitForText('Historical message 111')
  await page.keyboard.press('Meta+f')
  await page.getByLabel('Search messages').fill('Historical message 89')
  await page.locator('.search-results .result').first().click()
  await wait('.msg[data-highlight=true]')
  await page.locator('.history').evaluate((el) => {
    el.scrollTop = el.scrollHeight
  })
  publish(112)
  await page.keyboard.press('Meta+r')
  await waitForText('Historical message 112')
}
async function searchAndSize() {
  console.log('Search, accessibility and window sizes')
  await go('Messages')
  await page.getByLabel('Search messages').fill('München')
  await page.locator('.search-results .result').first().click()
  await wait('.msg[data-highlight=true]')
  await go('Messages')
  await page.getByLabel('Search messages').fill('missing-needle-123456')
  await waitForText('No matching messages in the current workspace.')
  for (const [w, h] of [
    [1024, 720],
    [820, 650],
    [720, 520],
  ]) {
    await resize(w, h)
    await shot('search-' + w)
    await click('New message')
    await selectByName('Local search')
    await selectByName('Export QA')
    await shot('compose-' + w)
    await page.keyboard.press('Escape')
    await dialog().waitFor({ state: 'hidden' })
  }
}

// Simulate upgrades and a full disk in a separate browser context. No project
// is open, so the quit check must work even without a draft or a helper.
async function checkPreferenceRecovery() {
  const upgrade = await browser.newPage()
  try {
    await upgrade.addInitScript(() => {
      localStorage.setItem('crossmail.studio.theme', 'sage')
      window.webkit = {
        messageHandlers: {
          openSettings: { postMessage: async () => true },
          preferenceStore: {
            postMessage: async (value) => {
              if (value === 'read') return null
              if (value.theme === 'silver') throw Error('Disk full')
              window.stored = value
              return true
            },
          },
          studio: { postMessage: async () => ({ ok: true, result: null }) },
        },
      }
    })
    await upgrade.goto(hostURL)
    await upgrade.waitForFunction(() => !!window.studioSaveBeforeQuit)
    const migrated = await upgrade.evaluate(() => window.stored)
    assert.deepEqual(migrated, {
      theme: 'sage',
      size: 'default',
      enterSends: true,
      reviewAll: false,
      quietDelivery: false,
      reduceMotion: false,
    })
    const result = await upgrade.evaluate(async () => {
      void window.studioPreferences({ ...window.stored, theme: 'silver' })
      const blocked = !(await window.studioSaveBeforeQuit())
      const temporary = (await window.studioPreferences(null)).temporary
      void window.studioPreferences({ ...window.stored, reviewAll: true })
      const saved = await window.studioSaveBeforeQuit()
      return [blocked, temporary, saved, window.stored.reviewAll]
    })
    assert.deepEqual(result, [true, true, true, true])
    console.log('Preference migration, failed save, quit and retry passed')
  } finally {
    await upgrade.close()
  }
}

try {
  await checkPreferenceRecovery()
  await page.goto(hostURL)
  await wait('.welcome')
  await shot('welcome')
  offerProject = true
  await page.reload()
  await wait('.project-hint')
  await resize(720, 520)
  await shot('return-720')
  const gear = await button('Settings').boundingBox()
  assert.ok(
    gear && gear.y >= 6 && gear.x + gear.width <= 714,
    'Settings fits the smallest Mac window',
  )
  const beforeSettings = ops.length
  await click('Settings')
  await wait('dialog[open] .settings-pane')
  await shot('settings-720')
  assert.ok(
    await dialog().evaluate((el) => el.scrollHeight <= el.clientHeight + 1),
    'Settings fits without scrolling at 720 × 520',
  )
  await click('Close settings')
  await dialog().waitFor({ state: 'hidden' })
  assert.equal(ops.length, beforeSettings, 'No mailbox calls from the Settings UI')
  assert.equal(
    await page.locator('.landing').evaluate((el) => el.scrollHeight > el.clientHeight + 1),
    false,
  )
  assert.ok(
    await button('Open Lighthouse').evaluate(
      (el) => el.getBoundingClientRect().bottom <= innerHeight,
    ),
  )
  await resize(1400, 900)
  await shot('return')
  await click('Open Lighthouse')
  await wait('.setup-inner')
  await shot('setup')
  await click('Find sessions on this Mac')
  await wait('dialog .source-options')
  await page.getByRole('switch', { name: 'Use local session names' }).click()
  await wait('.source-path')
  await shot('sources')
  await click('Done')
  await page.getByLabel('Find sessions or lanes').fill('release design')
  assert.equal(await page.locator('.session-picker .choice').count(), 1)
  await page.getByLabel('Find sessions or lanes').clear()
  await shot('grouped')
  await click('Sources')
  await page.getByRole('switch', { name: 'Use local session names' }).click()
  await page.locator('.source-path').waitFor({ state: 'detached' })
  await click('Done')
  await click('Open office')
  await office()
  await shot('office')
  await page.locator('.worker').first().hover()
  await shot('hover')
  await page.mouse.move(10, 10)
  assert.equal(await button('Replay meeting').count(), 0)
  await page.locator('.team-row').first().click()
  await wait('.msg')
  await shot('observing')
  await go('Messages')
  await shot('messages')
  await page.locator('.batch-item').first().click()
  await wait('.response-grid')
  await page.locator('.response input').first().check()
  await page.locator('.response input').last().check()
  await page.getByLabel('Room name').fill('CSV export review')
  await page.getByLabel('First reply').selectOption(c)
  assert.equal(
    await page.locator('.response-text .markdown strong').first().innerText(),
    'Keep the column order.',
  )
  await shot('comparison')
  await click('Open direct conversation with Export lead')
  await wait('.msg[data-highlight=true]')
  await click('Back to compare replies')
  await wait('.response-grid')
  assert.equal(await page.getByLabel('Room name').inputValue(), 'CSV export review')
  assert.equal(await page.getByLabel('First reply').inputValue(), c)
  assert.equal(await page.locator('.response input:checked').count(), 2)
  await page.keyboard.press('Meta+]')
  await wait('.msg[data-highlight=true]')
  await page.keyboard.press('Meta+[')
  await wait('.response-grid')
  assert.equal(await page.locator('.response input:checked').count(), 2)
  await click('Bring to table')
  await wait('.review-body')
  await shot('approval')
  assert.equal(await page.locator('.review-body .markdown code').first().innerText(), 'Lima, Peru')
  const quote = await page.locator('.review-body').innerText()
  assert(!quote.includes('Use the CSV writer for every row'))
  assert(quote.includes('Keep the column order'))
  assert.equal(await page.locator('dialog .review-addresses>div').count(), 3)
  await click('Edit selection', dialog())
  await click('Bring to table')
  await click('Create room and share', dialog())
  await wait('.composer')
  await wait('.history .msg')
  await wait('.shared-replies')
  assert.equal(await page.locator('.shared-replies section').count(), 2)
  await waitForText('Asked Export QA')
  assert.equal(
    await page.locator('.shared-replies .markdown strong').first().innerText(),
    'Keep the column order.',
  )
  await click('Show exact text')
  assert.ok(
    (await page.locator('.shared-replies').innerText()).includes('**Keep the column order.**'),
  )
  assert.ok((await page.locator('.shared-replies').innerText()).includes(a))
  await click('Show formatted replies')
  await shot('room')
  await go('Work lanes')
  await shot('lanes')
  await go('Requests')
  await shot('requests')
  await page.locator('.queue-list .result').first().click()
  await wait('.composer')
  await shot('direct')
  await go('Office')
  await click('New message')
  await page.locator('.recipient-picker .choice').nth(0).click()
  await page.locator('.recipient-picker .choice').nth(1).click()
  await click('Answer separately')
  await page.locator('.modal textarea').fill('What is the fastest way to verify this?')
  await shot('new-message')
  await click('Review message')
  await click('Send separately', dialog())
  await wait('.response-grid')
  assert.equal(await page.locator('.pending-reply').count(), 2)
  await go('Office')
  for (const [w, h] of [
    [1280, 800],
    [1024, 700],
    [820, 660],
    [390, 844],
  ]) {
    await resize(w, h)
    await shot('office-' + w)
  }
  await resize(1340, 820)
  if (!process.env.QUICK) await extended()
  assert.deepEqual(failures, [])
  console.log(
    'Desktop checks passed',
    ops.length,
    'requests',
    ops.filter((a) => a === 'confirm').length,
    'confirmed test operations.',
  )
} catch (e) {
  console.log('Problems:', failures, e.message.slice(0, 480))
  console.log('Last operations:', ops.slice(-10))
  await page.screenshot({ path: join(out, 'failure.png') })
  throw e
} finally {
  // Close the fixture page before its bridge so unload can still flush.
  // A background Chromium shutdown must never hold the temporary mailbox open.
  try {
    if (!page.isClosed()) await page.close()
  } finally {
    await stop()
    rmSync(folder, { recursive: true, force: true })
    await browser.close()
  }
  console.log('Temporary mailbox, bridge and browser closed.')
}

// Exercise a real snapshot change between showing the error and selecting Retry.
// Hold the original button across the update. A re-mounted replacement can move
// under a pointer or drop keyboard focus, even if it has the same accessible name.
async function resolveAfterRefresh(op, label) {
  const recovery = button(label)
  await recovery.waitFor()
  await recovery.focus()
  const oldButton = await recovery.elementHandle()
  const previous = ops.length
  failNext = ''
  await page.keyboard.press('Meta+r')
  await page.locator('button[title^="Last checked "]:enabled').waitFor()
  await page.evaluate(
    () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
  )
  assert.ok(ops.slice(previous).includes('refresh'), 'issued an intervening refresh')
  assert.equal(
    ops.slice(previous).includes(op),
    false,
    'background update must preserve an active error',
  )
  assert.equal(
    await oldButton.evaluate((el) => el.isConnected && el === document.activeElement),
    true,
  )
  await recovery.click()
}
async function manySessions() {
  console.log('Quick navigation, unique identities at capacity and safe recovery')
  assert.ok(existsSync(join(fixture.project, '.studio-fixture')))
  const additions = Array.from(
    { length: 36 },
    (_, i) => 'cc:00000000-0000-4000-8000-' + (i + 1).toString(16).padStart(6, '0') + 'bcf123',
  )
  for (const id of additions) mkdirSync(inboxDir(id), { recursive: true })
  const approved = ops.filter((op) => op === 'confirm').length
  await page.keyboard.press('Meta+o')
  await wait('.session-picker')
  const query = page.getByLabel('Find sessions or lanes')
  await query.fill('00000000-0000-4000-8000')
  const choices = page.locator('.session-picker .choice')
  assert.equal(await choices.count(), 36)
  for (let i = 0; i < 36; i++) await choices.nth(i).click()
  await waitForText('Choose up to 40 sessions.')
  assert.equal(await page.locator('.session-picker .choice[aria-pressed=true]').count(), 35)
  await click('Open office')
  await office()
  for (let i = 1; i < 8; i++) await click('Next desks')
  assert.equal(await button('Next desks').isDisabled(), true)
  const labels = await page
    .locator('.worker')
    .evaluateAll((rows) => rows.map((el) => el.getAttribute('aria-label')))
  assert.equal(new Set(labels).size, 5)
  await shot('forty')
  await click('Previous desks')
  // Caps Lock produces an uppercase key without Shift.
  await page.evaluate(() =>
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'K', metaKey: true })),
  )
  const quick = page.getByRole('combobox', { name: 'Find a conversation' })
  await quick.fill('export')
  await page.keyboard.press('ArrowDown')
  assert.equal(await quick.getAttribute('aria-activedescendant'), 'jump-1')
  await shot('jump')
  await page.keyboard.press('ArrowUp')
  await quick.fill(additions[21])
  await page.keyboard.press('Enter')
  await wait('.session-card')
  await waitForText(additions[21])
  await messageField().fill('Check the destination before the first send.')
  await messageField().press('Enter')
  await wait('.review-body')
  assert.equal(await dialog().locator('.review-addresses code').innerText(), additions[21])
  assert.equal(inbox(additions[21]).length, 0)
  await shot('first-contact')
  await click('Back', dialog())
  await page.getByLabel('Message type').selectOption('question')
  await messageField().fill('Double-check the destination')
  await page.locator('.composer .saved-draft').first().waitFor({ state: 'attached' })
  await click('Review message')
  await wait('.review-body')
  assert.equal(await dialog().locator('.review-addresses code').innerText(), additions[21])
  await page.keyboard.press('Meta+k')
  assert.equal(await quick.count(), 0)
  await page.keyboard.press('Escape')
  await dialog().waitFor({ state: 'hidden' })
  await click('Jump to')
  await quick.fill('Local search')
  failNext = 'detail'
  await page.keyboard.press('Enter')
  await resolveAfterRefresh('detail', 'Reload conversation')
  await wait('.msg')
  await click('Jump to')
  await quick.fill('Unique token: café')
  failNext = 'search'
  await page.keyboard.press('Enter')
  await resolveAfterRefresh('search', 'Search again')
  await wait('.search-results .result')
  assert.equal(await page.getByLabel('Search messages').inputValue(), 'Unique token: café')
  await go('Messages')
  failNext = 'compare'
  await page.locator('.batch-item').first().click()
  await resolveAfterRefresh('compare', 'Reload comparison')
  await wait('.response-grid')
  await page.keyboard.press('Meta+o')
  await wait('.session-picker')
  await click('Clear selection')
  await click('Open office')
  await office()
  assert.equal(await page.locator('.worker').count(), 0)
  await shot('only-lanes')
  await page.keyboard.press('Meta+o')
  await query.fill(a)
  await choices.first().click()
  await click('Open office')
  await office()
  await page.locator('.worker').click()
  await wait('.composer')
  const root = join(fixture.project, '.agents', 'mail')
  renameSync(root, root + '-paused')
  try {
    await page.keyboard.press('Meta+r')
    await wait('.offline')
    await resize(720, 520)
    assert.equal(await dialog().count(), 0)
    await click('Toggle details')
    await wait('.modal .session-card')
    await page.keyboard.press('Escape')
    await dialog().waitFor({ state: 'hidden' })
    await shot('disconnected-720')
    await click('Change project', page.locator('.offline'))
    await wait('.welcome')
  } finally {
    renameSync(root + '-paused', root)
  }
  await click('Choose project')
  await wait('.session-picker')
  await click('Open office')
  await office()
  assert.equal(await page.locator('.worker').count(), 1)
  assert.equal(ops.filter((op) => op === 'confirm').length, approved)
}

async function markdownCheck() {
  console.log('Markdown, original text, quotes, code, tables, long messages and inert references')
  assert.ok(existsSync(join(fixture.project, '.studio-fixture')))
  const from = fixture.addresses.at(-1)
  const sample = [
    '### UI stack',
    'We agreed on **React + TypeScript + Vite** and `Tauri 2`. The demo still runs *offline*.',
    '',
    '- [x] Keep `sessions` and `messages` in the same snapshot.',
    '- [ ] Compare all three implementations.',
    '  - Include the ~~old~~ revised navigation.',
    '',
    '| Runtime | Source | Reads |',
    '| :--- | :--- | ---: |',
    '| Desktop | Local mailbox | 12 |',
    '| Browser | Sample data | 0 |',
    '',
    '> Ningún dato sale de la Mac. **Listo para revisión.**',
    '',
    '```typescript',
    'const threads = snapshot.messages.filter(m => m.room === room.id)',
    '```',
  ].join('\n')
  const cases = [
    ['markup-source', 'First review', sample],
    [
      'literal',
      'Input formats',
      [
        '1. First line  ',
        '   second line',
        '2. [Project file](src/main_file.tsx) &amp; [reference](https://example.invalid/item?q=25)',
        '',
        '![diagram](https://example.invalid/diagram.png)',
        '',
        '<div class="note">literal markup</div>',
        '',
        '`<b>unchanged</b>` and **café ☕️ · 한국어**',
        '',
        'file_name_v2.ts and escaped \\*stars\\*',
        '',
        'المزيد من التفاصيل',
      ].join('\n'),
    ],
    [
      'terminal',
      'Terminal output',
      '**Metrics**\n┌───────────────┐\n│ pages    24   │\n└───────────────┘\nCompleted in `4s`.',
    ],
    ['json', 'Payload', '{\n  "text": "**literal**",\n  "items": [1, 2]\n}'],
    [
      'status',
      'Checks',
      '[CI]: pending\n\n**Running** all tests. See [report][ref]\n\n[ref]: https://example.invalid/report',
    ],
    ['patch', 'Change', 'diff --git a/app b/app\n--- a/app\n+++ b/app\n@@ -1 +1 @@\n-**a**\n+`b`'],
    [
      'narrow',
      'Wide report',
      [
        '### Results',
        'path/' + 'token'.repeat(70),
        '',
        '| Name | Path | Shape | Size | Rank | Status | Mode | Type | Stage |',
        '| --- | --- | --- | --- | --- | --- | --- | --- | --- |',
        '| A | B | C | D | E | F | G | H | I |',
        '',
        '```sh',
        'echo ' + 'abc'.repeat(150),
        '```',
      ].join('\n'),
    ],
    [
      'long',
      'Long report',
      '## Summary\n\n**Results**\n\n' + 'A line of the report.\n'.repeat(75) + 'Final **decision**',
    ],
    ['dense', 'Dense output', 'x|'.repeat(3600)],
  ]
  for (const [i, [id, subject, body]] of cases.entries()) {
    writeFileSync(
      join(inboxDir(fixture.me), id + '.json'),
      JSON.stringify({
        id,
        subject,
        body,
        from,
        to: fixture.me,
        kind: 'message',
        ts: new Date(Date.now() - i * 3000).toISOString(),
        meta: { urgency: 'fyi' },
      }),
    )
  }
  const existing = inbox(fixture.me)
  const before = ops.filter((o) => o === 'confirm' || o === 'preview').length
  await reopen()
  await resize(1450, 900)
  await go('Messages')
  const result = page.locator('.result').filter({ hasText: 'UI stack' }).first()
  await result.waitFor()
  assert.ok(!(await result.innerText()).includes('**React'))
  await result.click()
  const row = (name) =>
    page.locator('.history .msg').filter({ has: page.getByText(name, { exact: true }) })
  const sampleRow = row('First review')
  const content = sampleRow.locator('.markdown')
  await content.locator('strong').first().waitFor()
  assert.equal(await content.locator('strong').first().innerText(), 'React + TypeScript + Vite')
  assert.equal(await content.locator('h3').innerText(), 'UI stack')
  assert.equal(await content.locator('p code').first().innerText(), 'Tauri 2')
  assert.equal(await content.locator('em').innerText(), 'offline')
  assert.equal(await content.locator('del').innerText(), 'old')
  assert.equal(await content.locator('li li').count(), 1)
  assert.equal(await content.locator('.md-check').count(), 2)
  assert.equal(await content.locator('tbody tr').count(), 2)
  assert.equal(
    await content
      .locator('th')
      .last()
      .evaluate((el) => getComputedStyle(el).textAlign),
    'right',
  )
  assert.equal(await content.locator('blockquote strong').innerText(), 'Listo para revisión.')
  assert.equal(await content.locator('pre code').innerText(), sample.split('\n').at(-2))
  await sampleRow.evaluate((el) => el.scrollIntoView({ block: 'center' }))
  await page.mouse.move(8, 8)
  await shot('markdown')
  // Substitute a local buffer. Never replace the user's clipboard during a check.
  await page.evaluate(
    () =>
      Object.defineProperty(navigator, 'clipboard', {
        configurable: true,
        value: {
          writeText: async (text) => {
            window.lastCopy = text
          },
        },
      }) && true,
  )
  await click('Copy code', sampleRow)
  assert.equal(await page.evaluate(() => window.lastCopy), sample.split('\n').at(-2))
  await click('Copy original message', sampleRow)
  assert.equal(await page.evaluate(() => window.lastCopy), sample)
  await click('Show original text', sampleRow)
  assert.equal(await sampleRow.locator('.md-literal').textContent(), sample)
  await shot('original')
  await click('Show formatted message', sampleRow)
  await content.locator('strong').first().waitFor()
  const other = row('Input formats').locator('.markdown')
  assert.equal(await other.locator('a, img, iframe, script, style, input, .note').count(), 0)
  assert.equal(await other.locator('ol li').count(), 2)
  assert.ok((await other.textContent()).includes('<div class="note">literal markup</div>'))
  assert.ok((await other.textContent()).includes('file_name_v2.ts and escaped *stars*'))
  assert.ok((await other.textContent()).includes('<b>unchanged</b>'))
  assert.ok(!(await other.textContent()).includes('&amp;'))
  assert.equal(await other.locator('.md-destination').count(), 3)
  assert.equal(
    await other
      .locator('p')
      .last()
      .evaluate((el) => getComputedStyle(el).direction),
    'rtl',
  )
  assert.match(await row('Checks').innerText(), /\[CI\]: pending/)
  assert.equal(await row('Checks').locator('.md-reference').count(), 1)
  for (const [, title, body] of cases.filter(([id]) => id === 'json' || id === 'patch')) {
    assert.equal(await row(title).locator('pre code').textContent(), body)
  }
  assert.equal(await row('Dense output').locator('.md-literal').count(), 1)
  const terminal = row('Terminal output')
  assert.equal(await terminal.locator('strong').innerText(), 'Metrics')
  assert.ok((await terminal.locator('pre code').textContent()).includes('pages    24'))
  assert.equal(await terminal.locator('p code').innerText(), '4s')
  const long = row('Long report')
  assert.equal(await long.locator('.folded button').count(), 0)
  await click('Show more', long)
  assert.equal(await long.locator('strong').last().innerText(), 'decision')
  await click('Show less', long)
  await click('Show original text', long)
  assert.equal(await long.locator('.md-literal').textContent(), cases.at(-2)[2])
  await click('Show formatted message', long)
  const wide = row('Wide report')
  await resize(720, 560)
  await page.keyboard.press('Meta+,')
  await dialog().getByRole('radio', { name: 'Larger', exact: true }).check()
  await page.keyboard.press('Escape')
  await dialog().waitFor({ state: 'hidden' })
  await wide.locator('table').evaluate((el) => el.scrollIntoView({ block: 'center' }))
  for (const area of ['pre', '.md-table']) {
    assert.ok(
      await wide
        .locator(area)
        .evaluate(
          (el) => el.scrollWidth > el.clientWidth && getComputedStyle(el).overflowX === 'auto',
        ),
      area,
    )
  }
  await click('Wrap lines', wide)
  assert.ok(await wide.locator('pre').evaluate((el) => el.scrollWidth <= el.clientWidth + 1))
  await shot('markdown-narrow')
  await click('Wrap lines', wide)
  await page.evaluate(() => {
    document.execCommand = () => false
    navigator.clipboard.writeText = async () => {
      throw new Error('Clipboard unavailable')
    }
  })
  await click('Copy code', wide)
  await wide.locator('.md-failure').waitFor()
  assert.equal(await page.locator('.md-copy-buffer').count(), 0)
  await page.evaluate(() => {
    document.execCommand = (op) => {
      if (op !== 'copy') return false
      window.lastCopy = document.activeElement.value
      return true
    }
  })
  await click('Copy code', wide)
  assert.equal(await page.evaluate(() => window.lastCopy), cases.at(-3)[2].split('\n').at(-2))
  assert.equal(await page.locator('.md-copy-buffer').count(), 0)
  assert.equal(await wide.locator('pre code').textContent(), cases.at(-3)[2].split('\n').at(-2))
  await page.keyboard.press('Meta+,')
  await dialog().getByRole('radio', { name: 'Default', exact: true }).check()
  await page.keyboard.press('Escape')
  await dialog().waitFor({ state: 'hidden' })
  await resize(1330, 810)
  assert.deepEqual(
    inbox(fixture.me),
    existing,
    'Reading, viewing source and copying never write a receipt',
  )
  assert.equal(ops.filter((o) => o === 'confirm' || o === 'preview').length, before)
}
