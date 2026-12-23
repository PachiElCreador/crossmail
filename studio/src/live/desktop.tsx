import { createRoot } from 'react-dom/client'
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ArrowUpRight,
  Bell,
  ChevronRight,
  CircleAlert,
  Columns3,
  FolderCog,
  Hash,
  LampDesk,
  Layers3,
  Mail,
  Menu,
  MessageSquare,
  MessagesSquare,
  RefreshCw,
  Search,
  SquarePen,
  X,
} from 'lucide-react'
import { StudioMark } from '../Theme'
import { SettingsButton, SettingsWindow, StudioFrame } from '../Settings'
import { flushPreferences, loadPreferences } from '../preferences'
import {
  call,
  direct,
  explain,
  plural,
  railLabel,
  title,
  when,
  type Actions,
  type Catalog,
  type Envelope,
  type Restore,
  type Route,
  type Remember,
  type Snapshot,
  type Suggestion,
  type Spec,
} from './api'
import { Confirm, NewMessage } from './Compose'
import { Office } from './Office'
import { Attention, Comparison, Lanes, Messages } from './Lists'
import { Setup, Welcome } from './Workspace'
import { Thread } from './Thread'
import { Jump } from './Jump'
import { beginWorkspace, flushDrafts, recoverDrafts, useDraftFlags } from './drafts'
import { Face, Modal } from './Shared'
import '../base.css'
import '../studio.css'
import '../overview.css'
import '../comparison.css'
import './live.css'

type Preview = { record: Envelope; success?: () => void }
const headlines = {
  office: 'Office',
  messages: 'Messages',
  lanes: 'Work lanes',
  room: 'Messages',
  compare: 'Compare replies',
  settings: 'Workspace',
  attention: 'Requests',
  outbox: 'Outbox',
}

