import { useRef, useState } from 'react'
import {
  ArrowLeft,
  ArrowRight,
  Check,
  ChevronDown,
  Monitor,
  SlidersHorizontal,
  CircleHelp,
  FolderOpen,
  FolderSearch,
  Layers3,
  Plus,
  RefreshCw,
  Search,
  X,
} from 'lucide-react'
import { Portrait } from '../Profile'
import { StudioMark } from '../Theme'
import { SettingsButton } from '../Settings'
import floor from '../art/floor.svg'
import { Choice, ErrorLine, Info, Modal, Option, SessionInfo } from './Shared'
import {
  call,
  explain,
  originalName,
  plural,
  sessionMatches,
  when,
  type Session,
  portrait,
  type Catalog,
  type Snapshot,
  type Suggestion,
} from './api'

export function Welcome({
  choose,
  error,
  retry,
  busy,
  suggestion,
}: {
  choose: (root: boolean) => void
  error: string
  retry: () => void
  busy: boolean
  suggestion?: Suggestion
}) {
  const mailboxFirst = suggestion?.mailbox ?? false
  const folder = suggestion?.suggested.split('/').filter(Boolean).pop()
  return (
    <main className="welcome">
      <SettingsButton />
      <div className="landing">
        <div className="landing-art" aria-hidden="true">
          <div className="landing-scene">
            <img src={floor} alt="" />
            {[0, 1, 2].map((i) => (
              <span key={i} style={{ left: (107 + 148 * i) / 4.8 + '%' }}>
                <Portrait id={i} />
              </span>
            ))}
          </div>
        </div>
        <div className="landing-content">
          <div className="brand">
            <StudioMark /> Crossmail <span>Preview</span>
          </div>
          <h1>
            Your agents,
            <br />
            one office.
          </h1>
          {suggestion ? (
            <>
              <p>Choose this folder in the Mac dialog to open your saved workspace.</p>
              <code className="project-hint" title={suggestion.suggested}>
                {suggestion.suggested}
              </code>
            </>
          ) : (
            <p>See who’s working, follow conversations and write to your agents from one place.</p>
          )}
          {error && (
            <ErrorLine>
              {error}{' '}
              <button className="link" onClick={retry}>
                Try again
              </button>
            </ErrorLine>
          )}
          <button disabled={busy} onClick={() => choose(mailboxFirst)} className="new">
            <FolderOpen />{' '}
            <span>{busy ? 'Opening…' : folder ? 'Open ' + folder : 'Choose project'}</span>{' '}
            <ArrowRight />
          </button>
          <button disabled={busy} onClick={() => choose(!mailboxFirst)} className="link">
            <FolderSearch />{' '}
            {mailboxFirst ? 'Choose a project instead' : 'Choose a mailbox instead'}
          </button>
          <Info>Local to this Mac. You choose the sessions to include.</Info>
        </div>
      </div>
    </main>
  )
}

