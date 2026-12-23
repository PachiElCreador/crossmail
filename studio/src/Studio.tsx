import { MessageText, MessageTools, useOriginals } from './MessageText'
import { previewText } from './markdown'
import { useEffect, useRef, useState } from 'react'
import {
  ArrowUp,
  ArrowUpRight,
  Check,
  ChevronDown,
  ChevronRight,
  CircleDot,
  Columns2,
  Columns3,
  Hash,
  Info,
  Inbox,
  LampDesk,
  Mail,
  Layers3,
  LockKeyhole,
  Menu,
  MessageSquare,
  PanelRight,
  Play,
  Reply,
  RotateCcw,
  Square,
  SquarePen,
  UserRound,
  Users,
  X,
} from 'lucide-react'
import {
  agents,
  askSeparately,
  openTable,
  responses,
  sampleReply,
  teams,
  initialDemo,
  lanes,
  modes,
  people,
  post,
  type Demo,
  type Message,
  type Mode,
  type Page,
  type Room,
} from './data'
import { StudioMark } from './Theme'
import { SettingsButton, StudioFrame } from './Settings'
import roomArt from './art/room.svg'
import searchArt from './art/search.svg'
import { Looks, Portrait, styles } from './Profile'
import { Compare, Table } from './Comparison'
import { Overview } from './Overview'
import './studio.css'

function Avatar({ id, size = 34 }: { id: number; size?: number }) {
  const a = agents[id]
  return (
    <span
      className="avatar"
      style={{ width: size, height: size, background: a ? a.color + '18' : 'var(--active)' }}
    >
      {a ? <Portrait width="78%" id={id} /> : <UserRound size={size * 0.58} />}
    </span>
  )
}

function Office({
  visit,
  room,
  answered,
}: {
  visit: (id: number) => void
  room: Room
  answered: boolean
}) {
  const csv = room.id === 'export'
  const [step, setStep] = useState(0)
  const [hover, setHover] = useState<number | null>(null)
  const speaking = room.messages[step]
  const route = step === 3 ? 'return' : 'outward'
  useEffect(() => {
    if (!step) return
    const timeout = window.setTimeout(() => setStep(step < 3 ? step + 1 : 0), 3100)
    return () => window.clearTimeout(timeout)
  }, [step])
  return (
    <section className="office-section">
      <div className="office-title">
        <span>
          <span className="live-dot" /> {room.members.length} sessions
        </span>
        {csv && (
          <button onClick={() => setStep(step ? 0 : 1)}>
            {step ? <Square /> : <Play />}
            {step ? 'Stop replay' : 'Replay exchange'}
          </button>
        )}
      </div>
      <div className="scene">
        <div className="room-art">
          <img
            src={csv ? roomArt : searchArt}
            alt="The team at their workstations overlooking the city at dusk."
          />
          {room.members.map((i, j) => (
            <span key={i} style={{ left: ((csv ? 92 + 148 * j : 115 + 250 * j) + 1) / 4.8 + '%' }}>
              <Portrait id={i} />
            </span>
          ))}
        </div>
        {room.members.map((i, position) => {
          const a = agents[i]
          return (
            <button
              key={a.handle}
              className={step === i + 1 ? 'desk speaking' : 'desk'}
              style={{ left: (csv ? 92 + 148 * i : 115 + 250 * position) / 4.8 + '%' }}
              onClick={() => visit(i)}
              aria-label={'Message ' + a.name}
              onMouseEnter={() => setHover(i)}
              onMouseLeave={() => setHover(null)}
              onFocus={() => setHover(i)}
              onBlur={() => setHover(null)}
            >
              <span>
                <i style={{ background: a.color }} />
                {a.name}
              </span>
            </button>
          )
        })}
        {hover !== null && !step && (
          <aside className={'tip pos' + (csv ? hover : hover === 3 ? 0 : 2)}>
            <b>
              {agents[hover].name} · {agents[hover].provider}
            </b>
            <span>{agents[hover].folder}</span>
            <small>
              {hover === 3 && answered ? 'Answered' : agents[hover].status} · Open direct chat ↗
            </small>
          </aside>
        )}
        {step > 0 && (
          <span
            key={'route' + step}
            className={'route ' + route}
            aria-hidden="true"
            style={{ left: [0, 22, 53, 84][step] + '%' }}
          >
            <Mail />
          </span>
        )}
        {step > 0 && (
          <aside key={step} className={'bubble pos' + speaking.author} role="status">
            <b>{agents[speaking.author].name}</b>
            <span>{previewText(speaking.text)}</span>
          </aside>
        )}
      </div>
    </section>
  )
}