// Keep browser-like navigation entirely in window memory, separate from drafts.
// Never carry conversation state across a workspace change.
type Trail = { previous: Route[]; current: Route; next: Route[] }
const start: Trail = { previous: [], current: { page: 'office' }, next: [] }
function Desktop() {
  const [s, set] = useState<Snapshot>()
  const draftFlags = useDraftFlags(s)
  const [picker, show] = useState<Catalog>()
  const [suggestion, suggest] = useState<Suggestion>()
  const [trail, navigate] = useState<Trail>(start)
  const route = trail.current
  const remember: Remember = (change) =>
    navigate((t) => (t.current === route ? { ...t, current: { ...t.current, ...change } } : t))
  const [projectBusy, loading] = useState(true)
  const [projectError, problem] = useState('')
  const [fault, report] = useState('')
  const [stale, offline] = useState('')
  const [menu, open] = useState(false)
  const [jumping, jump] = useState(false)
  const [panel, details] = useState(true)
  const [composeTo, compose] = useState<string[]>()
  const [preview, prepare] = useState<Preview>()
  const [sending, submitting] = useState(false)
  const [toast, announce] = useState('')
  const [syncing, spin] = useState(false)
  const latest = useRef(s)
  const revision = useRef(0)
  const lock = useRef(false)
  const refreshLock = useRef(false)
  const lastCheck = useRef(Date.now())

  function update(value: Snapshot) {
    latest.current = value
    lastCheck.current = Date.now()
    revision.current++
    set(value)
    offline('')
  }
  function enter(value: Snapshot) {
    beginWorkspace()
    suggest(undefined)
    update(value)
    show(undefined)
    navigate(start)
    open(false)
    compose(undefined)
    prepare(undefined)
    report('')
    announce('')
    problem('')
  }
  useEffect(() => {
    const host = window as Window & { studioSaveBeforeQuit?: () => Promise<boolean> }
    host.studioSaveBeforeQuit = async () => {
      const saved = latest.current ? await flushDrafts(latest.current, report) : true
      return (await flushPreferences()) && saved
    }
    return () => {
      delete host.studioSaveBeforeQuit
    }
  }, [])
  async function reconnect() {
    if (!s || projectBusy || lock.current) return
    loading(true)
    revision.current++
    try {
      const restored = await call<Restore | Suggestion>('restore')
      if (!restored) throw new Error('The saved project could not be opened. Check your drive.')
      if ('suggested' in restored)
        throw new Error('Choose your project in Workspace before reconnecting.')
      recoverDrafts(s, restored.snapshot, report)
      prepare(undefined)
      update(restored.snapshot)
      announce('Reconnected to your workspace')
    } catch (e) {
      offline(explain(e))
    } finally {
      loading(false)
    }
  }
  async function restore() {
    loading(true)
    problem('')
    report('')
    offline('')
    revision.current++
    latest.current = undefined
    navigate(start)
    show(undefined)
    set(undefined)
    compose(undefined)
    prepare(undefined)
    try {
      const existing = await call<Restore | Suggestion>('restore')
      if (existing && 'suggested' in existing) suggest(existing)
      else if (existing) enter(existing.snapshot)
    } catch (e) {
      problem(explain(e))
    } finally {
      loading(false)
    }
  }
  useEffect(() => {
    void restore()
  }, [])
  async function choose(mailbox: boolean) {
    if (projectBusy) return
    loading(true)
    problem('')
    revision.current++
    try {
      const c = await call<Catalog | null>('choose', { mailbox })
      if (c) {
        show(c)
        latest.current = undefined
        set(undefined)
      }
    } catch (e) {
      problem(explain(e))
    } finally {
      loading(false)
    }
  }
  async function setup() {
    if (!s || projectBusy || lock.current) return
    open(false)
    loading(true)
    problem('')
    try {
      if (!(await flushDrafts(s, report))) return
      if (stale) {
        // No valid catalog is available if the drive was unplugged. Leave only
        // after all edits were saved. Never invalidate drafts in another scope.
        revision.current++
        latest.current = undefined
        set(undefined)
        offline('')
        suggest(undefined)
        announce('')
        compose(undefined)
        prepare(undefined)
        return
      }
      const c = await call<Catalog>('catalog', {}, s.scope)
      if (c.scope === latest.current?.scope && (await flushDrafts(s, report))) show(c)
    } catch (e) {
      report(explain(e))
    } finally {
      loading(false)
    }
  }
  const refresh = useCallback(async (force = false) => {
    const prev = latest.current
    if (!prev || refreshLock.current || lock.current || (!force && document.hidden)) return
    refreshLock.current = true
    const n = revision.current
    if (force) spin(true)
    try {
      const value = await call<Snapshot | null>(
        'refresh',
        { force, version: prev.version },
        prev.scope,
      )
      if (revision.current !== n || latest.current?.scope !== prev.scope) return
      lastCheck.current = Date.now()
      if (value) update(value)
      else offline('')
    } catch (err) {
      if (n === revision.current) offline(explain(err))
    } finally {
      refreshLock.current = false
      spin(false)
    }
  }, [])
  useEffect(() => {
    if (!s || picker || projectBusy || stale) return
    let timer = 0
    const onFocus = () => {
      if (!document.hidden) void refresh()
    }
    const poll = () => {
      if (!document.hidden) void refresh()
      timer = window.setTimeout(poll, document.hasFocus() ? 2200 : 8500)
    }
    timer = window.setTimeout(poll, 2300)
    window.addEventListener('focus', onFocus)
    document.addEventListener('visibilitychange', onFocus)
    return () => {
      clearTimeout(timer)
      window.removeEventListener('focus', onFocus)
      document.removeEventListener('visibilitychange', onFocus)
    }
  }, [s?.scope, picker, projectBusy, stale, refresh])
  useEffect(() => {
    if (!toast) return
    const timer = window.setTimeout(() => announce(''), 4600)
    return () => clearTimeout(timer)
  }, [toast])
  function go(page: Route['page'], id?: string, hit?: string, filter?: string) {
    if (page === 'settings') {
      void setup()
      return
    }
    open(false)
    announce('')
    details(true)
    navigate((t) => {
      const current = { page, id, hit, filter }
      const prev = t.current
      if (page === prev.page && id === prev.id && hit === prev.hit && filter === prev.filter)
        return t
      return { previous: [...t.previous.slice(-31), prev], current, next: [] }
    })
  }
  function travel(forward = false) {
    open(false)
    announce('')
    details(true)
    navigate((t) => {
      const step = forward ? t.next.at(-1) : t.previous.at(-1)
      if (!step) return t
      return forward
        ? { previous: [...t.previous, t.current], current: step, next: t.next.slice(0, -1) }
        : { previous: t.previous.slice(0, -1), current: step, next: [...t.next, t.current] }
    })
  }
  function find(query = '') {
    go('messages', query)
    window.requestAnimationFrame(() => document.getElementById('find')?.focus())
  }
  function openComposer(ids: string[]) {
    if (!s?.sessions.length) {
      void setup()
      return
    }
    compose(ids)
  }
  async function review(spec: Spec, success?: () => void, quick = false) {
    if (lock.current || !s) return
    if (stale) {
      report('Reconnect your mailbox before sending. Your draft stays here.')
      return
    }
    lock.current = true
    try {
      const record = await call<Envelope>('preview', { spec }, s.scope)
      if (s.scope !== latest.current?.scope) return
      // An explicit send inside an existing conversation can confirm its own
      // prepared copy only when nothing about the intended audience changed.
      if (
        quick &&
        !record.firstContact &&
        !record.newReaders?.length &&
        !record.files?.length &&
        !spec.files?.length &&
        spec.form === record.room &&
        record.room &&
        spec.body === record.body &&
        (record.action === 'say' || record.action === 'direct') &&
        record.kind === 'message' &&
        spec.to?.length === record.to.length &&
        spec.to.every((id) => record.to.includes(id)) &&
        record.target === spec.target &&
        !document.querySelector('dialog[open]')
      ) {
        await deliver({ record, success })
      } else prepare({ record, success })
    } catch (e) {
      report(explain(e))
    } finally {
      lock.current = false
    }
  }
  async function confirm() {
    if (!s || !preview || lock.current) return
    if (stale) {
      report('Reconnect your mailbox before sending.')
      return
    }
    lock.current = true
    // A new lane changes scope. Preserve any outstanding edits in this one first.
    if (preview.record.action === 'createLane' && !(await flushDrafts(s, report))) {
      lock.current = false
      return
    }
    await deliver(preview)
  }
  async function deliver(preview: Preview) {
    if (!s) return
    submitting(true)
    try {
      const { record, snapshot } = await call<{ record: Envelope; snapshot: Snapshot }>(
        'confirm',
        { key: preview.record.key },
        s.scope,
      )
      if (latest.current?.scope !== s.scope) return
      update(snapshot)
      prepare(undefined)
      preview.success?.()
      if (!record.complete) {
        go('outbox')
        // The outbox is both the error and the recovery UI. Don't cover it with a toast.
        return
      }
      if (record.action === 'separate') go('compare', record.key)
      else if (record.room && record.action !== 'receipt') go('room', record.room)
      announce(
        record.action === 'receipt'
          ? 'Receipt recorded'
          : record.action === 'createLane'
            ? 'Lane created'
            : record.action === 'separate'
              ? 'Questions stored separately'
              : record.action === 'share'
                ? 'Room created with your selected replies'
                : record.action === 'close'
                  ? 'Discussion closed'
                  : 'Saved to ' +
                    plural(record.to.length, 'mailbox').replace('mailboxs', 'mailboxes'),
      )
    } catch (e) {
      prepare(undefined)
      // The helper may have committed even if its reply was lost. Reconcile before
      // permitting another write. Preserve any newer local version in the editor.
      try {
        const verified = await call<Snapshot & { confirmed?: boolean }>(
          'refresh',
          { force: true, confirmation: preview.record.key },
          s.scope,
        )
        if (latest.current?.scope !== s.scope) return
        const staged = verified.outbox.some((item) => item.key === preview.record.key)
        if (staged || verified.confirmed) preview.success?.()
        update(verified)
        if (staged) go('outbox')
        else if (verified.confirmed) announce('Confirmed after reconnecting')
        else report(explain(e))
      } catch {
        offline(
          'Delivery could not be confirmed. Reconnect and check the outbox before sending again.',
        )
      }
    } finally {
      lock.current = false
      submitting(false)
    }
  }
  function back() {
    prepare(undefined)
    if (s) call('cancel', {}, s.scope).catch((e) => report(explain(e)))
  }
  useEffect(() => {
    function action(cmd: string) {
      if (document.querySelector('dialog[open]') || lock.current || projectBusy) return
      if (cmd === 'workspace') {
        if (s) void setup()
        else void choose(false)
        return
      }
      if (!s || picker) return
      if (cmd === 'back' || cmd === 'forward') travel(cmd === 'forward')
      if (cmd === 'new') openComposer([])
      if (cmd === 'refresh') void refresh(true)
      if (cmd === 'search') find()
      if (cmd === 'jump') jump(true)
      if (cmd === 'office' || cmd === 'messages' || cmd === 'attention' || cmd === 'lanes') go(cmd)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !document.querySelector('dialog[open]')) open(false)
      if (!e.metaKey || e.altKey || e.ctrlKey || e.shiftKey) return
      const cmd: Record<string, string> = {
        '[': 'back',
        ']': 'forward',
        n: 'new',
        r: 'refresh',
        f: 'search',
        k: 'jump',
        o: 'workspace',
        '1': 'office',
        '2': 'messages',
        '3': 'attention',
        '4': 'lanes',
      }
      const key = e.key.toLowerCase()
      if (Object.hasOwn(cmd, key)) {
        e.preventDefault()
        action(cmd[key])
      }
    }
    const menuAction = (e: Event) => action((e as CustomEvent).detail)
    window.addEventListener('keydown', onKey)
    window.addEventListener('studio-command', menuAction)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('studio-command', menuAction)
    }
  })
  const frame = (children: React.ReactNode) => <StudioFrame live>{children}</StudioFrame>
  if (picker)
    return frame(
      <Setup
        key={picker.scope}
        initial={picker}
        show={enter}
        choose={choose}
        busy={projectBusy}
        error={projectError}
        cancel={() => (s ? show(undefined) : void restore())}
      />,
    )
  if (!s)
    return frame(
      <Welcome
        choose={choose}
        error={projectError}
        retry={restore}
        busy={projectBusy}
        suggestion={suggestion}
      />,
    )
  const active = route.page === 'room' ? s.rooms.find((r) => r.id === route.id) : null
  const actions: Actions = { s, go, review, report, update }
  const previous = trail.previous.at(-1)
  const returnPath = previous
    ? {
        label:
          previous.page === 'room'
            ? 'Back to conversation'
            : 'Back to ' + headlines[previous.page].toLowerCase(),
        back: () => travel(),
      }
    : undefined
  const waiting =
    s.waitingCount + s.outbox.length + s.lanes.filter((l) => !l.owner && l.pending).length
  const unread = s.rooms.reduce((n, r) => n + r.unread, 0)
  const talks = s.rooms.filter((r) => r.type === 'talk')
  const pairs = s.rooms.filter((r) => r.type === 'pair')
  const directRooms = s.sessions.map((a) => s.rooms.find((r) => r.id === direct(a.address))!)
  const pages = [
    { id: 'office', icon: LampDesk, n: 0 },
    { id: 'messages', icon: MessageSquare, n: unread },
    { id: 'attention', icon: Bell, n: waiting },
    { id: 'lanes', icon: Layers3, n: s.lanes.reduce((n, l) => n + l.pending, 0) },
  ] as const
  const activePage =
    active?.type === 'lane'
      ? 'lanes'
      : route.page === 'compare'
        ? 'messages'
        : route.page === 'outbox'
          ? 'attention'
          : route.page
  return frame(
    <>
      {menu && (
        <button className="scrim" aria-label="Close navigation" onClick={() => open(false)} />
      )}
      <nav className={'rail' + (menu ? ' shown' : '')} aria-label="Main navigation">
        <div className="brand">
          <StudioMark />
          Crossmail <span>Preview</span>
        </div>
        {pages.map(({ id, icon: Icon, n }, i) => (
          <button
            key={id}
            className={id === activePage ? 'current' : ''}
            onClick={() => go(id)}
            title={headlines[id] + ' (⌘' + (i + 1) + ')'}
          >
            <Icon />
            {headlines[id]}
            <span className="space" />
            {n > 0 && <em>{n}</em>}
          </button>
        ))}
        <div className="channels">
          {(
            [
              ['Rooms', talks],
              ['Direct messages', directRooms],
              ['Between agents', pairs],
            ] as const
          ).map(([section, list]) =>
            list.length ? (
              <div key={section}>
                <h3>{section}</h3>
                {list.map((r) => {
                  const label = title(s, r)
                  const lines = railLabel(s, r)
                  return (
                    <button
                      key={r.id}
                      className={active?.id === r.id ? 'current' : ''}
                      onClick={() => go('room', r.id)}
                      title={label}
                      aria-label={lines ? label + (r.unread ? ', Unread' : '') : undefined}
                    >
                      {r.type === 'direct' ? (
                        <Face s={s} id={r.members[0]} size={23} />
                      ) : r.type === 'pair' ? (
                        <MessagesSquare />
                      ) : (
                        <Hash />
                      )}
                      {lines ? (
                        <span className="rail-identity">
                          <span>{lines.primary}</span>
                          <small>{lines.secondary}</small>
                        </span>
                      ) : (
                        <span>{label}</span>
                      )}
                      {draftFlags.has(r.id) ? <small className="draft-badge">Draft</small> : null}
                      {r.unread > 0 ? <i aria-label="Unread" /> : null}
                    </button>
                  )
                })}
              </div>
            ) : null,
          )}
        </div>
        <div className="rail-bottom">
          {s.outside > 0 && (
            <button className="outside" onClick={setup}>
              <Mail />
              <span>{s.outside} outside view</span>
              <ArrowUpRight />
            </button>
          )}
          <button onClick={setup} title="Select sessions and lanes (⌘O)">
            <FolderCog />
            Workspace
          </button>
          <SettingsButton onOpen={() => open(false)} />
          <button
            onClick={() => void refresh(true)}
            disabled={syncing}
            title={
              (s.server ? 'Herdr · ' + s.server + ' · ' : '') +
              'Last checked ' +
              when(lastCheck.current, true) +
              ' · ⌘R'
            }
          >
            <RefreshCw className={syncing ? 'checking' : ''} />
            <span>
              {stale
                ? 'Check connection'
                : s.server && s.observer === 'connected'
                  ? 'Herdr · ' + s.server
                  : s.server && s.observer === 'unavailable'
                    ? 'Herdr offline'
                    : 'Local mailbox'}
            </span>
          </button>
        </div>
      </nav>
      <main>
        <header>
          <button className="mobile-only" onClick={() => open(true)} aria-label="Open navigation">
            <Menu />
          </button>
          <button className="project" onClick={setup} title={s.path}>
            <Columns3 /> <span>{s.project}</span> <ChevronRight />
          </button>
          <button
            className="crumb"
            onClick={() =>
              go(
                active?.type === 'lane'
                  ? 'lanes'
                  : active || route.page === 'compare'
                    ? 'messages'
                    : route.page,
              )
            }
          >
            {active?.type === 'lane' ? 'Work lanes' : headlines[route.page]}
          </button>
          {active && (
            <>
              <ChevronRight className="crumb-arrow" />
              <b className="session-title">{title(s, active)}</b>
            </>
          )}
          <span className="space" />
          <button
            type="button"
            className="jump-trigger"
            onClick={() => jump(true)}
            title="Jump to a conversation (⌘K) or search messages (⌘F)"
            aria-label="Jump to"
          >
            <Search />
            <span>Jump to</span>
            <kbd>⌘K</kbd>
          </button>
          <button
            type="button"
            className="new"
            onClick={() => openComposer([])}
            title="New message (⌘N)"
          >
            <SquarePen />
            New message
            {Array.from(draftFlags).some((form) => form.startsWith('new/')) && (
              <i aria-hidden="true" className="draft-dot" title="Saved draft" />
            )}
          </button>
        </header>
        {stale ? (
          <div className="notice offline" role="alert">
            <CircleAlert />
            <span>
              {stale} Last checked {when(lastCheck.current, true)}.
            </span>
            <button className="link" disabled={projectBusy} onClick={setup}>
              Change project
            </button>
            <button className="link" disabled={projectBusy} onClick={() => void refresh(true)}>
              Retry
            </button>
            <button className="link" disabled={projectBusy} onClick={reconnect}>
              Reconnect
            </button>
          </div>
        ) : s.incomplete ? (
          <div className="notice" role="status">
            <CircleAlert />
            <span>Some records are incomplete. Showing verified messages only.</span>
            <button className="link" onClick={() => void refresh(true)}>
              Refresh
            </button>
          </div>
        ) : null}
        <div className="panels" key={s.scope}>
          {route.page === 'office' ? (
            <Office
              s={s}
              go={go}
              compose={openComposer}
              setup={setup}
              remember={remember}
              deskPage={route.desks}
            />
          ) : route.page === 'messages' ? (
            <Messages {...actions} route={route} remember={remember} compose={openComposer} />
          ) : route.page === 'lanes' ? (
            <Lanes {...actions} />
          ) : route.page === 'compare' ? (
            <Comparison
              key={route.id}
              {...actions}
              route={route}
              remember={remember}
              returnPath={returnPath}
            />
          ) : active ? (
            <Thread
              key={JSON.stringify([s.scope, active.id, route.hit, route.filter])}
              {...actions}
              room={active}
              route={route}
              showPanel={panel}
              returnPath={returnPath}
              togglePanel={() => details(!panel)}
              markSeen={(id, key) => {
                const value = latest.current
                if (value?.scope !== s.scope) return
                const rooms = value.rooms.map((r) =>
                  r.id === id && (r.last?.readStamp ?? r.last?.key) === key
                    ? { ...r, unread: 0 }
                    : r,
                )
                latest.current = { ...value, rooms }
                set(latest.current)
              }}
              compose={openComposer}
            />
          ) : route.page === 'room' ? (
            <div className="work">
              <h2>Conversation unavailable</h2>
              <p>
                {route.id && draftFlags.has(route.id)
                  ? 'Select all room members in Workspace to reopen your draft.'
                  : 'Check your selection and refresh the workspace.'}
              </p>
              <button className="link" onClick={setup}>
                Choose sessions
              </button>
            </div>
          ) : (
            <Attention {...actions} />
          )}
        </div>
      </main>
      {jumping && <Jump s={s} go={go} find={find} close={() => jump(false)} />}
      {composeTo && (
        <NewMessage
          key={JSON.stringify([s.scope, composeTo])}
          s={s}
          report={report}
          initial={composeTo}
          review={review}
          close={() => compose(undefined)}
        />
      )}
      {preview && (
        <Confirm s={s} draft={preview.record} back={back} confirm={confirm} sending={sending} />
      )}
      {fault && (
        <Modal title="Check this action" close={() => report('')}>
          <p role="alert">{fault}</p>
          <div className="confirm">
            <button className="new" onClick={() => report('')}>
              Got it
            </button>
          </div>
        </Modal>
      )}
      {toast && (
        <div role="status" className="toast">
          {toast}
          <button className="quiet" aria-label="Dismiss notice" onClick={() => announce('')}>
            <X />
          </button>
        </div>
      )}
    </>,
  )
}
async function mountStudio() {
  const settings = !!window.webkit?.messageHandlers?.studioSettings
  if (!settings) await loadPreferences()
  createRoot(document.getElementById('root')!).render(settings ? <SettingsWindow /> : <Desktop />)
}
void mountStudio()