type SetupProps = {
  initial: Catalog
  show: (s: Snapshot) => void
  choose: (mailbox: boolean) => void
  cancel: () => void
  busy: boolean
  error: string
}
export function Setup({ initial, show, choose, cancel, busy, error }: SetupProps) {
  const [catalog, set] = useState(initial)
  const [selected, select] = useState(catalog.selected)
  const [lanes, include] = useState(catalog.selectedLanes)
  const [query, search] = useState('')
  const [tab, filter] = useState<'sessions' | 'lanes'>('sessions')
  const [message, report] = useState('')
  const [loading, wait] = useState(false)
  const [expanded, expand] = useState(false)
  const [sources, showSources] = useState(false)
  const searchBox = useRef<HTMLInputElement>(null)
  const available = catalog.sessions.filter((a) => a.observed).map((a) => a.address)
  const known = new Set(catalog.sessions.map((a) => a.address))
  const manual = selected.filter((addr) => !known.has(addr))
  const active = tab === 'sessions' ? selected : lanes
  const q = query.trim().toLocaleLowerCase()
  const sessions = catalog.sessions.filter((a) => sessionMatches(a, query))
  const groups = {
    live: [] as Session[],
    saved: [] as Session[],
    recent: [] as Session[],
    past: [] as Session[],
    other: [] as Session[],
  }
  for (const a of sessions) {
    if (a.observed) groups.live.push(a)
    else if (catalog.selected.includes(a.address)) groups.saved.push(a)
    else if (a.recentAt) groups.recent.push(a)
    else if (a.alias || a.providerName || a.paneName || catalog.outside.includes(a.address))
      groups.past.push(a)
    else groups.other.push(a)
  }
  const visibleLanes = catalog.lanes.filter((l) => l.includes(q))
  const limit = tab === 'sessions' ? 40 : 80
  const blocking = loading || busy
  function addAll(ids: string[]) {
    const next = [...new Set([...selected, ...ids])]
    if (next.length > 40) {
      report(
        'This would select ' +
          next.length +
          ' sessions. Choose up to 40. Your selection is unchanged.',
      )
      return
    }
    select(next)
    search('')
    report('')
  }
  function toggle(value: string) {
    const next = active.includes(value) ? active.filter((a) => a !== value) : [...active, value]
    if (next.length > limit) {
      report('Choose up to ' + limit + ' ' + tab + '.')
      return
    }
    if (tab === 'sessions') select(next)
    else include(next)
    report('')
  }
  async function reload(
    server = catalog.server,
    prefs: { localNames?: boolean; defaultProfile?: boolean } = {},
    chooseProfile = false,
  ) {
    wait(true)
    report('')
    try {
      const c = await call<Catalog | null>(
        chooseProfile ? 'chooseProfile' : 'catalog',
        { server, editing: true, ...prefs },
        catalog.scope,
      )
      if (c) set(c)
    } catch (error) {
      report(explain(error))
    } finally {
      wait(false)
    }
  }
  async function open() {
    wait(true)
    report('')
    try {
      show(
        await call<Snapshot>('select', { selected, lanes, server: catalog.server }, catalog.scope),
      )
    } catch (error) {
      report(explain(error))
    } finally {
      wait(false)
    }
  }
  const canAdd =
    tab === 'sessions' &&
    /^[a-z][a-z0-9_-]*:[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/.test(query.trim()) &&
    !known.has(query.trim()) &&
    !selected.includes(query.trim())
  function group(id: keyof typeof groups, label: string, collapsed = false) {
    const rows = groups[id]
    if (!rows.length) return null
    return (
      <details key={id + (q ? '-search' : '')} className="directory-group" open={!!q || !collapsed}>
        <summary>
          <ChevronDown /> {label} <span>{rows.length}</span>
        </summary>
        {rows.map((a) => (
          <Choice
            key={a.address}
            active={selected.includes(a.address)}
            onClick={() => toggle(a.address)}
            disabled={blocking}
          >
            <Portrait id={portrait(a.address)} variant={a.look} width={34} />
            <div className="selector-label" title={a.address}>
              <b>{a.name}</b>
              <small>
                {a.observed ? (
                  <SessionInfo a={a} />
                ) : (
                  <>
                    {a.provider}
                    {a.recentAt ? ' · ' + when(a.recentAt) : ''}
                  </>
                )}
              </small>
              <span className="source-name">
                {originalName(a) && <span>{originalName(a)} · </span>}
                <code>{a.address}</code>
              </span>
            </div>
          </Choice>
        ))}
      </details>
    )
  }
  const { directory } = catalog
  return (
    <main className="setup">
      <div className="setup-inner">
        <div className="hstack setup-top">
          <button className="link" onClick={cancel} disabled={blocking}>
            <ArrowLeft /> Back
          </button>
          <span className="space" />
          <button className="quiet" disabled={blocking} onClick={() => choose(false)}>
            <FolderOpen /> Change project
          </button>
          <button
            className="quiet"
            disabled={blocking}
            title="Choose an explicit Crossmail folder"
            onClick={() => choose(true)}
          >
            Choose mailbox
          </button>
        </div>
        <div className="workspace-name">
          <StudioMark />
          <div>
            <h1>Choose your team</h1>
            <div className="project-source">
              <b>{catalog.project}</b>
              <code title={catalog.root}>{catalog.path}</code>
            </div>
          </div>
        </div>
        <p className="setup-guide">
          Select who appears in Office. To see a group conversation, include everyone in it.
        </p>
        <div className="workspace-row">
          <div role="group" aria-label="Select workspace content" className="switcher">
            {(['sessions', 'lanes'] as const).map((t) => (
              <button
                key={t}
                aria-pressed={tab === t}
                onClick={() => {
                  filter(t)
                  search('')
                }}
              >
                {t === 'sessions' ? 'Sessions' : 'Work lanes'}{' '}
                <small>{t === 'sessions' ? selected.length : lanes.length}</small>
              </button>
            ))}
          </div>
          <div className="hstack">
            <button className="quiet" onClick={() => showSources(true)} disabled={blocking}>
              <SlidersHorizontal /> Sources
              {directory.issues.length || catalog.observer === 'unavailable' ? (
                <span className="source-warning" aria-label="Some sources are unavailable" />
              ) : null}
            </button>
            <button
              className="quiet"
              disabled={blocking}
              title="Refresh sessions"
              aria-label="Refresh sessions"
              onClick={() => void reload(catalog.server)}
            >
              <RefreshCw />
            </button>
          </div>
        </div>
        <div className="search-box">
          <Search />
          <input
            type="search"
            ref={searchBox}
            aria-label="Find sessions or lanes"
            placeholder={
              tab === 'sessions' ? 'Find a session or paste a full address' : 'Find a lane'
            }
            value={query}
            onChange={(e) => search(e.target.value)}
          />
        </div>
        <div className="workspace-row workspace-tools">
          {tab === 'lanes' ? (
            <small>Lane messages stay with the work when ownership changes.</small>
          ) : loading ? (
            <small role="status">Looking for sessions…</small>
          ) : (
            <div className="hstack">
              {available.length ? (
                <button className="link" disabled={blocking} onClick={() => addAll(available)}>
                  <Check /> Select {plural(available.length, 'live session')}
                </button>
              ) : null}
              <button className="link" disabled={blocking} onClick={() => showSources(true)}>
                <Monitor /> {directory.enabled ? 'Local names on' : 'Find sessions on this Mac'}
              </button>
            </div>
          )}
          <button
            className="link"
            disabled={blocking || !active.length}
            onClick={() => (tab === 'sessions' ? select([]) : include([]))}
          >
            Clear selection
          </button>
        </div>
        {tab === 'sessions' && catalog.outside.length > 0 && (
          <button
            className="quiet outside"
            disabled={blocking}
            onClick={() => addAll(catalog.outside)}
          >
            <Plus /> Include {plural(catalog.outside.length, 'session')} with mail for you
          </button>
        )}
        <div key={tab} className="session-picker" aria-busy={loading}>
          {tab === 'sessions' ? (
            <>
              {canAdd && (
                <button
                  className="add-id link"
                  onClick={() => {
                    toggle(query.trim())
                    search('')
                  }}
                >
                  <Plus /> Add exact address {query.trim()}
                </button>
              )}
              {manual.map((id) => (
                <button key={id} className="link add-id" onClick={() => toggle(id)}>
                  <X /> {id}
                </button>
              ))}
              {group('live', 'Live in Herdr · ' + catalog.server)}
              {group('saved', 'In your office')}
              {group('recent', 'Recent on this Mac')}
              {group(
                'past',
                'Mailbox history',
                !!(groups.live.length || groups.saved.length || groups.recent.length),
              )}
              {group(
                'other',
                'Other mailbox addresses',
                !!(
                  groups.live.length ||
                  groups.saved.length ||
                  groups.recent.length ||
                  groups.past.length
                ),
              )}
              {!sessions.length && !canAdd && !manual.length && (
                <div className="empty-results">
                  <b>{q ? 'No matching sessions' : 'No sessions here yet'}</b>
                  <p>Paste a full address from Crossmail contacts or choose another source.</p>
                  <button className="link" onClick={() => showSources(true)}>
                    Choose sources <ArrowRight />
                  </button>
                </div>
              )}
            </>
          ) : (
            <>
              {visibleLanes.map((l) => (
                <Choice key={l} active={lanes.includes(l)} onClick={() => toggle(l)}>
                  <Layers3 />
                  <b>{l}</b>
                </Choice>
              ))}
              {!visibleLanes.length && (
                <p className="empty-results">
                  {query
                    ? 'No matching work lanes.'
                    : 'Select a session to enter Office. You can create lanes from there.'}
                </p>
              )}
            </>
          )}
        </div>
        {!sources && (message || error) && <ErrorLine>{message || error}</ErrorLine>}
        {sources && (
          <Modal title="Session sources" close={() => showSources(false)} locked={blocking}>
            <p className="fine">
              These choices apply to {catalog.project} when you open the office. Mailbox addresses
              are always available.
            </p>
            <div className="source-options">
              <div className="workspace-row">
                <b>Live status in Herdr</b>
                <Option
                  label="Herdr space"
                  value={catalog.server}
                  disabled={blocking}
                  items={[
                    ['', 'Off'],
                    ...(catalog.server && !catalog.servers.includes(catalog.server)
                      ? [[catalog.server, catalog.server + ' · Offline'] as [string, string]]
                      : []),
                    ...catalog.servers.map((a) => [a, a] as [string, string]),
                  ]}
                  onChange={(v) => void reload(v)}
                />
              </div>
              <p className="fine">
                {catalog.observer === 'unavailable'
                  ? 'Herdr is unavailable. Refresh when it returns.'
                  : 'Show running sessions in one Herdr space, even before their first message.'}
              </p>
              <div className="workspace-row">
                <b>Names and recent sessions</b>
                <button
                  type="button"
                  className="source-switch"
                  role="switch"
                  aria-label="Use local session names"
                  aria-checked={directory.enabled}
                  disabled={blocking}
                  onClick={() => void reload(catalog.server, { localNames: !directory.enabled })}
                >
                  <span />
                </button>
              </div>
              <p className="fine">
                Find names in the local Codex and Antigravity indexes and Claude Code session files.
                For selected Claude sessions, check end-of-turn records when Herdr reports work.
                Show up to 30 recent sessions per provider from the last 14 days. Recent sessions
                can be offline.
              </p>
              {directory.enabled && (
                <>
                  <b>Codex profile</b>
                  <code className="source-path">{directory.profile || '~/.codex'}</code>
                  <div className="hstack">
                    <button
                      className="link"
                      disabled={blocking}
                      onClick={() => void reload(catalog.server, {}, true)}
                    >
                      Choose folder…
                    </button>
                    {directory.profile && (
                      <button
                        disabled={blocking}
                        className="quiet"
                        onClick={() => void reload(catalog.server, { defaultProfile: true })}
                      >
                        Use default
                      </button>
                    )}
                  </div>
                  {directory.issues.length > 0 && (
                    <ErrorLine>
                      Couldn’t read local names for {directory.issues.join(', ')}. You can still use
                      mailbox addresses.
                    </ErrorLine>
                  )}
                </>
              )}
            </div>
            {(message || error) && <ErrorLine>{message || error}</ErrorLine>}
            <div className="confirm">
              <small role="status">
                {loading
                  ? 'Looking for sessions…'
                  : plural(catalog.sessions.length, 'session') + ' available'}
              </small>
              <span className="space" />
              <button disabled={blocking} className="new" onClick={() => showSources(false)}>
                Done
              </button>
            </div>
          </Modal>
        )}
        {expanded && (
          <div className="about-presence">
            <div>
              Your address <code>{catalog.me}</code>
            </div>
            <div>
              Mailbox <code>{catalog.root}</code>
            </div>
            Only Herdr confirms live status. Recent sessions can include agents without Crossmail.
            Selecting one won’t start it. Nicknames, drafts and read marks stay on this Mac. Reading
            mail here leaves agent receipts unchanged.
          </div>
        )}
        <div className="workspace-footer">
          <button className="quiet" aria-expanded={expanded} onClick={() => expand(!expanded)}>
            <CircleHelp /> How this works
          </button>
          <span className="space" />
          <small>
            {plural(selected.length, 'session')} · {plural(lanes.length, 'lane')}
          </small>
          <button
            className="new"
            onClick={open}
            disabled={blocking || !(lanes.length + selected.length)}
          >
            {loading ? 'Opening…' : 'Open office'} <ArrowRight />
          </button>
        </div>
      </div>
    </main>
  )
}