type Draft = { text: string; mode: Mode; reply?: Message }

function Composer({
  room,
  privateCopies = false,
  previous,
  saveDraft,
  send,
  reply,
  cancel,
}: {
  room: Room
  send: (text: string, mode: Mode) => void
  reply?: Message
  privateCopies?: boolean
  previous?: Draft
  saveDraft?: (text: string, mode: Mode) => void
  cancel: () => void
}) {
  const [mode, setMode] = useState<Mode>(previous?.mode ?? 'Next turn')
  const [text, setText] = useState(previous?.text ?? '')
  useEffect(() => {
    saveDraft?.(text, mode)
  }, [text, mode, saveDraft])
  const box = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    if (reply) box.current?.focus()
  }, [reply])
  const submit = () => {
    if (!text.trim()) return
    send(text.trim(), mode)
    setText('')
    setMode('Next turn')
  }
  return (
    <div className="composer">
      {reply && (
        <div className="quoting">
          <Reply />
          <span>{previewText(reply.text)}</span>
          <button aria-label="Cancel reply" onClick={cancel}>
            <X />
          </button>
        </div>
      )}
      <textarea
        ref={box}
        aria-label="Message"
        rows={2}
        maxLength={2400}
        value={text}
        placeholder={
          room.members.length > 1
            ? privateCopies
              ? 'Write once for each recipient…'
              : 'Message everyone in ' + room.title + '…'
            : 'Message ' + room.title + '…'
        }
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault()
            submit()
          }
        }}
      />
      <div className="compose-foot">
        <span className="audience" title={people(room.members)}>
          {room.members.length === 1 ? <LockKeyhole /> : <Users />}
          {room.members.length === 1
            ? 'Direct'
            : privateCopies
              ? room.members.length + ' direct messages'
              : 'All ' + room.members.length + ' agents'}
        </span>
        <div className="space" />
        <label className="delivery">
          {mode}
          <ChevronDown />
          <select
            aria-label="Delivery preference"
            value={mode}
            onChange={(e) => setMode(e.target.value as Mode)}
          >
            {modes.map((m, i) => (
              <option key={m} value={m}>
                {m}
                {[' · Wait for work', ' · Quiet update'][i]}
              </option>
            ))}
          </select>
        </label>
        <button
          className="submit"
          aria-label="Send simulated message"
          disabled={!text.trim()}
          onClick={submit}
        >
          <ArrowUp />
        </button>
      </div>
    </div>
  )
}

