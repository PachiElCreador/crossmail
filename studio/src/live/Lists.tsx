import { MessageText, MessageTools, Question, useOriginals } from '../MessageText'
import { previewText } from '../markdown'
import { useEffect, useState } from 'react'
import {
  ArrowLeft,
  ArrowUpRight,
  Check,
  ChevronRight,
  Clock3,
  Layers3,
  LockKeyhole,
  Plus,
  FilePenLine,
  RotateCcw,
} from 'lucide-react'
import {
  agent,
  call,
  delivery,
  explain,
  name,
  peers,
  plural,
  subject,
  snippet,
  title,
  when,
  type Actions,
  type Batch,
  type Draft,
  type Route,
  type Remember,
  type ReturnPath,
  type Snapshot,
  type Summary,
} from './api'
import { Blank, Face, Group, Modal, Time, Option } from './Shared'
import { Attachments } from './Attachments'
import { draftsFor, useDraftFlags } from './drafts'

type ListProps = Actions & { route: Route; remember: Remember; returnPath?: ReturnPath }
export function Messages({
  s,
  go,
  route,
  remember,
  compose,
}: ListProps & { compose: (ids: string[]) => void }) {
  const flags = useDraftFlags(s)
  const edits = draftsFor(s)
  const drafts = Array.from(flags).flatMap((form) => {
    const entry = edits[form]
    if (!entry) return []
    const room = s.rooms.find((r) => r.id === form)
    if (!room && !form.startsWith('new/')) return []
    const audience = entry.to?.map((id) => name(s, id)).join(', ')
    const label = room ? title(s, room) : audience || 'New message'
    const text =
      entry.title || entry.body || entry.files?.map((f) => f.name).join(', ') || 'Attachment'
    return [{ form, label, text, room }]
  })
  const { query, unread, filter } = route.list ?? {
    query: route.id ?? '',
    unread: false,
    filter: route.filter || 'All',
  }
  function refine(changes: Partial<NonNullable<Route['list']>>) {
    remember({ list: { query, unread, filter, ...changes } })
  }
  const [results, set] = useState<Summary[]>()
  const [failure, failed] = useState('')
  const [attempt, retry] = useState(0)
  const q = query.trim().toLocaleLowerCase()
  const tab = { Direct: 'direct', Rooms: 'talk', 'Between agents': 'pair', 'Work lanes': 'lane' }
  const allowed = s.rooms.filter(
    (r) =>
      (!unread || r.unread) && (filter === 'All' || tab[filter as keyof typeof tab] === r.type),
  )
  const rooms = allowed.filter(
    (r) => !q || [title(s, r), ...r.members].some((v) => v.toLocaleLowerCase().includes(q)),
  )
  const scope = allowed
    .map((r) => r.id)
    .sort()
    .join('|')
  useEffect(() => {
    set(undefined)
    failed('')
  }, [query, s.scope, scope])
  useEffect(() => {
    if (!q || failure) return
    let current = true
    const timeout = window.setTimeout(() => {
      call<Summary[]>('search', { query: query.trim(), rooms: allowed.map((r) => r.id) }, s.scope)
        .then((rows) => {
          if (current) set(rows)
        })
        .catch((error) => {
          if (current) failed(explain(error))
        })
    }, 180)
    return () => {
      current = false
      clearTimeout(timeout)
    }
  }, [query, s.scope, s.version.split(':')[1], scope, attempt, failure])
  const batches = s.batches.filter((b) => !q || b.subject.toLocaleLowerCase().includes(q))
  return (
    <div className="work mail-list">
      <h1>Messages</h1>
      <div className="filters">
        <input
          id="find"
          type="search"
          aria-label="Search messages"
          placeholder="Search messages, topics or sessions"
          maxLength={160}
          value={query}
          onChange={(e) => refine({ query: e.target.value })}
        />
        <button aria-pressed={unread} onClick={() => refine({ unread: !unread })}>
          Unread
        </button>
      </div>
      <div className="filter-tabs">
        {['All', 'Direct', 'Rooms', 'Between agents', 'Work lanes'].map((k) => (
          <button key={k} aria-pressed={filter === k} onClick={() => refine({ filter: k })}>
            {k}
          </button>
        ))}
      </div>
      {drafts.length > 0 && !unread && filter === 'All' && !q && (
        <section className="draft-list">
          <h2>Drafts</h2>
          {drafts.map(({ form, label, text, room }) => (
            <button
              key={form}
              className="result"
              onClick={() =>
                room ? go('room', room.id) : compose(form.slice(4).split('/').filter(Boolean))
              }
            >
              <FilePenLine />
              <div>
                <b>{label}</b>
                <p>{previewText(text.slice(0, 150))}</p>
              </div>
              <small>Continue writing</small>
              <ChevronRight />
            </button>
          ))}
        </section>
      )}
      {batches.length && !unread && filter === 'All' ? (
        <section className="batch-list">
          <h2>Compare replies</h2>
          {batches.map((b) => (
            <button className="batch-item" key={b.key} onClick={() => go('compare', b.key)}>
              <Group s={s} ids={b.to} />
              <span>
                <b>{subject(b.subject)}</b>
                <small>
                  {when(b.at, true)} · {b.table ? 'Room created' : 'Asked separately'}
                </small>
              </span>
              <em>
                {b.answered} / {b.to.length}
              </em>
              <ChevronRight />
            </button>
          ))}
        </section>
      ) : null}
      {rooms.length ? <h2>Conversations</h2> : null}
      {rooms.map((r) => {
        const ids = peers(s, r)
        return (
          <button className="result" key={r.id} onClick={() => go('room', r.id)}>
            {r.type === 'lane' ? (
              <Layers3 />
            ) : r.type === 'direct' ? (
              <Face s={s} id={ids[0]} />
            ) : (
              <Group s={s} ids={ids} />
            )}
            <div>
              <b>{title(s, r)}</b>
              <p>
                {r.last
                  ? (r.type === 'direct' && r.last.from !== s.me
                      ? ''
                      : name(s, r.last.from) + ' · ') + snippet(r.last)
                  : 'No messages yet'}
              </p>
            </div>
            {r.type === 'pair' || (r.type === 'talk' && !r.members.includes(s.me)) ? (
              <small>Observing</small>
            ) : null}
            {r.unread > 0 ? <i title={plural(r.unread, 'unread message')} /> : null}
            {r.last ? <Time time={r.last.time} /> : null}
          </button>
        )
      })}
      {q && (
        <section className="search-results">
          <h2>Matching messages</h2>
          {failure ? (
            <div className="notice" role="alert">
              {failure}
              <button
                className="link"
                onClick={() => {
                  failed('')
                  retry(attempt + 1)
                }}
              >
                Search again
              </button>
            </div>
          ) : results === undefined ? (
            <p role="status">Searching selected conversations…</p>
          ) : (
            results
              .filter((m) => allowed.some((r) => r.id === m.room))
              .map((m) => (
                <Line key={m.key} s={s} item={m} open={() => go('room', m.room, m.key)} />
              ))
          )}
          {results?.length === 0 && <p>No matching messages in the current workspace.</p>}
          {results?.length === 100 && (
            <p>Showing the latest 100 matches. Narrow the search to see older results.</p>
          )}
        </section>
      )}
      {!rooms.length && !q && (
        <Blank
          title={unread ? 'Nothing unread' : 'No conversations here yet'}
          action={
            <button
              className="link"
              onClick={() => {
                refine({ filter: 'All', unread: false })
              }}
            >
              Show all conversations
            </button>
          }
        />
      )}
    </div>
  )
}

