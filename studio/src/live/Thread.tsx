import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import {
  Archive,
  ArrowDown,
  ArrowLeft,
  ArrowUpRight,
  Hash,
  Info,
  Layers3,
  LockKeyhole,
  MailCheck,
  MessageSquare,
  PanelRight,
  Reply,
  UserPlus,
} from 'lucide-react'
import { MessageText, MessageTools, useOriginals } from '../MessageText'
import { previewText } from '../markdown'
import { Portrait, styles } from '../Profile'
import {
  agent,
  call,
  delivery,
  explain,
  name,
  peers,
  plural,
  portrait,
  sessionState,
  sessionMatches,
  subject,
  title,
  when,
  type Actions,
  type Message,
  type Page,
  type Room,
  type Route,
  type ReturnPath,
  type Session,
  type Snapshot,
} from './api'
import { Attachments } from './Attachments'
import { Composer } from './Compose'
import { SelectionQuote } from './SelectionQuote'
import { Blank, Choice, Face, Modal, Table, Time, Who, SharedReplies } from './Shared'

type Props = Actions & {
  route: Route
  returnPath?: ReturnPath
  room: Room
  showPanel: boolean
  togglePanel: () => void
  markSeen: (room: string, key: string) => void
  compose: (ids: string[]) => void
}

function Profile({ a, actions }: { a: Session; actions: Actions }) {
  const { s, update, report } = actions
  const [alias, set] = useState(a.alias)
  const [look, choose] = useState(a.look)
  const [busy, wait] = useState(false)
  async function save() {
    wait(true)
    try {
      update(await call<Snapshot>('profile', { address: a.address, alias, look }, s.scope))
    } catch (e) {
      report(explain(e))
    } finally {
      wait(false)
    }
  }
  return (
    <>
      <h3>Session</h3>
      <div className="session-card">
        <Face s={s} id={a.address} size={45} />
        <div>
          <b>{a.name}</b>
          <small>
            {a.provider} · {sessionState(a)}
          </small>
        </div>
      </div>
      {a.providerName && (
        <div className="source-title">
          <small>{a.provider} name</small>
          <span>{a.providerName}</span>
        </div>
      )}
      {a.paneName && a.paneName !== a.providerName && (
        <div className="source-title">
          <small>{a.observed ? 'Herdr name' : 'Last Herdr name'}</small>
          <span>{a.paneName}</span>
        </div>
      )}
      <code className="address">{a.address}</code>
      <h3>Working folder</h3>
      {a.folder ? <code>{a.folder}</code> : <p>Not reported</p>}
      <p className="fine">
        {a.observed
          ? 'Herdr · ' + when(Date.parse(a.observed), true)
          : a.recentAt
            ? 'Last activity · ' + when(a.recentAt, true) + '. Current status is unavailable.'
            : 'No live status. Messages wait in the local mailbox.'}
      </p>
      <h3>Nickname in Crossmail</h3>
      <input
        type="text"
        className="topic"
        placeholder="Local nickname"
        aria-label="Local nickname"
        maxLength={60}
        value={alias}
        onChange={(e) => set(e.target.value)}
      />
      <div className="appearance">
        {styles.map((style, i) => (
          <button
            key={style}
            aria-label={style}
            aria-pressed={look === i}
            title={style}
            onClick={() => choose(i)}
          >
            <Portrait id={portrait(a.address)} variant={i} width={32} />
          </button>
        ))}
      </div>
      <div className="workspace-row">
        <small>Only on this Mac</small>
        <button
          className="quiet"
          disabled={busy || (a.look === look && a.alias === alias)}
          onClick={save}
        >
          Save
        </button>
      </div>
      <h3>Audience</h3>
      <p>
        This is a direct conversation between you and {name(s, a.address)}. The mailbox is stored in
        the project.
      </p>
    </>
  )
}

function RoomTable({ s, room, ids }: { s: Snapshot; room: Room; ids: string[] }) {
  const [speaking, setSpeaker] = useState<string>()
  const last = room.last
  const previous = useRef(last?.key)
  useEffect(() => {
    if (previous.current === last?.key) return
    previous.current = last?.key
    if (!last || last.from === s.me || document.hidden) {
      setSpeaker(undefined)
      return
    }
    setSpeaker(last.from)
    const timer = window.setTimeout(() => setSpeaker(undefined), 5400)
    return () => window.clearTimeout(timer)
  }, [last?.key, s.me])
  return <Table s={s} ids={ids} speaking={speaking} />
}