function Conversation({
  room,
  answered,
  drafts,
  send,
  inspect,
  demo,
  compare,
}: {
  demo: Demo
  compare: (id: string) => void
  room: Room
  answered: boolean
  drafts: Map<string, Draft>
  send: (text: string, mode: Mode, reply?: string) => void
  inspect: (m: Message) => void
}) {
  const { original, toggle } = useOriginals()
  const previous = drafts.get(room.id)
  const [reply, setReply] = useState<Message | undefined>(() =>
    previous
      ? previous.reply
      : room.id === 'search' && !answered
        ? room.messages.find((m) => m.id === 'accent')
        : undefined,
  )
  const bottom = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (room.messages.at(-1)?.audience) bottom.current?.scrollIntoView({ block: 'nearest' })
  }, [room.messages])
  const group = room.members.length > 1
  return (
    <section className="conversation">
      <div className="thread-top">
        {group ? <Hash /> : <LockKeyhole />}
        <h2>{room.title}</h2>
        <div className="space" />
        <span>{group ? people(room.members) : 'Private conversation'}</span>
      </div>
      <div className="history" aria-label="Message history" aria-live="polite">
        {room.messages.map((m) => {
          const a = agents[m.author]
          const linked =
            !group && demo.comparisons.find((c) => c.copies.some((item) => item.question === m.id))
          const quoted = room.messages.find((q) => q.id === m.reply)
          return (
            <article className="msg" key={m.id}>
              <Avatar id={m.author} />
              <div className="msg-body">
                <div className="by">
                  <b>{a?.name ?? 'You'}</b>
                  {a && <small>{a.provider}</small>}
                  <time>{m.time}</time>
                  {m.audience && <span className="sent">{m.urgency} · Simulated</span>}
                </div>
                {quoted && <blockquote>{previewText(quoted.text)}</blockquote>}
                <div className="msg-text">
                  <MessageText text={m.text} raw={original(m.id)} />
                </div>
                {m.quotes?.map((q) => (
                  <blockquote className="shared-quote" key={q.author}>
                    <b>{agents[q.author].name}</b>
                    <MessageText text={q.text} raw={original(m.id)} />
                  </blockquote>
                ))}
                {linked && (
                  <button className="compare-link" onClick={() => compare(linked.id)}>
                    <Columns2 />
                    Compare replies
                  </button>
                )}
              </div>
              <div className="row-tools">
                <MessageTools
                  raw={original(m.id)}
                  text={!m.quotes ? m.text : undefined}
                  toggle={() => toggle(m.id)}
                />
                <button title="Reply" aria-label="Reply" onClick={() => setReply(m)}>
                  <Reply />
                </button>
                <button
                  title="Message details"
                  aria-label="Message details"
                  onClick={() => inspect(m)}
                >
                  <Info />
                </button>
              </div>
            </article>
          )
        })}
        <div ref={bottom} />
      </div>
      <Composer
        previous={previous}
        saveDraft={(text, mode) => {
          if (text) drafts.set(room.id, { text, mode, reply })
          else drafts.delete(room.id)
        }}
        room={room}
        reply={reply}
        cancel={() => setReply(undefined)}
        send={(text, mode) => {
          send(text, mode, reply?.id)
          setReply(undefined)
        }}
      />
    </section>
  )
}

function Modal({
  close,
  title,
  children,
}: {
  close: () => void
  title: string
  children: React.ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const node = ref.current!
    node.showModal()
    return () => node.close()
  }, [])
  return (
    <dialog
      ref={ref}
      aria-label={title}
      onCancel={close}
      onClick={(e) => {
        if (e.target === ref.current) close()
      }}
    >
      <div className="modal">
        <div className="modal-top">
          <h2>{title}</h2>
          <div className="space" />
          <button aria-label="Close" onClick={close}>
            <X />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  )
}

