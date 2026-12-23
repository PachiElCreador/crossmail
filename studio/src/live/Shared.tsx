import { useEffect, useRef, useState, type ReactNode } from 'react'
import {
  ArrowUpRight,
  Check,
  ChevronDown,
  CircleAlert,
  LockKeyhole,
  UserRound,
  X,
} from 'lucide-react'
import { MessageText } from '../MessageText'
import { Portrait } from '../Profile'
import table from '../art/table.svg'
import {
  agent,
  direct,
  name,
  portrait,
  sessionState,
  tones,
  when,
  type Navigate,
  type Session,
  type SharedParts,
  type Snapshot,
} from './api'

export function Face({
  s,
  id,
  size = 34,
  bare = false,
}: {
  s: Snapshot
  id: string
  size?: number
  bare?: boolean
}) {
  const person = agent(s, id)
  const kind = portrait(id)
  if (bare && person) return <Portrait id={kind} variant={person.look} width={size} />
  return (
    <span
      className="avatar"
      style={{
        width: size,
        height: size,
        background: person ? tones[kind] + '18' : 'var(--active)',
      }}
    >
      {person ? (
        <Portrait id={kind} variant={person.look} width="80%" />
      ) : (
        <UserRound size={size * 0.6} />
      )}
    </span>
  )
}
export function Group({ s, ids }: { s: Snapshot; ids: string[] }) {
  return (
    <span className="mini-team">
      {ids.slice(0, 4).map((id) => (
        <Face key={id} s={s} id={id} bare size={30} />
      ))}
      {ids.length > 4 ? <small>+{ids.length - 4}</small> : null}
    </span>
  )
}
export function Table({ s, ids, speaking }: { s: Snapshot; ids: string[]; speaking?: string }) {
  return (
    <div className="roundtable" aria-hidden="true">
      <div>
        <img className="table-art" src={table} alt="" />
        <div className="table-team">
          {ids.map((id) => (
            <span key={id} data-speaking={id === speaking || undefined}>
              <Portrait id={portrait(id)} variant={agent(s, id)?.look} />
            </span>
          ))}
        </div>
      </div>
    </div>
  )
}
export function Modal({
  title,
  close,
  children,
  wide = false,
  locked = false,
}: {
  title: string
  close: () => void
  children: ReactNode
  wide?: boolean
  locked?: boolean
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const el = dialog.current!
    el.showModal()
    el.querySelector<HTMLElement>('[data-focus]')?.focus({ preventScroll: true })
    return () => el.close()
  }, [])
  return (
    <dialog
      ref={dialog}
      className={wide ? 'wide-modal' : ''}
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault()
        if (!locked) close()
      }}
    >
      <div className="modal">
        <div className="modal-top">
          <h2>{title}</h2>
          <span className="space" />
          <button type="button" disabled={locked} onClick={close} aria-label="Close">
            <X />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  )
}
export function ErrorLine({ children }: { children: ReactNode }) {
  return (
    <div className="notice" role="alert">
      <CircleAlert />
      <span>{children}</span>
    </div>
  )
}
export function Blank({
  title,
  children,
  action,
}: {
  title: string
  children?: ReactNode
  action?: ReactNode
}) {
  return (
    <div className="blank">
      <h2>{title}</h2>
      {children ? <p>{children}</p> : null}
      {action}
    </div>
  )
}
export function Info({ children }: { children: ReactNode }) {
  return (
    <p className="live-info">
      <LockKeyhole />
      {children}
    </p>
  )
}
export function Choice({
  active,
  children,
  onClick,
  disabled = false,
}: {
  active: boolean
  children: ReactNode
  onClick: () => void
  disabled?: boolean
}) {
  return (
    <button
      className="choice"
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-pressed={active}
    >
      {children}
      <span className="space" />
      <i>{active ? <Check /> : null}</i>
    </button>
  )
}
export function SessionInfo({ a }: { a: Session }) {
  return (
    <>
      <span className={'state-light ' + a.state} aria-hidden="true" />
      {a.provider} · {sessionState(a)}
    </>
  )
}
export function Who({ s, a, go }: { s: Snapshot; a: Session; go: Navigate }) {
  return (
    <button className="person" onClick={() => go('room', direct(a.address))} title={a.address}>
      <Face id={a.address} s={s} size={32} bare />
      <span>
        <b>{name(s, a.address, false)}</b>
        <small>
          <SessionInfo a={a} />
        </small>
      </span>
      <ArrowUpRight />
    </button>
  )
}
export function Time({ time, full = false }: { time: number; full?: boolean }) {
  return <time title={when(time, true)}>{when(time, full)}</time>
}
export function Option({
  label,
  value,
  onChange,
  items,
  disabled = false,
}: {
  label: string
  value: string
  onChange: (v: string) => void
  items: [string, string][]
  disabled?: boolean
}) {
  return (
    <label className="delivery">
      <span>{items.find((i) => i[0] === value)?.[1] || label}</span>
      <ChevronDown />
      <select
        aria-label={label}
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
      >
        {items.map(([key, name]) => (
          <option key={key} value={key}>
            {name}
          </option>
        ))}
      </select>
    </label>
  )
}

export function SharedReplies({
  s,
  parts,
  exact,
}: {
  s: Snapshot
  parts: SharedParts
  exact: string
}) {
  const [raw, show] = useState(false)
  return (
    <div className="shared-replies">
      {raw ? (
        <div className="msg-text">{exact}</div>
      ) : (
        <>
          <div className="msg-text">
            <MessageText text={parts.question} />
          </div>
          {parts.quotes.map((q) => (
            <section key={q.from} style={{ borderInlineStartColor: tones[portrait(q.from)] }}>
              <div className="hstack">
                <Face s={s} id={q.from} size={22} bare />
                <b title={q.from}>{name(s, q.from)}</b>
              </div>
              <div className="msg-text">
                <MessageText text={q.body} />
              </div>
            </section>
          ))}
        </>
      )}
      <button className="link" type="button" aria-pressed={raw} onClick={() => show(!raw)}>
        {raw ? 'Show formatted replies' : 'Show exact text'}
      </button>
    </div>
  )
}
