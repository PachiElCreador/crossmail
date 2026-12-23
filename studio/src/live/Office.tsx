import { useEffect, useRef, useState, type CSSProperties } from 'react'
import {
  ArrowUpRight,
  Check,
  ChevronLeft,
  ChevronRight,
  MessageCircleQuestion,
  Square,
  UserPlus,
  Users,
} from 'lucide-react'
import { Portrait } from '../Profile'
import { useMeeting } from '../meeting'
import floor from '../art/floor.svg'
import {
  direct,
  name,
  peers,
  plural,
  portrait,
  sessionState,
  snippet,
  title,
  tones,
  type Actions,
  type Remember,
  type Session,
  type Summary,
} from './api'
import { Blank, Group, Time, Who } from './Shared'

type OfficeProps = Pick<Actions, 's' | 'go'> & {
  compose: (addresses: string[]) => void
  setup: () => void
  deskPage?: number
  remember: Remember
}
type Exchange = {
  mask: number
  desks: Session[]
  messages: Summary[]
  actors: string[]
}
export function Office({ s, go, compose, setup, deskPage, remember }: OfficeProps) {
  const page = Math.min(deskPage || 0, Math.max(0, Math.ceil(s.sessions.length / 5) - 1))
  const switchPage = (desks: number) => remember({ desks })
  const [hover, show] = useState<string>()
  const [exchange, setExchange] = useState<Exchange>()
  const { worker, turn, playing, toggle } = useMeeting(
    exchange?.messages.length || 0,
    exchange?.mask || 0,
  )
  const [pop, notice] = useState<Summary>()
  const queued = useRef<Summary | undefined>(undefined)
  const last = useRef(s.activity.map((a) => a.key))
  const pages = Math.ceil(s.sessions.length / 5)
  const home = s.sessions.slice(page * 5, page * 5 + 5)
  const desks = exchange?.desks ?? home
  const rooms = s.rooms.filter((r) => r.count > 0)
  const current = exchange?.messages[turn]
  const openLanes = s.lanes.filter((l) => !l.owner && l.pending)
  const waiting = s.waitingCount + openLanes.length + s.outbox.length
  const live = s.sessions.filter((a) => a.observed).length

  useEffect(() => {
    if (playing || !exchange) return
    // Keep the same desks until the walk back finishes, including a mid-route stop.
    if (exchange.desks.every((_, i) => worker(i).posture === 'home')) {
      setExchange(undefined)
      if (queued.current) {
        notice(queued.current)
        queued.current = undefined
      }
    }
  })
  useEffect(() => {
    const newItem = s.activity.find((m) => !last.current.includes(m.key) && m.from !== s.me)
    last.current = s.activity.map((a) => a.key)
    if (!newItem || document.hidden) return
    if (playing || exchange) {
      queued.current = newItem
      return
    }
    const room = rooms.find((r) => r.id === newItem.room)
    if (!room) return
    if (
      room.type === 'talk' &&
      room.state === 'open' &&
      peers(s, room).length >= 2 &&
      peers(s, room).every((id) => home.some((a) => a.address === id))
    ) {
      const actors = peers(s, room)
      const mask = home.reduce((n, a, i) => (actors.includes(a.address) ? n | (1 << i) : n), 0)
      setExchange({ mask, desks: home, messages: [newItem], actors })
      notice(undefined)
      toggle()
    } else notice(newItem)
  }, [s.version])
  useEffect(() => {
    if (!pop) return
    const timer = window.setTimeout(() => notice(undefined), 6200)
    return () => clearTimeout(timer)
  }, [pop])

  const rightNow = rooms.slice(0, 6)
  const speaker = desks.findIndex((a) => a.address === (current ?? pop)?.from)
  const x = (107 + 148 * (speaker % 3)) / 4.8
  const bubbleStyle =
    speaker < 0
      ? {}
      : ({
          '--sender-x': x + 'cqw',
          '--sender-y': speaker > 2 ? '71%' : '39%',
          '--sender-color': tones[portrait(desks[speaker].address)],
        } as CSSProperties)
  return (
    <div className="overview">
      <section className="floor-plan">
        <div className="office-title">
          <span>
            {live > 0 ? <span className="live-dot" /> : null}
            {plural(s.sessions.length, 'session')} · {live ? live + ' in Herdr' : 'Mailbox view'}
          </span>
          {pages > 1 && (
            <div className="pages">
              <button
                disabled={!page || !!exchange}
                onClick={() => switchPage(page - 1)}
                aria-label="Previous desks"
              >
                <ChevronLeft />
              </button>
              {page + 1} / {pages}
              <button
                disabled={page >= pages - 1 || !!exchange}
                onClick={() => switchPage(page + 1)}
                aria-label="Next desks"
              >
                <ChevronRight />
              </button>
            </div>
          )}
          {playing && (
            <button onClick={toggle}>
              <Square /> Back to desks
            </button>
          )}
        </div>
        <div className={'floor' + (playing ? ' meeting' : '')}>
          <img src={floor} alt="A pixel art office at dusk with five desks and a meeting table." />
          {desks.map((a, i) => {
            const moving = exchange?.actors.includes(a.address)
            const { x, y, posture } = moving
              ? worker(i)
              : { x: 107 + 148 * (i % 3), y: i > 2 ? 211 : 124, posture: 'home' }
            const id = portrait(a.address)
            const label = name(s, a.address)
            return (
              <button
                key={a.address}
                className={
                  'worker ' +
                  posture +
                  (current?.from === a.address || pop?.from === a.address ? ' speaker' : '')
                }
                style={{ left: x / 4.8 + '%', top: y / 2.74 + '%', color: tones[id] }}
                aria-label={'Message ' + label}
                onClick={() => go('room', direct(a.address))}
                onFocus={() => show(a.address)}
                onBlur={() => show(undefined)}
                onMouseEnter={() => show(a.address)}
                onMouseLeave={() => show(undefined)}
              >
                {posture.startsWith('walking') && <span className="boots" aria-hidden="true" />}
                <Portrait id={id} variant={a.look} />
                {posture === 'home' && <span className="nameplate">{label}</span>}
                {hover === a.address && !playing && posture === 'home' && (
                  <span className={'profile column-' + (i % 3)}>
                    <b>{name(s, a.address, false)}</b>
                    <span>
                      {a.provider} · {sessionState(a)}
                    </span>
                    <small>{a.folder || a.address}</small>
                  </span>
                )}
              </button>
            )
          })}
          <button
            className="table-spot"
            onClick={() =>
              playing
                ? toggle()
                : s.sessions.length
                  ? compose(desks.map((a) => a.address))
                  : setup()
            }
          >
            <span>
              {playing
                ? 'Back to desks'
                : desks.length > 1
                  ? 'Meet here'
                  : s.sessions.length
                    ? 'Write here'
                    : 'Add sessions'}
            </span>
          </button>
          {current && exchange && (
            <button
              className={'meeting-caption voice' + speaker}
              onClick={() => go('room', current.room, current.key)}
            >
              <div>
                <b>{name(s, current.from)}</b>
                <small>New message</small>
              </div>
              <span role="status">{snippet(current)}</span>
            </button>
          )}
          {pop && !hover && (
            <button
              className={'meeting-caption incoming bubble' + (speaker >= 0 ? ' anchored' : '')}
              style={bubbleStyle}
              onClick={() => {
                notice(undefined)
                go('room', pop.room, pop.key)
              }}
            >
              <div>
                <b>{name(s, pop.from)}</b>
                <small>New message ↗</small>
              </div>
              <span role="status">{snippet(pop)}</span>
            </button>
          )}
        </div>
        <div className="team-list">
          <div className="workspace-row">
            <h2>Latest conversations</h2>
            <button className="link" onClick={() => go('messages')}>
              All messages <ChevronRight />
            </button>
          </div>
          {rightNow.map((r) => {
            const m = r.last!
            return (
              <button key={r.id} className="team-row" onClick={() => go('room', r.id)}>
                <span className="team-art">
                  <Group s={s} ids={r.members.length ? peers(s, r) : [m.from]} />
                </span>
                <span className="team-summary">
                  <b>{title(s, r)}</b>
                  <span>
                    {r.type === 'direct' && m.from !== s.me ? '' : name(s, m.from) + ' · '}
                    {snippet(m)}
                  </span>
                </span>
                <Time time={m.time} />
                <ChevronRight />
              </button>
            )
          })}
          {!rooms.length && (
            <Blank
              title="The office is ready"
              action={
                <button onClick={() => compose([])} className="link">
                  Write a message <ArrowUpRight />
                </button>
              }
            >
              New conversations will appear here.
            </Blank>
          )}
        </div>
      </section>
      <aside className="overview-side">
        <h2>
          Waiting for you <span>{waiting || ''}</span>
        </h2>
        {s.outbox.length > 0 && (
          <button className="decision" onClick={() => go('outbox')}>
            <MessageCircleQuestion />
            <span>
              <b>Check the outbox</b>
              {plural(s.outbox.length, 'send')} to review
              <strong>
                Review copies <ArrowUpRight />
              </strong>
            </span>
          </button>
        )}
        {s.waiting.slice(0, 3).map((m) => (
          <button key={m.key} className="decision" onClick={() => go('room', m.room, m.key)}>
            <MessageCircleQuestion />
            <span>
              <b>{name(s, m.from)}</b>
              {snippet(m)}
              <strong>
                Open message <ArrowUpRight />
              </strong>
            </span>
          </button>
        ))}
        {openLanes.slice(0, 2).map((l) => (
          <button key={l.address} className="decision" onClick={() => go('room', l.address)}>
            <UserPlus />
            <span>
              <b>{l.slug}</b>
              {plural(l.pending, 'item')} without an owner
              <strong>
                Review lane <ArrowUpRight />
              </strong>
            </span>
          </button>
        ))}
        {!waiting && !s.incomplete && (
          <p className="settled" role="status">
            <Check /> No open requests for you.
          </p>
        )}
        {(s.waiting.length > 3 || openLanes.length > 2) && (
          <button className="link" onClick={() => go('attention')}>
            All requests <ArrowUpRight />
          </button>
        )}
        {s.delegatedCount > 0 && (
          <button className="link peer-count" onClick={() => go('attention')}>
            {plural(s.delegatedCount, 'open request')} between agents <ArrowUpRight />
          </button>
        )}
        <h2 className="sessions-title">
          Sessions{' '}
          <button onClick={setup} className="quiet" aria-label="Manage sessions">
            <Users />
          </button>
        </h2>
        {s.sessions.map((a) => (
          <Who s={s} a={a} go={go} key={a.address} />
        ))}
        {!s.sessions.length && (
          <button className="link" onClick={setup}>
            Add sessions
          </button>
        )}
        {!!s.sent.length && (
          <button className="link sent-activity" onClick={() => go('attention')}>
            Following {plural(s.sentCount, 'request')} <ArrowUpRight />
          </button>
        )}
      </aside>
    </div>
  )
}