function Inspector({
  actions,
  invite,
  add,
  end,
}: {
  actions: Props
  invite: () => void
  add: () => void
  end: () => void
}) {
  const { s, room, go } = actions
  const members = peers(s, room)
  const canWrite = room.members.includes(s.me)
  const lane = s.lanes.find((l) => l.address === room.id)
  const dm = room.type === 'direct' ? agent(s, members[0]) : null
  return (
    <aside className="context">
      {dm ? (
        <Profile a={dm} actions={actions} />
      ) : lane ? (
        <>
          <h3>Lane owner</h3>
          {lane.owner ? (
            <>
              <b>{name(s, lane.owner)}</b>
              <code className="address">{lane.owner}</code>
            </>
          ) : (
            <>
              <p>No owner yet.</p>
              <button disabled={!s.sessions.length} onClick={invite} className="link">
                <UserPlus /> Invite an owner
              </button>
            </>
          )}
          <h3>Work in this lane</h3>
          <p>
            {lane.pending} waiting · {lane.claimed} in progress
          </p>
          <h3>Owner history</h3>
          <div className="lane-history">
            {lane.history
              .slice()
              .reverse()
              .map((step, i) => (
                <div key={i}>
                  <b>
                    {step.action} · {step.owner ? name(s, step.owner) : 'Unassigned'}
                  </b>
                  <small>
                    {name(s, step.by)} · {when(step.when, true)}
                  </small>
                  <p>{previewText(step.reason)}</p>
                </div>
              ))}
          </div>
          <h3>Audience</h3>
          <p>Notes stay with this lane, including when another session takes over.</p>
        </>
      ) : (
        <>
          {members.length > 1 && <RoomTable s={s} room={room} ids={members} />}
          <h3>
            {room.type === 'pair'
              ? members.length === 1
                ? 'Personal notes'
                : 'Between agents'
              : 'In this room'}
          </h3>
          {members.map((id) => (
            <Who key={id} s={s} a={agent(s, id)!} go={go} />
          ))}
          {canWrite && <p>And you</p>}
          {canWrite && room.type === 'talk' && room.state !== 'closed' && members.length < 5 && (
            <button className="link add-participant" onClick={add}>
              <UserPlus /> Invite a session
            </button>
          )}
          <h3>Audience</h3>
          <p>
            {canWrite
              ? 'Everyone in this room sees each message. Only the session you ask is expected to answer.'
              : members.length === 1
                ? 'Only this session receives these notes. Start a direct message to reach it.'
                : 'You are observing an exchange between these sessions. Write to them separately to join the work.'}
          </p>
          {room.type === 'talk' && (
            <>
              <h3>Discussion</h3>
              <p>
                {room.state === 'open'
                  ? plural(room.left || 0, 'agent turn') +
                    ' left · Until ' +
                    when(room.until || 0, true)
                  : roomState(room)}
                {canWrite &&
                  room.state !== 'closed' &&
                  ' · Your next message renews the discussion.'}
              </p>
              {canWrite && room.state !== 'closed' && (
                <button className="link" onClick={end}>
                  Record outcome and close <ArrowUpRight />
                </button>
              )}
            </>
          )}
        </>
      )}
      <span className="space" />
      <div className="context-foot">
        <Info />
        <span>Opening messages only changes your local unread list.</span>
      </div>
    </aside>
  )
}