function NewMessage({
  close,
  send,
}: {
  close: () => void
  send: (ids: number[], text: string, mode: Mode, topic: string, separate: boolean) => void
}) {
  const [selected, setSelected] = useState<number[]>([])
  const [separate, setSeparate] = useState(false)
  const [topic, setTopic] = useState('')
  const members = selected.slice().sort()
  return (
    <Modal title="New message" close={close}>
      <p>Choose the sessions that should receive your message.</p>
      {agents.map((a, i) => (
        <button
          className="choice"
          key={a.handle}
          aria-pressed={selected.includes(i)}
          onClick={() =>
            setSelected(selected.includes(i) ? selected.filter((id) => id !== i) : [...selected, i])
          }
        >
          <Avatar id={i} />
          <div className="session-info">
            <b>{a.name}</b>
            <small>{a.provider}</small>
          </div>
          <i>{selected.includes(i) && <Check />}</i>
        </button>
      ))}
      {members.length > 1 && (
        <select
          className="format"
          aria-label="Who sees replies"
          value={separate ? 'private' : 'shared'}
          onChange={(e) => setSeparate(e.target.value === 'private')}
        >
          <option value="shared">Talk together · shared room</option>
          <option value="private">Answer separately · individual messages</option>
        </select>
      )}
      {members.length > 1 && !separate && (
        <input
          aria-label="Topic"
          className="topic"
          placeholder="New room topic (optional)"
          value={topic}
          maxLength={64}
          onChange={(e) => setTopic(e.target.value)}
        />
      )}
      <div className="hint">
        {!members.length
          ? 'Select at least one recipient.'
          : members.length === 1
            ? 'Only ' + people(members) + ' will see this.'
            : separate
              ? 'Only you see each reply. Each agent gets a direct message.'
              : 'Shared conversation · ' + people(members)}
      </div>
      {members.length > 0 && (
        <Composer
          room={{
            members,
            id: 'new',
            title:
              members.length === 1
                ? people(members)
                : separate
                  ? 'separate chats'
                  : 'a shared chat',
            messages: [],
          }}
          cancel={() => {}}
          privateCopies={members.length > 1 && separate}
          send={(t, m) => send(members, t, m, topic.trim(), separate && members.length > 1)}
        />
      )}
      <small>Preview only. No agents will be contacted.</small>
    </Modal>
  )
}
function Context({
  room,
  looks,
  customize,
  visit,
  work,
}: {
  room: Room
  visit: (i: number) => void
  looks: number[]
  customize: (id: number, style: number) => void
  work: () => void
}) {
  const direct = room.members.length === 1 ? agents[room.members[0]] : undefined
  return (
    <aside className="context">
      <h3>{direct ? 'Session' : 'In this room'}</h3>
      {room.members.map((i) => (
        <button key={i} disabled={!!direct} className="person" onClick={() => visit(i)}>
          <Avatar id={i} size={38} />
          <span>
            <b>{agents[i].name}</b>
            <small>{agents[i].provider}</small>
          </span>
          {!direct && <ArrowUpRight />}
        </button>
      ))}
      {direct ? (
        <>
          <h3>Session avatar</h3>
          <div className="appearance">
            {styles.map((style, i) => (
              <button
                key={style}
                aria-label={style}
                aria-pressed={looks[room.members[0]] === i}
                title={style}
                onClick={() => customize(room.members[0], i)}
              >
                <Portrait id={room.members[0]} variant={i} width={32} />
              </button>
            ))}
          </div>
          <h3>Working directory</h3>
          <code>{direct.folder}</code>
          <h3>Assignment</h3>
          <p>{direct.task}</p>
          <h3>Sample address</h3>
          <code>{direct.handle}</code>
        </>
      ) : room.id === 'export' ? (
        <>
          <h3>Assignment</h3>
          <p>Preserve city names with commas when exporting a CSV.</p>
          <button className="task" onClick={work}>
            <span>
              <CircleDot /> In review <div className="space" />
              <ChevronRight />
            </span>
            <b>Check the release sample</b>
            <small>Assigned to {agents[0].name}</small>
          </button>
          <div className="fixture">
            <div>Sample row</div>
            <code>01,"Lima, Peru"</code>
            <span>
              <Check /> 12 tests passed
            </span>
          </div>
        </>
      ) : (
        <>
          <h3>Audience</h3>
          <p>Everyone listed here can see this conversation and its replies.</p>
        </>
      )}
      <div className="space" />
      <div className="context-foot">
        <Info />
        <span>
          Sample workspace
          <br />
          Messages stay in this preview.
        </span>
      </div>
    </aside>
  )
}