function Line({ s, item, open }: { s: Snapshot; item: Summary; open: () => void }) {
  const r = s.rooms.find((r) => r.id === item.room)!
  return (
    <button className="result" onClick={open}>
      <Face id={item.from} s={s} />
      <div>
        <b>
          {r.type === 'pair'
            ? name(s, item.from) + ' → ' + name(s, item.to)
            : r.type === 'direct' && item.from !== s.me
              ? title(s, r)
              : name(s, item.from) + ' · ' + title(s, r)}
        </b>
        <p>{snippet(item)}</p>
      </div>
      <small>{delivery[item.receipts[0]?.state]}</small>
      <Time time={item.time} />
    </button>
  )
}

export function Attention({ s, go, review, report }: Actions) {
  const waiting = s.lanes.filter((l) => !l.owner && l.pending)
  const [saved, show] = useState<Pick<Draft, 'body' | 'files'>>()
  async function openSaved(key: string) {
    try {
      show(await call<Pick<Draft, 'body' | 'files'>>('savedMessage', { key }, s.scope))
    } catch (error) {
      report(explain(error))
    }
  }
  return (
    <div className="work queue-list">
      {saved && (
        <Modal title="Saved message" close={() => show(undefined)} wide>
          <p className="fine">
            Select the text to copy it. Check which copies arrived before sending again.
          </p>
          <div className="note review-body" tabIndex={0}>
            {saved.body}
          </div>
          <Attachments scope={s.scope} files={saved.files} />
        </Modal>
      )}
      <h1>Requests</h1>
      <p>Reading a request leaves it open. Replies, receipts and local reminders are separate.</p>
      {s.outbox.length > 0 && <h2>Outbox</h2>}
      {s.outbox.map((r) => (
        <section className="lane delivery-issue" key={r.key} role="alert">
          <div className="lane-title">
            <Clock3 />
            <Time time={r.at} full />
            <span className="space" />
            {!!r.to.length && (
              <small>
                {r.stored.length} / {r.to.length} copies verified
              </small>
            )}
          </div>
          <h2>{subject(r.subject)}</h2>
          <p>{r.error || 'Crossmail closed before this send was confirmed.'}</p>
          {r.to.map((id) => (
            <div className="workspace-row retry-state" key={id}>
              <span>{name(s, id)}</span>
              <small>{r.stored.includes(id) ? 'Stored' : 'Unverified'}</small>
            </div>
          ))}
          <div className="lane-end">
            {!!r.to.length && <button onClick={() => openSaved(r.key)}>View saved message</button>}
            <span className="space" />
            <button onClick={() => review({ action: 'retry', key: r.key })}>
              <RotateCcw /> Review and retry
            </button>
          </div>
        </section>
      ))}
      <h2>Waiting for you</h2>
      {s.waitingCount > s.waiting.length && (
        <p>
          Showing the latest {s.waiting.length} of {s.waitingCount} requests.
        </p>
      )}
      {s.waiting.map((m) => (
        <Line key={m.key} item={m} s={s} open={() => go('room', m.room, m.key)} />
      ))}
      {!s.waiting.length && !s.incomplete && (
        <p className="settled">
          <Check /> Nothing needs your reply.
        </p>
      )}
      {waiting.map((l) => (
        <button key={l.slug} className="result" onClick={() => go('room', l.address)}>
          <Layers3 />
          <div>
            <b>{l.slug}</b>
            <p>{l.pending} waiting for an owner</p>
          </div>
          <ChevronRight />
        </button>
      ))}
      <h2>Following</h2>
      {s.sentCount > s.sent.length && (
        <p>
          Showing the latest {s.sent.length} of {s.sentCount} requests.
        </p>
      )}
      {s.sent.map((m) => (
        <Line key={m.key} item={m} s={s} open={() => go('room', m.room, m.key)} />
      ))}
      {!s.sent.length && !s.incomplete && (
        <p className="settled">
          <Check /> No open questions or assignments from you.
        </p>
      )}
      {s.delegated.length > 0 && (
        <section className="peer-requests">
          <h2>Between agents · {s.delegatedCount}</h2>
          <p>
            Open in their mailboxes. A linked reply settles a question. Assignments stay open until
            the recipient closes them.
          </p>
          {s.delegatedCount > s.delegated.length && <p>Showing the latest {s.delegated.length}.</p>}
          {s.delegated.map((m) => (
            <Line key={m.key} item={m} s={s} open={() => go('room', m.room, m.key)} />
          ))}
        </section>
      )}
      {!s.outbox.length && !s.incomplete && <h2>Outbox</h2>}
      {!s.outbox.length && !s.incomplete && (
        <p className="settled">
          <Check /> Every approved send is accounted for in this selection.
        </p>
      )}
    </div>
  )
}