function roomState(room: Room) {
  return room.state === 'closed'
    ? 'Discussion closed'
    : room.state === 'open'
      ? 'Open'
      : 'Agents paused'
}
function Details({
  s,
  message: m,
  close,
  review,
}: Pick<Props, 's' | 'review'> & { message: Message; close: () => void }) {
  return (
    <Modal title="Message details" close={close} wide>
      <div className="detail-subject">{subject(m.subject)}</div>
      <dl>
        <dt>Sender</dt>
        <dd>
          <code>{m.from}</code>
        </dd>
        <dt>Sent</dt>
        <dd>{when(m.time, true)}</dd>
        <dt>Type</dt>
        <dd>
          {m.kind || 'Message'} · {m.urgency}
        </dd>
        {m.thread && (
          <>
            <dt>Thread</dt>
            <dd>{m.thread}</dd>
          </>
        )}
        {m.parent && (
          <>
            <dt>In reply to</dt>
            <dd>
              <code>{m.parent}</code>
            </dd>
          </>
        )}
        {m.target && (
          <>
            <dt>Asked</dt>
            <dd>{name(s, m.target)}</dd>
          </>
        )}
        {m.claimedBy && (
          <>
            <dt>Claimed by</dt>
            <dd>
              <code>{m.claimedBy}</code>
            </dd>
          </>
        )}
        {!!m.seen?.length && (
          <>
            <dt>Seen by</dt>
            <dd>{m.seen.map((id) => name(s, id)).join(', ')}</dd>
          </>
        )}
      </dl>
      <h3>Copies and receipts</h3>
      {m.receipts.map((r) => (
        <div key={r.id} className="receipt">
          <div className="workspace-row">
            <b>{name(s, r.to)}</b>
            <span>{delivery[r.state]}</span>
          </div>
          <code>{r.to}</code>
          <code>{r.id}</code>
          {r.at > 0 && (
            <small>
              {r.by ? name(s, r.by) + ' · ' : ''}
              {when(r.at, true)}
            </small>
          )}
        </div>
      ))}
      {m.history.length > 0 && (
        <>
          <h3>Receipt history · {name(s, m.to)}</h3>
          {m.history.map((h, i) => (
            <div className="receipt" key={i}>
              <b>
                {delivery[h.state]} · {name(s, h.by)}
              </b>{' '}
              <small>{when(h.at, true)}</small>
              {h.note && (
                <div className="detail-text">
                  <MessageText text={h.note} />
                </div>
              )}
            </div>
          ))}
        </>
      )}
      <p className="fine">
        Stored means a copy exists in the recipient’s mailbox. Only a receipt confirms that the
        recipient saw it.
      </p>
      {m.room.startsWith('direct/') && m.to === s.me && m.receipts[0]?.state === 'pending' && (
        <div className="confirm">
          <button
            className="new"
            onClick={() => review({ action: 'receipt', message: m.key }, close)}
          >
            <MailCheck /> Mark as received
          </button>
        </div>
      )}
    </Modal>
  )
}

type BodyPage = { body: string; length: number; offset: number }
function WholeMessage({ s, message, close }: { s: Snapshot; message: Message; close: () => void }) {
  const [data, show] = useState<BodyPage>()
  const [offset, change] = useState(0)
  const [raw, setRaw] = useState(false)
  const [fault, fail] = useState('')
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    let active = true
    fail('')
    call<BodyPage>(
      'body',
      { room: message.room, key: message.key, stamp: message.bodyStamp, offset },
      s.scope,
    )
      .then((row) => {
        if (active) show(row)
      })
      .catch((e) => {
        if (active) fail(explain(e))
      })
    return () => {
      active = false
    }
  }, [message.key, offset, s.scope])
  useLayoutEffect(() => {
    if (box.current) box.current.scrollTop = 0
  }, [data])
  const loaded = data && data.offset === offset
  return (
    <Modal title="Full message" close={close} wide>
      <div className="by">
        <b>{name(s, message.from)}</b>
        <Time time={message.time} full />
        <span className="space" />
        {loaded && (
          <div className="md-tools">
            <MessageTools text={data.body} raw={raw} toggle={() => setRaw(!raw)} part />
          </div>
        )}
      </div>
      <div className="detail-subject">{subject(message.subject)}</div>
      {fault ? (
        <p role="alert">{fault}</p>
      ) : (
        <>
          <div className="msg-text reading-pane" tabIndex={0} ref={box} aria-busy={!loaded}>
            {loaded ? <MessageText key={offset} text={data.body} raw={raw} /> : 'Loading message…'}
          </div>
          <div className="hstack reading-pages">
            <button
              className="quiet"
              disabled={!loaded || !offset}
              onClick={() => change(offset - 64000)}
            >
              Previous part
            </button>
            <span role="status">
              {loaded
                ? 'Part ' + (1 + offset / 64000) + ' of ' + Math.ceil(data.length / 64000)
                : ''}
            </span>
            <button
              className="quiet"
              disabled={!loaded || !data || offset + 64000 >= data.length}
              onClick={() => change(offset + 64000)}
            >
              Next part
            </button>
          </div>
        </>
      )}
    </Modal>
  )
}

