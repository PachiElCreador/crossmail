import { useLayoutEffect, useRef, useState } from 'react'
import {
  ArrowUpRight,
  Bell,
  Columns3,
  GalleryHorizontal,
  Hash,
  Layers3,
  MessagesSquare,
  Search,
} from 'lucide-react'
import { type Navigate, type Snapshot, agent, name, peers, subject, title, snippet } from './api'
import { Face, Modal } from './Shared'

type Destination = {
  key: string
  title: string
  label: string
  detail?: string
  icon: React.ReactNode
  open: () => void
  order: number
}

function normalized(q: string) {
  return q.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
}

export function Jump({
  s,
  go,
  close,
  find,
}: {
  s: Snapshot
  go: Navigate
  close: () => void
  find: (q: string) => void
}) {
  const [query, write] = useState('')
  const [chosen, select] = useState('')
  const list = useRef<HTMLDivElement>(null)
  const q = normalized(query.trim())
  const items: Destination[] = []
  const add = (entry: Destination) => {
    const text = normalized(entry.title)
    const extra = normalized(entry.label + ' ' + (entry.detail ?? '') + ' ' + entry.key)
    const rank = !q
      ? 0
      : text === q
        ? 4
        : text.startsWith(q)
          ? 3
          : text.includes(q)
            ? 2
            : extra.includes(q) || normalized(entry.key) === q
              ? 1
              : -1
    if (rank !== -1) items.push({ ...entry, order: rank * 1e14 + entry.order })
  }

  for (const r of s.rooms) {
    const ids = peers(s, r)
    const peer = r.type === 'direct' && agent(s, ids[0])
    const direct = !!peer
    const kind = r.type === 'talk' ? 'Room' : r.type === 'lane' ? 'Lane' : 'Between agents'
    const detail = direct
      ? [
          peer.alias && peer.providerName,
          peer.paneName !== peer.name && peer.paneName,
          peer.folder,
          peer.address,
        ]
          .filter(Boolean)
          .join(' · ')
      : r.type === 'talk'
        ? ids.map((id) => name(s, id)).join(', ')
        : r.type === 'lane'
          ? 'Shared inbox'
          : r.last
            ? snippet(r.last)
            : 'Read only'
    const count = r.unread ? ' · ' + r.unread + ' unread' : ''
    add({
      key: r.id,
      title: direct ? name(s, peer.address, false) : title(s, r),
      label: (direct ? peer.provider : kind) + count,
      detail,
      icon: direct ? (
        <Face s={s} id={peer.address} size={30} bare />
      ) : r.type === 'talk' ? (
        <Hash />
      ) : r.type === 'lane' ? (
        <Layers3 />
      ) : (
        <MessagesSquare />
      ),
      order: r.last?.time || 0,
      open: () => go('room', r.id),
    })
  }
  for (const b of s.batches) {
    add({
      key: b.key,
      title: subject(b.subject),
      label: 'Compare replies',
      detail:
        b.answered +
        (b.answered === 1 ? ' reply' : ' replies') +
        ' · ' +
        b.to.map((id) => name(s, id)).join(', '),
      icon: <GalleryHorizontal />,
      order: b.at,
      open: () => go('compare', b.key),
    })
  }
  add({
    key: 'attention',
    title: 'Requests',
    label: '⌘3',
    icon: <Bell />,
    order: -1,
    open: () => go('attention'),
  })
  add({
    key: 'settings',
    title: 'Workspace',
    label: '⌘O',
    icon: <Columns3 />,
    order: -1,
    open: () => go('settings'),
  })
  items.sort((a, b) => b.order - a.order)
  const matches = items.slice(0, 40)
  matches.push({
    key: 'search',
    title: q ? 'Search messages for “' + query.trim() + '”' : 'Find messages',
    label: '⌘F',
    icon: <Search />,
    order: 0,
    open: () => find(query.trim()),
  })
  const index = Math.max(
    0,
    matches.findIndex((item) => item.key === chosen),
  )
  useLayoutEffect(() => {
    list.current?.children[index]?.scrollIntoView({ block: 'nearest' })
  }, [index, query])
  function jump(item: Destination) {
    close()
    item.open()
  }
  return (
    <Modal title="Jump to" close={close} wide>
      <div className="jump-box">
        <div className="jump-field">
          <Search />
          <input
            data-focus
            role="combobox"
            aria-label="Find a conversation"
            aria-expanded="true"
            aria-activedescendant={'jump-' + index}
            aria-autocomplete="list"
            aria-controls="destinations"
            value={query}
            maxLength={160}
            autoComplete="off"
            spellCheck={false}
            placeholder="Session, room, lane or comparison"
            onChange={(e) => {
              write(e.target.value)
              select('')
            }}
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing) return
              if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                e.preventDefault()
                select(
                  matches[
                    (index + (e.key === 'ArrowDown' ? 1 : -1) + matches.length) % matches.length
                  ].key,
                )
              }
              if (e.key === 'Enter' && !e.repeat) {
                e.preventDefault()
                jump(matches[index])
              }
            }}
          />
        </div>
        <div id="destinations" role="listbox" aria-label="Destinations" ref={list}>
          {matches.map((item, i) => (
            <div
              key={item.key}
              id={'jump-' + i}
              role="option"
              aria-selected={i === index}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => jump(item)}
            >
              <span>{item.icon}</span>
              <div title={item.detail || item.title}>
                <b>{item.title}</b>
                {item.detail && <small>{item.detail}</small>}
              </div>
              <small>{item.label}</small>
              {i === index && <ArrowUpRight />}
            </div>
          ))}
        </div>
        <div className="jump-foot">
          <span>{items.length > 40 ? 'First 40 results. Keep typing to narrow.' : s.project}</span>
          <span>↑ ↓ Navigate &nbsp; ↵ Open &nbsp; Esc Close</span>
        </div>
      </div>
    </Modal>
  )
}