function Work({
  open,
  owner,
  assign,
  leaveNote,
  noteCount,
}: {
  open: (id: string) => void
  owner: number
  assign: () => void
  leaveNote: () => void
  noteCount: number
}) {
  return (
    <section className="work">
      <span className="eyebrow">ATLAS / 03</span>
      <h1>Work lanes</h1>
      <p>
        These assignments can outlive a session. Accepted work keeps its owner through a handoff.
      </p>
      {lanes.map((item) => {
        const lane =
          item.id === 'imports' && owner >= 0
            ? {
                ...item,
                agent: owner,
                state: 'Assigned',
                note: 'Verify tab-separated city names with the new owner.',
              }
            : item
        return (
          <article className="lane" key={lane.id}>
            <div className="lane-title">
              <Layers3 />
              <b>{lane.label}</b>
              <span className={'badge ' + lane.state.toLowerCase()}>{lane.state}</span>
            </div>
            <h2>{lane.task}</h2>
            <p>{lane.note}</p>
            <div className="lane-end">
              {lane.agent >= 0 ? (
                <>
                  <Avatar id={lane.agent} size={24} />
                  {agents[lane.agent].name}
                </>
              ) : (
                <>
                  <Inbox />
                  Waiting for an owner
                </>
              )}
              <div className="space" />
              {lane.room ? (
                <button onClick={() => open(lane.room)}>
                  Conversation <ChevronRight />
                </button>
              ) : (
                <button onClick={leaveNote}>
                  {noteCount ? 'View notes (' + noteCount + ')' : 'Leave a note'}
                  <ChevronRight />
                </button>
              )}
            </div>
            {lane.id === 'imports' && (
              <>
                {owner < 0 && (
                  <button className="assign-row" onClick={assign}>
                    Choose an owner <ChevronRight />
                  </button>
                )}
                <details className="handoff">
                  <summary>Ownership history</summary>
                  <p>
                    Import session closed before claiming the check.{' '}
                    {owner < 0
                      ? 'The task is still open.'
                      : 'You assigned the check to ' +
                        agents[owner].name +
                        '. Acceptance is pending.'}
                  </p>
                </details>
              </>
            )}
          </article>
        )
      })}
    </section>
  )
}

function List({
  demo,
  open,
  compare,
}: {
  demo: Demo
  open: (id: string) => void
  compare: (id: string) => void
}) {
  const [onlyUnread, setOnlyUnread] = useState(false)
  const [query, setQuery] = useState('')
  const batches = onlyUnread
    ? []
    : demo.comparisons.filter((c) =>
        responses(demo, c).some((r) =>
          [r.prompt.text, agents[r.agent].name, agents[r.agent].provider, r.answer?.text]
            .join(' ')
            .toLowerCase()
            .includes(query.toLowerCase()),
        ),
      )
  const rooms = demo.rooms.filter(
    (r) =>
      (!onlyUnread || r.messages.some((m) => demo.unread.includes(m.id))) &&
      [
        r.title,
        people(r.members),
        ...r.members.map((i) => agents[i].provider),
        ...r.messages.flatMap((m) => [m.text, ...(m.quotes?.map((q) => q.text) ?? [])]),
      ]
        .join(' ')
        .toLowerCase()
        .includes(query.toLowerCase()),
  )
  return (
    <section className="work">
      <span className="eyebrow">ATLAS</span>
      <h1>Messages</h1>
      <div className="filters">
        <input
          type="search"
          placeholder="Search people or messages"
          aria-label="Search messages"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <button aria-pressed={onlyUnread} onClick={() => setOnlyUnread(!onlyUnread)}>
          Unread
        </button>
      </div>
      {batches.length > 0 && (
        <section className="batch-list">
          <h2>Compare replies</h2>
          {batches.map((c) => {
            const rows = responses(demo, c)
            return (
              <button key={c.id} className="batch-item" onClick={() => compare(c.id)}>
                <span className="mini-team">
                  {rows.map((r) => (
                    <Portrait key={r.agent} id={r.agent} />
                  ))}
                </span>
                <span>
                  <b>{previewText(rows[0].prompt.text)}</b>
                  <small>
                    Request {c.number} · {people(rows.map((r) => r.agent))}
                  </small>
                </span>
                <em>
                  {rows.filter((r) => r.answer).length} / {rows.length}
                </em>
                <ChevronRight />
              </button>
            )
          })}
        </section>
      )}
      {batches.length > 0 && rooms.length > 0 && <h2>Conversations</h2>}
      {rooms.map((r) => {
        const last = r.messages.at(-1)!
        return (
          <button key={r.id} className="result" onClick={() => open(r.id)}>
            {r.members.length === 1 ? <Avatar id={r.members[0]} /> : <Hash />}
            <div>
              <b>{r.title}</b>
              <p>
                {agents[last.author]?.name ?? 'You'} · {previewText(last.text)}
              </p>
            </div>
            {r.messages.some((m) => demo.unread.includes(m.id)) && <i aria-label="Unread" />}
            <time>{last.time}</time>
          </button>
        )
      })}
      {!batches.length && !rooms.length && (
        <p>{query ? 'No matching conversations.' : 'You’ve read every conversation.'}</p>
      )}
    </section>
  )
}