export function Lanes({ s, go, review }: Actions) {
  const [creating, show] = useState(false)
  const [slug, set] = useState('')
  return (
    <div className="work queue-list">
      <div className="workspace-row">
        <h1>Work lanes</h1>
        <button className="new" onClick={() => show(true)}>
          <Plus /> New lane
        </button>
      </div>
      <p>
        Leave notes for the next session that picks up an area of work. Private messages stay with
        their original recipients.
      </p>
      {s.lanes.map((l) => {
        const room = s.rooms.find((r) => r.id === l.address)
        return (
          <section key={l.slug} className="lane">
            <div className="lane-title">
              <Layers3 />
              <b>{l.slug}</b>
              <span className={'badge ' + (!l.owner ? 'unclaimed' : '')}>
                {l.owner ? name(s, l.owner) : 'Unassigned'}
              </span>
            </div>
            <h2>{room?.last ? snippet(room.last) : 'No messages yet'}</h2>
            <p>
              {l.pending} waiting · {l.claimed} in progress · {plural(room?.count || 0, 'message')}
            </p>
            <div className="lane-end">
              <small>Revision {l.version}</small>
              <span className="space" />
              <button onClick={() => go('room', l.address)}>
                Open lane <ArrowUpRight />
              </button>
            </div>
          </section>
        )
      })}
      {!s.lanes.length && (
        <Blank
          title="No lanes in this view"
          action={
            <button className="link" onClick={() => go('settings')}>
              Choose existing lanes <ArrowUpRight />
            </button>
          }
        >
          Add an existing lane or create a new one for ongoing work.
        </Blank>
      )}
      {creating && (
        <Modal title="New work lane" close={() => show(false)}>
          <p>Choose a stable name for the work. You can invite an owner after creating it.</p>
          <label>
            Lane name
            <input
              data-focus
              className="topic"
              aria-label="Lane name"
              placeholder="release-notes"
              maxLength={64}
              value={slug}
              onChange={(e) => set(e.target.value)}
            />
          </label>
          <p className="fine">Use 3 to 64 lowercase letters, numbers or internal hyphens.</p>
          <div className="confirm">
            <button
              className="new"
              disabled={!/^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$/.test(slug)}
              onClick={() => review({ action: 'createLane', slug }, () => show(false))}
            >
              Review lane <ChevronRight />
            </button>
          </div>
        </Modal>
      )}
    </div>
  )
}