export function Thread(props: Props) {
  const { s, room, route, go, review, report, update, showPanel, togglePanel, compose } = props
  const topic = room.type === 'pair' ? route.filter : undefined
  const [page, set] = useState<Page>()
  const [whole, read] = useState<Message>()
  const [latestRevision, reset] = useState(0)
  const [selected, inspect] = useState<Message>()
  const [modal, show] = useState<'invite' | 'add' | 'end'>()
  const [outcome, write] = useState('')
  const [reply, respond] = useState<Message & { excerpt?: string }>()
  const [collapsed, expand] = useState<string[]>([])
  const { original, toggle } = useOriginals()
  const [newest, jump] = useState(false)
  const [loading, wait] = useState(false)
  const [anchor, focus] = useState(route.hit)
  const [readError, failed] = useState('')
  const scroll = useRef<HTMLDivElement>(null)
  const pinned = useRef(true)
  const entered = useRef(false)
  const anchorShift = useRef<number | null>(null)
  const cursor = useRef('')
  const [narrow, compact] = useState(window.innerWidth <= 1130)
  const [detailSheet, sheet] = useState(false)
  const canWrite =
    room.type === 'lane' ||
    room.type === 'direct' ||
    (room.type === 'talk' && room.members.includes(s.me) && room.state !== 'closed')
  const ids = peers(s, room)
  const lastKey = room.last?.key
  const readStamp = room.last?.readStamp
  const version =
    room.last?.receipts.map((r) => r.state).join(',') +
    '/' +
    s.version.split(':').slice(0, 2).join(':')
  const rows = page?.items || []
  const group = room.type === 'talk' || room.type === 'pair'
  const inspector = (
    <Inspector
      actions={props}
      invite={() => show('invite')}
      add={() => {
        sheet(false)
        show('add')
      }}
      end={() => show('end')}
    />
  )
  const atEnd = () => {
    if (!scroll.current) return
    scroll.current.scrollTop = scroll.current.scrollHeight
    pinned.current = true
    jump(false)
  }
  useEffect(() => {
    const on = () => {
      const small = window.innerWidth <= 1130
      compact(small)
      if (!small) sheet(false)
    }
    window.addEventListener('resize', on)
    return () => window.removeEventListener('resize', on)
  }, [])
  useEffect(() => {
    // Background snapshots (including a cancelled preview or a local read) must
    // not withdraw the recovery action while the operator is reaching for it.
    if (readError) return
    let active = true
    // Hold the visible history window while reading. A new arrival offers a jump,
    // instead of dropping the rows immediately above and below a search hit.
    if (entered.current && !pinned.current) {
      if (
        !topic &&
        (page?.items.at(-1)?.key !== lastKey || page?.items.at(-1)?.readStamp !== readStamp)
      )
        jump(true)
      if (topic && page && !page.later) {
        // Check the selected thread's tail without moving the current viewport.
        call<Page>('detail', { room: room.id, topic }, s.scope)
          .then((p) => {
            if (active && page.items.at(-1)?.key !== p.latest) jump(true)
          })
          .catch((e) => {
            if (active) failed(explain(e))
          })
        return () => {
          active = false
        }
      }
      return
    }
    call<Page>(
      'detail',
      { room: room.id, around: entered.current ? undefined : anchor, topic },
      s.scope,
    )
      .then((p) => {
        if (!active) return
        set(p)
      })
      .catch((e) => {
        if (active) failed(explain(e))
      })
    return () => {
      active = false
    }
  }, [version, lastKey, readStamp, anchor, room.id, s.scope, latestRevision, topic, readError])
  useLayoutEffect(() => {
    const el = scroll.current
    if (!el || !page) return
    if (anchorShift.current !== null) {
      el.scrollTop = el.scrollHeight - anchorShift.current
      anchorShift.current = null
    } else if (anchor && !entered.current) {
      el.querySelector<HTMLElement>('[data-highlight="true"]')?.scrollIntoView({ block: 'center' })
      pinned.current = false
      jump(!!page.later)
    } else if (pinned.current) atEnd()
    else if (page.later || page.items.at(-1)?.key !== page.latest) jump(true)
    entered.current = true
  }, [page])
  useEffect(() => {
    const el = scroll.current
    if (!el || !page || page.later || (!topic && page.items.at(-1)?.key !== lastKey)) return
    if (page.items.at(-1)?.readStamp !== readStamp) return
    const boundary = readStamp ?? lastKey
    function mark() {
      if (
        topic ||
        !lastKey ||
        !boundary ||
        cursor.current === boundary ||
        document.hidden ||
        !document.hasFocus() ||
        !pinned.current ||
        !room.unread
      )
        return
      cursor.current = boundary
      call<boolean>('seen', { room: room.id, key: lastKey, stamp: readStamp }, s.scope)
        .then((saved) => {
          if (saved) props.markSeen(room.id, boundary)
          else cursor.current = ''
        })
        .catch((e) => {
          cursor.current = ''
          report(explain(e))
        })
    }
    function checkBottom() {
      pinned.current = el!.scrollHeight - el!.clientHeight - el!.scrollTop < 55
      if (pinned.current) {
        jump(false)
        mark()
      }
    }
    const resize = new ResizeObserver(() => {
      if (pinned.current && !page?.later) el!.scrollTop = el!.scrollHeight
    })
    resize.observe(el)
    checkBottom()
    window.addEventListener('focus', checkBottom)
    el.addEventListener('scroll', checkBottom)
    return () => {
      resize.disconnect()
      window.removeEventListener('focus', checkBottom)
      el.removeEventListener('scroll', checkBottom)
    }
  }, [room.unread, lastKey, readStamp, page, s.scope, topic])
  async function loadMore(forward = false) {
    if (!page || loading) return
    wait(true)
    const edge = forward ? rows.at(-1)?.key : rows[0]?.key
    try {
      const chunk = await call<Page>(
        'detail',
        { room: room.id, topic, [forward ? 'after' : 'before']: edge },
        s.scope,
      )
      const el = scroll.current
      if (!el) return
      pinned.current = false
      if (!forward) anchorShift.current = el.scrollHeight - el.scrollTop
      set((prev) => {
        if (!prev || (forward ? prev.items.at(-1) : prev.items[0])?.key !== edge) return prev
        const present = new Set(prev.items.map((m) => m.key))
        const added = chunk.items.filter((m) => !present.has(m.key))
        return {
          ...prev,
          items: forward ? [...prev.items, ...added] : [...added, ...prev.items],
          earlier: forward ? prev.earlier : chunk.earlier,
          later: forward ? chunk.later : prev.later,
        }
      })
    } catch (error) {
      report(explain(error))
    } finally {
      wait(false)
    }
  }
  function retryRead() {
    failed('')
    reset((n) => n + 1)
  }
  function latest() {
    failed('')
    entered.current = false
    focus(undefined)
    reset((n) => n + 1)
    atEnd()
  }
  async function dismiss(key: string) {
    try {
      update(await call<Snapshot>('dismiss', { key }, s.scope))
    } catch (e) {
      report(explain(e))
    }
  }

  return (
    <>
      <section className="center">
        <div className="conversation">
          <div className="thread-top">
            <button
              className="quiet"
              aria-label={props.returnPath?.label || 'All messages'}
              title={(props.returnPath?.label || 'All messages') + ' (⌘[)'}
              onClick={
                props.returnPath?.back || (() => go(room.type === 'lane' ? 'lanes' : 'messages'))
              }
            >
              <ArrowLeft />
            </button>
            {room.type === 'lane' ? <Layers3 /> : group ? <Hash /> : <MessageSquare />}
            <h2 title={title(s, room)}>{title(s, room)}</h2>
            <span className="space" />
            <span>
              {room.type === 'talk'
                ? room.state === 'open'
                  ? plural(room.count, 'message')
                  : roomState(room)
                : plural(room.count, 'message')}
            </span>
            <button
              className="quiet"
              aria-label="Toggle details"
              aria-expanded={narrow ? detailSheet : showPanel}
              onClick={narrow ? () => sheet(true) : togglePanel}
            >
              <PanelRight />
            </button>
          </div>
          {page && (page.topics.length > 1 || topic) && (
            <div className="thread-filter">
              <label htmlFor="thread-filter">Thread</label>
              <select
                id="thread-filter"
                className="inline-select"
                aria-label="Filter by thread"
                value={topic || ''}
                onChange={(e) => go('room', room.id, undefined, e.target.value || undefined)}
              >
                <option value="">All threads ({room.count})</option>
                {page.topics.map(({ key, label, count }) => (
                  <option value={key} key={key}>
                    {label} ({count})
                  </option>
                ))}
              </select>
              {topic ? (
                <button className="link" onClick={() => go('room', room.id)}>
                  Clear
                </button>
              ) : (
                page.otherTopics > 0 && <small>Search for older threads</small>
              )}
            </div>
          )}
          {room.incomplete && (
            <div className="notice">
              <Info /> Some room copies are missing. See each message for verified recipients.
            </div>
          )}
          <div ref={scroll} className="history" tabIndex={0} aria-label="Conversation history">
            {readError && (
              <div className="notice" role="alert">
                {readError}
                <button className="link" onClick={topic ? () => go('room', room.id) : retryRead}>
                  {topic ? 'Show all threads' : 'Reload conversation'}
                </button>
              </div>
            )}
            {!page && !readError && (
              <p className="thread-loading" role="status">
                Loading messages…
              </p>
            )}
            {page?.earlier && (
              <button className="load-more" disabled={loading} onClick={() => loadMore()}>
                {loading ? 'Loading…' : 'Load earlier messages'}
              </button>
            )}
            {page && !rows.length ? (
              <Blank title={room.incomplete ? 'No verified copies yet' : 'Start the conversation'}>
                {room.type === 'lane'
                  ? 'Notes stay here for the next owner.'
                  : 'A draft stays on this Mac until you review and send it.'}
              </Blank>
            ) : null}
            {rows.map((m, i) => {
              const state = m.receipts[0]?.state
              const open = s.waiting.some((w) => w.key === m.key)
              const canReply =
                canWrite &&
                m.from !== s.me &&
                (room.type === 'direct' || (room.type === 'talk' && m.replyId))
              const showSubject =
                m.from !== s.me &&
                room.type !== 'talk' &&
                m.subject &&
                !m.body.startsWith(m.subject)
              const long = !m.parts && (m.body.length > 1500 || m.body.split('\n').length > 18)
              const raw = original(m.key)
              const fold = long && !collapsed.includes(m.key)
              const date = new Date(m.time).toDateString()
              const showDate = !i || new Date(rows[i - 1].time).toDateString() !== date
              return (
                <div key={m.key}>
                  {showDate && (
                    <div className="day">
                      <span>{m.time ? date : 'Undated'}</span>
                    </div>
                  )}
                  <article className="msg" data-highlight={anchor === m.key}>
                    <Face s={s} id={m.from} />
                    <div className="msg-body">
                      <div className="by">
                        <b title={m.from}>{name(s, m.from)}</b>
                        <Time time={m.time} />
                        {m.closing ? (
                          <span className="sent">Outcome</span>
                        ) : m.invited ? (
                          <span className="sent">Invited {name(s, m.invited)}</span>
                        ) : m.target ? (
                          <span className="sent">
                            {m.kind === 'question' ? 'Asked ' : 'To '}
                            {m.target === s.me ? 'you' : name(s, m.target)}
                          </span>
                        ) : null}
                        <button onClick={() => inspect(m)} className="sent" title="Message details">
                          {m.receipts.length === 1
                            ? delivery[state] || 'Stored'
                            : m.receipts.filter((r) => r.state !== 'pending').length +
                              ' / ' +
                              m.receipts.length +
                              ' receipts'}
                        </button>
                        <span className="space" />
                        <div className="row-tools">
                          {!m.parts && !m.clipped && (
                            <MessageTools
                              text={m.body}
                              raw={raw}
                              toggle={() => {
                                if (fold) expand([...collapsed, m.key])
                                toggle(m.key)
                              }}
                            />
                          )}
                          {canReply && (
                            <button
                              aria-label="Reply to message"
                              onClick={() => respond(m)}
                              title="Reply"
                            >
                              <Reply />
                            </button>
                          )}
                          <button
                            aria-label="Inspect message"
                            onClick={() => inspect(m)}
                            title="Message details"
                          >
                            <Info />
                          </button>
                        </div>
                      </div>
                      {m.parent && room.type !== 'lane' && (
                        <blockquote>
                          {m.parentKey && m.parentPreview ? (
                            <button
                              className="quote-link"
                              title="Show original message"
                              onClick={() => go('room', room.id, m.parentKey)}
                            >
                              {previewText(m.parentPreview)}
                            </button>
                          ) : (
                            'Original message unavailable'
                          )}
                        </blockquote>
                      )}
                      {showSubject && <div className="message-subject">{subject(m.subject)}</div>}
                      {m.parts ? (
                        <SharedReplies s={s} parts={m.parts} exact={m.body} />
                      ) : (
                        <div
                          className={'msg-text' + (fold ? ' folded' : '')}
                          data-quote-key={canReply ? m.key : undefined}
                        >
                          <MessageText
                            text={fold ? m.body.slice(0, 1500) : m.body || '(Empty message)'}
                            raw={raw}
                            compact={fold}
                          />
                        </div>
                      )}
                      <Attachments scope={s.scope} files={m.files} />
                      {long && !m.clipped && (
                        <button
                          className="link"
                          onClick={() =>
                            expand(
                              fold ? [...collapsed, m.key] : collapsed.filter((k) => k !== m.key),
                            )
                          }
                        >
                          {fold ? 'Show more' : 'Show less'}
                        </button>
                      )}
                      {m.clipped && (
                        <button className="link" onClick={() => read(m)}>
                          Read full message <ArrowUpRight />
                        </button>
                      )}
                      {m.claimedBy && <small>Claimed by {name(s, m.claimedBy)}</small>}
                      {s.dismissed.includes(m.key) && (
                        <button className="link" onClick={() => dismiss(m.key)}>
                          Restore request
                        </button>
                      )}
                      {open && (
                        <div className="prompt-tools hstack">
                          {canReply ? (
                            <button className="link" onClick={() => respond(m)}>
                              <Reply /> Reply
                            </button>
                          ) : (
                            <small>Waiting for you</small>
                          )}
                          <button className="quiet" onClick={() => dismiss(m.key)}>
                            <Archive /> Dismiss request
                          </button>
                        </div>
                      )}
                    </div>
                  </article>
                </div>
              )
            })}
            {page?.later && (
              <button className="load-more" disabled={loading} onClick={() => loadMore(true)}>
                {loading ? 'Loading…' : 'Load later messages'}
              </button>
            )}
          </div>
          {canWrite && room.type !== 'lane' && (
            <SelectionQuote
              history={scroll}
              rows={rows}
              onReply={(m, excerpt) => respond({ ...m, excerpt })}
            />
          )}
          {(newest || page?.later) && (
            <button className="latest" onClick={latest}>
              <ArrowDown /> Jump to latest
            </button>
          )}
          {(canWrite || (room.type === 'talk' && room.members.includes(s.me))) && (
            <Composer
              s={s}
              room={room}
              reply={reply}
              report={report}
              clear={() => {
                respond(undefined)
                latest()
              }}
              unreply={() => respond(undefined)}
              review={review}
            />
          )}
          {!canWrite && (
            <div className="listening">
              <LockKeyhole />{' '}
              {room.type === 'talk' && room.state !== 'open'
                ? roomState(room)
                : 'Observing · Only participants can post here.'}
              <span className="space" />
              {ids.length > 5 ? <small>Choose up to five in New message.</small> : null}
              {ids.length > 0 && (
                <button className="link" onClick={() => compose(ids.length > 5 ? [] : ids)}>
                  New message <ArrowUpRight />
                </button>
              )}
            </div>
          )}
        </div>
      </section>
      {narrow
        ? detailSheet && (
            <Modal title="Details" close={() => sheet(false)}>
              {inspector}
            </Modal>
          )
        : showPanel && inspector}
      {whole && <WholeMessage s={s} message={whole} close={() => read(undefined)} />}
      {selected && (
        <Details message={selected} s={s} close={() => inspect(undefined)} review={review} />
      )}
      {modal === 'add' && (
        <RoomInvite room={room} s={s} close={() => show(undefined)} review={review} />
      )}
      {modal === 'invite' && (
        <Modal title="Invite an owner" close={() => show(undefined)}>
          <p>Ask a session to take {room.title}. Ownership stays open until someone accepts.</p>
          {s.sessions.map((a) => (
            <button
              className="person"
              key={a.address}
              onClick={() =>
                review({ action: 'invite', to: [a.address], room: room.id }, () => show(undefined))
              }
            >
              <Face s={s} id={a.address} />
              <span>
                <b>{name(s, a.address)}</b>
                <small>{a.address}</small>
              </span>
              <UserPlus />
            </button>
          ))}
        </Modal>
      )}
      {modal === 'end' && (
        <Modal title="Close discussion" close={() => show(undefined)}>
          <p>
            Everyone in this room will receive the outcome. Start a new discussion to reopen the
            topic.
          </p>
          <textarea
            className="topic"
            data-focus
            placeholder="What was agreed? Who does what?"
            aria-label="Outcome"
            maxLength={32000}
            value={outcome}
            onChange={(e) => write(e.target.value)}
          />
          <div className="confirm">
            <button
              className="new"
              disabled={!outcome.trim()}
              onClick={() =>
                review({ action: 'close', room: room.id, body: outcome }, () => show(undefined))
              }
            >
              Review outcome <ArrowUpRight />
            </button>
          </div>
        </Modal>
      )}
    </>
  )
}