let saved = initialDemo()

export function Studio() {
  const [demo, setDemo] = useState(saved)
  const [drafts] = useState(() => new Map<string, Draft>())
  const [comparison, setComparison] = useState(() =>
    new URLSearchParams(location.search).has('compare') ||
    location.pathname.toLowerCase().endsWith('/compare.html')
      ? demo.comparisons[0].id
      : '',
  )
  const batch = demo.comparisons.find((c) => c.id === comparison)
  const [page, setPage] = useState<Page>(comparison ? 'Messages' : 'Office')
  const [active, setActive] = useState(() =>
    !comparison && new URLSearchParams(location.search).get('team') === 'export' ? 'export' : '',
  )
  const [mobile, setMobile] = useState(false)
  const [side, setSide] = useState(true)
  const [modal, setModal] = useState<
    'assign' | 'sent' | 'lane' | 'compose' | 'details' | 'reset' | 'info' | null
  >(null)
  const [detail, inspect] = useState<Message>()
  const [sent, setSent] = useState('')
  const latest = demo.comparisons.find((c) => c.id === sent)
  const [draft, setDraft] = useState('')
  const [notice, setNotice] = useState(false)
  const room = demo.rooms.find((r) => r.id === active) ?? demo.rooms[0]
  const go = (p: Page, id = '') => {
    setPage(p)
    setComparison('')
    setMobile(false)
    setModal(null)
    setDraft('')
    setNotice(false)
    setActive(id)
    if (id) {
      const ids = demo.rooms.find((r) => r.id === id)?.messages.map((m) => m.id) ?? []
      setDemo((d) => ({ ...d, unread: d.unread.filter((m) => !ids.includes(m)) }))
    }
  }
  const open = (id: string) => go(teams.includes(id) ? 'Office' : 'Messages', id)
  const visit = (i: number) => open('dm' + i)
  const compare = (id: string) => {
    go('Messages')
    setComparison(id)
  }
  const close = () => {
    setModal(null)
    setNotice(false)
    setDraft('')
  }
  useEffect(() => {
    saved = demo
  }, [demo])
  useEffect(() => {
    document.title = 'Crossmail · ' + page
  }, [page])
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') setMobile(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  const showRoom = !!active
  const pages = [
    ['Office', LampDesk],
    ['Messages', MessageSquare],
    ['Work lanes', Layers3],
  ] as const
  const context = (
    <Context
      room={room}
      looks={demo.looks}
      customize={(id, style) =>
        setDemo((d) => ({ ...d, looks: d.looks.map((v, i) => (i === id ? style : v)) }))
      }
      visit={visit}
      work={() => go('Work lanes')}
    />
  )
  return (
    <Looks.Provider value={demo.looks}>
      <StudioFrame>
        {mobile && (
          <button className="scrim" onClick={() => setMobile(false)} aria-label="Dismiss menu" />
        )}
        <nav className={'rail ' + (mobile ? 'shown' : '')}>
          <div className="brand">
            <StudioMark />
            Crossmail<span>DEMO</span>
          </div>
          {pages.map(([title, Icon]) => (
            <button
              key={title}
              onClick={() => go(title)}
              className={page === title && !active ? 'current' : ''}
            >
              <Icon />
              {title}
              <div className="space" />
              {title === 'Messages' && demo.unread.length > 0 && <em>{demo.unread.length}</em>}
            </button>
          ))}
          <div className="channels">
            {[true, false].map((group) => (
              <section key={String(group)}>
                <h3>{group ? 'Rooms' : 'Direct messages'}</h3>
                {demo.rooms
                  .filter((r) => r.members.length > 1 === group)
                  .map((r) => (
                    <button
                      key={r.id}
                      className={active === r.id ? 'current' : ''}
                      onClick={() => open(r.id)}
                    >
                      {group ? <Hash /> : <Avatar id={r.members[0]} size={23} />}
                      <span>{r.title}</span>
                      {r.messages.some((m) => demo.unread.includes(m.id)) && (
                        <i aria-label="Unread" />
                      )}
                    </button>
                  ))}
              </section>
            ))}
          </div>
          <div className="rail-bottom">
            <SettingsButton onOpen={() => setMobile(false)} />
            <button onClick={() => setModal('reset')}>
              <RotateCcw />
              Reset demo
            </button>
          </div>
        </nav>
        <main>
          <header>
            <button
              className="mobile-only"
              aria-label="Open navigation"
              onClick={() => setMobile(true)}
            >
              <Menu />
            </button>
            <span className="project">
              <Columns3 /> Atlas <ChevronRight />
            </span>
            {active ? (
              <>
                <button onClick={() => go(page)}>{page}</button>
                <ChevronRight />
                <b className="session-title">{room.title}</b>
              </>
            ) : (
              <b>{batch ? 'Compare replies' : page}</b>
            )}
            <div className="space" />
            <button className="new" aria-label="New message" onClick={() => setModal('compose')}>
              <SquarePen />
              New message
            </button>
            {showRoom && (
              <button
                aria-label="Toggle details"
                className="toggle"
                onClick={() => {
                  if (matchMedia('(max-width:1130px)').matches) setModal('info')
                  else setSide(!side)
                }}
              >
                <PanelRight />
              </button>
            )}
          </header>
          <div className="panels">
            {showRoom ? (
              <>
                <div className="center">
                  {page === 'Office' && (
                    <Office
                      key={'art-' + room.id}
                      visit={visit}
                      room={room}
                      answered={demo.searchAnswered}
                    />
                  )}
                  {room.meeting && <Table members={room.members} />}
                  <Conversation
                    demo={demo}
                    compare={compare}
                    drafts={drafts}
                    answered={demo.searchAnswered}
                    room={room}
                    key={room.id}
                    inspect={(m) => {
                      inspect(m)
                      setModal('details')
                    }}
                    send={(t, m, r) => setDemo((d) => post(d, room, t, m, r))}
                  />
                </div>
                {side && context}
              </>
            ) : page === 'Office' ? (
              <Overview demo={demo} open={open} assign={() => setModal('assign')} />
            ) : page === 'Messages' ? (
              batch ? (
                <Compare
                  key={batch.id}
                  batch={batch}
                  demo={demo}
                  back={() => go('Messages')}
                  open={open}
                  simulate={(agent, text) => setDemo((d) => sampleReply(d, batch, agent, text))}
                  share={(selection) => {
                    const next = openTable(demo, batch.id, selection)
                    const table = next.comparisons.find((c) => c.id === batch.id)?.table
                    if (table) {
                      setDemo(next)
                      open(table)
                    }
                  }}
                />
              ) : (
                <List demo={demo} open={open} compare={compare} />
              )
            ) : (
              <Work
                owner={demo.importOwner}
                assign={() => setModal('assign')}
                open={open}
                leaveNote={() => setModal('lane')}
                noteCount={demo.laneNotes.length}
              />
            )}
          </div>
        </main>
        {modal === 'compose' && (
          <NewMessage
            close={close}
            send={(ids, text, mode, topic, separate) => {
              if (separate) {
                const next = askSeparately(demo, ids, text, mode)
                setDemo(next)
                setSent(next.comparisons[0].id)
                setModal('sent')
                return
              }
              const existing =
                ids.length === 1 ? demo.rooms.find((r) => r.id === 'dm' + ids[0]) : undefined
              const newRoom = existing ?? {
                id: 'group-' + (demo.sequence + 1),
                members: ids,
                title: topic || 'Group ' + (demo.sequence + 1),
                messages: [],
              }
              setDemo((d) => post(d, newRoom, text, mode))
              open(newRoom.id)
            }}
          />
        )}
        {modal === 'sent' && latest && (
          <Modal title="Sent separately" close={close}>
            <p>
              Each session received one simulated direct message. Open a conversation to see your
              copy.
            </p>
            {latest.copies.map(({ agent: i }) => (
              <button key={i} className="choice" onClick={() => visit(i)}>
                <Avatar id={i} />
                <div className="session-info">
                  <b>{agents[i].name}</b>
                  <small>{agents[i].provider}</small>
                </div>
                <ChevronRight />
              </button>
            ))}
            <div className="confirm">
              <button className="new" onClick={() => compare(latest.id)}>
                <Columns2 />
                Compare replies
              </button>
            </div>
          </Modal>
        )}
        {modal === 'assign' && (
          <Modal title="Assign CSV import" close={close}>
            <p>
              Choose who should check tab-separated files. Assigning work does not confirm
              acceptance.
            </p>
            {agents.map((a, i) => (
              <button
                key={a.handle}
                className="choice"
                onClick={() => {
                  setDemo((d) => ({ ...d, importOwner: i }))
                  go('Work lanes')
                }}
              >
                <Avatar id={i} />
                <div className="session-info">
                  <b>{a.name}</b>
                  <small>{a.provider}</small>
                </div>
                <ChevronRight />
              </button>
            ))}
          </Modal>
        )}
        {modal === 'lane' && (
          <Modal title="CSV import" close={close}>
            <p>
              Leave a note for the next owner of <code>lane:imports</code>.{' '}
              {demo.importOwner < 0
                ? 'This lane is unclaimed.'
                : 'Assigned to ' + agents[demo.importOwner].name + '. Acceptance is pending.'}
            </p>
            {demo.laneNotes.map((n, i) => (
              <div className="note" key={i}>
                <small>Pending · Simulated</small>
                <div>{n}</div>
              </div>
            ))}
            <form
              onSubmit={(e) => {
                e.preventDefault()
                if (!draft.trim()) return
                setDemo((d) => ({ ...d, laneNotes: [...d.laneNotes, draft.trim()] }))
                setNotice(true)
                setDraft('')
              }}
            >
              <textarea
                className="topic"
                rows={3}
                aria-label="Lane note"
                placeholder="What should the next owner know?"
                value={draft}
                onChange={(e) => {
                  setDraft(e.target.value)
                  setNotice(false)
                }}
                maxLength={1200}
              />
              <div className="confirm">
                <small role="status">
                  {notice ? 'Queued in this demo.' : 'No session will be woken.'}
                </small>
                <div className="space" />
                <button className="new" disabled={!draft.trim()}>
                  Queue note
                </button>
              </div>
            </form>
          </Modal>
        )}
        {modal === 'info' && (
          <Modal title={room.title} close={close}>
            {context}
          </Modal>
        )}
        {modal === 'details' && detail && (
          <Modal title="Message details" close={close}>
            <div className="detail-text">
              <MessageText text={detail.text} />
            </div>
            <dl>
              <dt>From</dt>
              <dd>{agents[detail.author]?.name ?? 'You · human'}</dd>
              {detail.quotes && (
                <>
                  <dt>Shared replies</dt>
                  <dd>{people(detail.quotes.map((q) => q.author))}</dd>
                </>
              )}
              <dt>Audience</dt>
              <dd>You, {people(room.members)}</dd>
              <dt>Conversation</dt>
              <dd>{room.title}</dd>
              <dt>Delivery</dt>
              <dd>
                {detail.urgency ?? 'Next turn'} ·{' '}
                {detail.audience ? 'Simulated only' : 'Sample history'}
              </dd>
              <dt>Reference</dt>
              <dd>
                <code>
                  atlas/{room.id}/{detail.id}
                </code>
              </dd>
            </dl>
            <small>There are no real delivery receipts in this preview.</small>
          </Modal>
        )}
        {modal === 'reset' && (
          <Modal title="Reset the sample workspace?" close={close}>
            <p>Your simulated messages will be removed from this preview.</p>
            <div className="confirm">
              <button onClick={close}>Cancel</button>
              <button
                className="new"
                onClick={() => {
                  drafts.clear()
                  setDemo(initialDemo())
                  go('Office')
                }}
              >
                Reset demo
              </button>
            </div>
          </Modal>
        )}
      </StudioFrame>
    </Looks.Provider>
  )
}