export function Comparison({ s, route, go, review, remember, returnPath }: ListProps) {
  const [failure, failed] = useState('')
  const [attempt, retry] = useState(0)
  const [batch, set] = useState<Batch>()
  const { original, toggle } = useOriginals()
  type Selection = NonNullable<Route['comparison']>
  const currentSelection: Selection = route.comparison ?? {
    first: '',
    topic: '',
    picked: {},
    showing: {},
  }
  const { first, topic, picked, showing } = currentSelection
  const edit = (changes: Partial<Selection>) =>
    remember({ comparison: { ...currentSelection, ...changes } })
  useEffect(() => {
    if (failure) return
    let current = true
    call<Batch>('compare', { key: route.id }, s.scope)
      .then((b) => {
        if (current) set(b)
      })
      .catch((e) => {
        if (current) failed(explain(e))
      })
    return () => {
      current = false
    }
  }, [s.scope, s.version.split(':')[1], route.id, attempt, failure])
  if (failure)
    return (
      <Blank
        title="Couldn’t load replies"
        action={
          <button
            className="link"
            onClick={() => {
              failed('')
              retry(attempt + 1)
            }}
          >
            Reload comparison
          </button>
        }
      >
        {failure}
      </Blank>
    )
  if (!batch) return <Blank title="Opening comparison…" />
  const count = batch.rows.filter((row) => row.answers.length).length
  // A comparison may have changed while the user inspected a direct message.
  const quotes = batch.rows.flatMap((row) =>
    row.answers.filter((a) => a.id === picked[row.agent] && !a.clipped).map((a) => a.id),
  )
  return (
    <section className="compare">
      <div className="compare-page">
        <button className="compare-back" onClick={returnPath?.back || (() => go('messages'))}>
          <ArrowLeft /> {returnPath?.label || 'All messages'}
        </button>
        <div className="compare-meta">
          <b>
            <LockKeyhole />
            Asked separately
          </b>
          <span>
            {count} of {batch.to.length} replies · {when(batch.at, true)}
          </span>
        </div>
        <Question key={batch.key} text={batch.question} />
        {!!batch.files?.length && (
          <>
            <Attachments scope={s.scope} files={batch.files} />
            <div className="files-disclosure">
              Files stay in the original messages. Sharing replies sends text only.
            </div>
          </>
        )}
        <p>
          {batch.table
            ? 'Only selected answers were included in the room. Other replies stay in their original chats.'
            : 'Choose replies to discuss together. The original chats stay separate.'}
        </p>
        <div className="response-grid">
          {batch.rows.map((row) => {
            const id = row.agent
            const item =
              row.answers.find((a) => a.id === (showing[id] || picked[id])) || row.answers.at(-1)
            const included =
              !!item && (batch.table ? batch.shared.includes(item.id) : picked[id] === item.id)
            return (
              <section key={id} className="response" data-picked={included}>
                <div className="reply-author">
                  <Face s={s} id={id} bare size={41} />
                  <div>
                    <b>{name(s, id, false)}</b>
                    <small>{agent(s, id)?.provider}</small>
                  </div>
                  <div className="md-tools">
                    {item && (
                      <MessageTools
                        text={item.clipped ? undefined : item.body}
                        raw={original(item.key)}
                        toggle={() => toggle(item.key)}
                      />
                    )}
                    <button
                      title="Open direct conversation"
                      aria-label={'Open direct conversation with ' + name(s, id)}
                      onClick={() => go('room', row.room, item?.key)}
                    >
                      <ArrowUpRight />
                    </button>
                  </div>
                </div>
                {item ? (
                  <>
                    {row.answers.length > 1 && (
                      <select
                        className="inline-select"
                        aria-label={'Reply from ' + name(s, id)}
                        value={item.id}
                        onChange={(e) => {
                          edit({
                            showing: { ...showing, [id]: e.target.value },
                            picked: { ...picked, [id]: '' },
                          })
                        }}
                      >
                        {row.answers.map((a, i) => (
                          <option key={a.id} value={a.id}>
                            Reply {i + 1} · {when(a.time, true)}
                          </option>
                        ))}
                      </select>
                    )}
                    <div className="response-text" key={item.id}>
                      <MessageText text={item.body} raw={original(item.key)} />
                    </div>
                    {batch.table ? (
                      <small className="shared-marker">
                        {included ? 'Included in the room' : 'Kept separate'}
                      </small>
                    ) : item.clipped ? (
                      <small className="shared-marker">
                        Excerpt only. Open the original to read more.
                      </small>
                    ) : (
                      <label>
                        <input
                          type="checkbox"
                          checked={included}
                          onChange={() =>
                            edit({ picked: { ...picked, [id]: included ? '' : item.id } })
                          }
                        />
                        {included ? 'Included' : 'Include reply'}
                      </label>
                    )}
                  </>
                ) : (
                  <div className="pending-reply">
                    <Clock3 />
                    {delivery[row.state] || row.state} · No linked reply yet
                  </div>
                )}
              </section>
            )
          })}
        </div>
        {!batch.table && quotes.length > 0 && (
          <div className="share-options">
            <label>
              Room name
              <input
                className="topic"
                type="text"
                maxLength={160}
                value={topic}
                placeholder="Roundtable · date and time"
                onChange={(event) => edit({ topic: event.target.value })}
              />
            </label>
            <div>
              <span>First reply</span>
              <Option
                label="First reply"
                value={first || batch.to[0]}
                items={batch.to.map((id) => [id, name(s, id)])}
                onChange={(first) => edit({ first })}
              />
            </div>
          </div>
        )}
      </div>
      <div className="compare-footer">
        <span>
          {batch.table
            ? batch.pending
              ? 'Check the outbox for missing copies.'
              : 'Later replies stay in this comparison.'
            : quotes.length + ' selected'}
        </span>
        {batch.table ? (
          <button
            className="new"
            onClick={() => go(batch.pending ? 'outbox' : 'room', batch.table!)}
          >
            {batch.pending ? 'Check outbox' : 'Open room'}
            <ChevronRight />
          </button>
        ) : (
          <button
            disabled={!quotes.length}
            className="new"
            onClick={() =>
              review({
                action: 'share',
                batch: batch.key,
                quotes,
                target: first || batch.to[0],
                title: topic.trim(),
              })
            }
          >
            Bring to table <ChevronRight />
          </button>
        )}
      </div>
    </section>
  )
}