function RoomInvite({
  room,
  s,
  close,
  review,
}: Pick<Props, 'room' | 's' | 'review'> & { close: () => void }) {
  const [guest, choose] = useState('')
  const [body, write] = useState('')
  const [query, search] = useState('')
  const available = s.sessions.filter((a) => !room.members.includes(a.address))
  const matches = available.filter((a) => sessionMatches(a, query))
  const disabled = room.state === 'closed' || room.members.length >= 6
  return (
    <Modal title="Invite a session" close={close} wide>
      <p className="fine">
        The new participant will see the room name, your introduction and future messages in{' '}
        <strong>{title(s, room)}</strong>. Earlier messages and files stay with the original
        recipients.
      </p>
      {disabled ? (
        <p className="notice">This room is closed or full.</p>
      ) : !available.length ? (
        <Blank title="All selected sessions are here">
          Add another session to your workspace first.
        </Blank>
      ) : (
        <>
          {available.length > 5 && (
            <input
              className="topic"
              type="search"
              aria-label="Find a session"
              placeholder="Find a session…"
              value={query}
              onChange={(event) => search(event.target.value)}
            />
          )}
          <div className="recipient-picker">
            {matches.map((a) => (
              <Choice
                key={a.address}
                active={guest === a.address}
                onClick={() => choose(a.address)}
              >
                <Face s={s} id={a.address} size={28} />
                <div className="choice-copy">
                  <b>{name(s, a.address, false)}</b>
                  <small>
                    {a.provider} · {a.address.slice(-6)}
                  </small>
                </div>
              </Choice>
            ))}
            {!matches.length && <p>No matching sessions.</p>}
          </div>
        </>
      )}
      {(body || (!disabled && available.length > 0)) && (
        <label className="invitation-label">
          {disabled || !available.length
            ? 'Unsent introduction · Select the text to copy it.'
            : guest
              ? 'Introduce ' + name(s, guest) + ' to the room'
              : 'Introduction'}
          <textarea
            className="topic"
            aria-label="Introduction"
            readOnly={disabled || !available.length}
            value={body}
            onChange={(event) => write(event.target.value)}
            rows={4}
            maxLength={32000}
            placeholder="What are you working on together?"
          />
        </label>
      )}
      <div className="confirm">
        <button className="quiet" onClick={close}>
          Cancel
        </button>
        <button
          className="new"
          disabled={disabled || !body.trim() || !available.some((a) => a.address === guest)}
          onClick={() => review({ action: 'addMember', room: room.id, target: guest, body }, close)}
        >
          Review invitation <ArrowUpRight />
        </button>
      </div>
    </Modal>
  )
}
