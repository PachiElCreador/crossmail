import {
  useContext,
  useEffect,
  useLayoutEffect,
  useId,
  useRef,
  useState,
  type ComponentPropsWithoutRef,
  type RefObject,
} from 'react'
import {
  ArrowRight,
  ArrowUp,
  Check,
  ChevronRight,
  Info,
  LockKeyhole,
  Reply,
  Users,
  X,
} from 'lucide-react'
import { previewText } from '../markdown'
import { Writing } from '../preferences'
import { Choice, Face, Modal, Option, Table, SharedReplies } from './Shared'
import { Attachments, useFiles } from './Attachments'
import { useDraft } from './drafts'
import {
  agent,
  name,
  originalName,
  sessionMatches,
  peers,
  plural,
  title,
  type Envelope,
  type Kind,
  type Level,
  type Message,
  type Review,
  type Room,
  type Snapshot,
} from './api'

// Size on actual wrapped lines. Keep the editor scrollable after the CSS cap
// and leave the insertion point alone while editing a long draft.
function DraftField({
  input,
  submit,
  mention,
  ...props
}: ComponentPropsWithoutRef<'textarea'> & {
  input?: RefObject<HTMLTextAreaElement | null>
  submit: () => void
  mention?: { s: Snapshot; ids: string[]; choose: (id: string, text: string) => void }
}) {
  const { enterSends } = useContext(Writing)
  const own = useRef<HTMLTextAreaElement>(null)
  const ref = input ?? own
  const list = useId()
  const [query, suggest] = useState<{ start: number; end: number; text: string }>()
  const [index, highlight] = useState(0)
  const choices =
    query && mention
      ? mention.s.sessions.filter(
          (a) => mention.ids.includes(a.address) && sessionMatches(a, query.text),
        )
      : []
  const selected = index % (choices.length || 1)
  function pick(id: string) {
    const el = ref.current
    if (!query || !mention || !el || !mention.ids.includes(id)) return
    const nameTag = '@' + name(mention.s, id) + ' '
    const next = el.value.slice(0, query.start) + nameTag + el.value.slice(query.end)
    if (next.length > el.maxLength) return
    const caret = query.start + nameTag.length
    mention.choose(id, next)
    suggest(undefined)
    requestAnimationFrame(() => {
      if (ref.current === el) {
        el.focus()
        el.setSelectionRange(caret, caret)
      }
    })
  }
  function match(el: HTMLTextAreaElement) {
    if (!mention || el.selectionStart !== el.selectionEnd) return suggest(undefined)
    const end = el.selectionStart
    const found = el.value.slice(0, end).match(/(?:^|\s)@([^\s@]{0,60})$/u)
    highlight(0)
    suggest(found ? { start: end - found[1].length - 1, end, text: found[1] } : undefined)
  }
  useLayoutEffect(() => {
    const field = ref.current
    if (!field || CSS.supports('field-sizing', 'content')) return
    let lastWidth = 0
    const fit = () => {
      lastWidth = field.clientWidth
      const top = field.scrollTop
      field.style.height = '0'
      field.style.height = field.scrollHeight + 'px'
      field.scrollTop = top
    }
    fit()
    const observer = new ResizeObserver(() => {
      if (lastWidth !== field.clientWidth) fit()
    })
    observer.observe(field)
    return () => observer.disconnect()
  }, [props.value, ref])
  return (
    <div className="editor-field">
      {mention && choices.length > 0 && (
        <div className="mention-menu" id={list} role="listbox" aria-label="Choose who replies">
          <small>Choose who replies · Everyone here can read</small>
          {choices.map((a, i) => (
            <button
              type="button"
              role="option"
              id={list + '-' + i}
              aria-selected={selected === i}
              tabIndex={-1}
              key={a.address}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => pick(a.address)}
            >
              <Face s={mention.s} id={a.address} size={24} />
              <b>{name(mention.s, a.address, false)}</b>
              <small>
                {a.provider} · {a.address.slice(-6)}
              </small>
            </button>
          ))}
        </div>
      )}
      <textarea
        ref={ref}
        {...props}
        aria-autocomplete={mention ? 'list' : undefined}
        aria-controls={choices.length ? list : undefined}
        aria-activedescendant={choices.length ? list + '-' + selected : undefined}
        onChange={(e) => {
          props.onChange?.(e)
          match(e.currentTarget)
        }}
        onBlur={() => suggest(undefined)}
        onClick={(e) => match(e.currentTarget)}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing || e.nativeEvent.keyCode === 229) return
          if (choices.length && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
            if (['ArrowUp', 'ArrowDown', 'Enter', 'Tab', 'Escape'].includes(e.key)) {
              e.preventDefault()
              if (e.key === 'Escape') suggest(undefined)
              else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
                const next =
                  (selected + choices.length + (e.key === 'ArrowUp' ? -1 : 1)) % choices.length
                highlight(next)
                document.getElementById(list + '-' + next)?.scrollIntoView({ block: 'nearest' })
              } else if (!e.repeat) pick(choices[selected].address)
              return
            }
            if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) suggest(undefined)
          }
          if (e.key !== 'Enter' || e.altKey) return
          if (e.metaKey || e.ctrlKey || e.shiftKey !== enterSends) {
            e.preventDefault()
            if (!e.repeat) submit()
          }
        }}
      />
    </div>
  )
}

export function Delivery({
  level,
  setLevel,
  kind,
  setKind,
  lane = false,
  fixed = false,
}: {
  level: Level
  setLevel: (v: Level) => void
  kind: Kind
  setKind: (v: Kind) => void
  lane?: boolean
  fixed?: boolean
}) {
  return (
    <>
      {!fixed && (
        <Option
          label="Message type"
          value={kind}
          onChange={(k) => setKind(k as Kind)}
          items={[
            ['message', 'Message'],
            ['question', 'Question'],
            ['dispatch', 'Assignment'],
          ]}
        />
      )}
      {lane ? (
        <span>On resume</span>
      ) : (
        <Option
          label="Delivery"
          value={level}
          onChange={(v) => setLevel(v as Level)}
          items={[
            ['next-turn', 'Next turn'],
            ['fyi', 'FYI'],
          ]}
        />
      )}
    </>
  )
}

export function NewMessage({
  s,
  initial,
  close,
  review,
  report,
}: {
  report: (m: string) => void
  s: Snapshot
  initial: string[]
  close: () => void
  review: Review
}) {
  const { quietDelivery } = useContext(Writing)
  const form = 'new/' + initial.join('/')
  const { draft, change, clear, flush, saving } = useDraft(
    s,
    form,
    { body: '', to: initial, urgency: quietDelivery ? 'fyi' : 'next-turn' },
    report,
  )
  const {
    to = initial,
    separate = false,
    urgency: level = 'next-turn',
    kind = 'message',
    title: topic = '',
    body,
  } = draft
  const select = (to: string[]) => change({ to })
  const split = (separate: boolean) => change({ separate })
  const setLevel = (urgency: Level) => change({ urgency })
  const setKind = (kind: Kind) => change({ kind })
  const [query, search] = useState('')
  const multiple = to.length > 1,
    room = multiple && !separate
  // A discussion is scoped to the operator AND the selected addresses.
  // Another group's transcript (or a closed room) must never be reused.
  const matches = room
    ? s.rooms.filter(
        (r) =>
          r.type === 'talk' &&
          r.state !== 'closed' &&
          r.members.includes(s.me) &&
          r.members.length === to.length + 1 &&
          to.every((member) => r.members.includes(member)),
      )
    : []
  // Prefer the live discussion. If it paused, the most recent room can resume.
  const existing = matches.find((r) => r.state === 'open') ?? matches[0]
  const uploads = useFiles(s.scope, form, draft, change)
  const enabled = to.length > 0 && uploads.ready
  const submit = async () => {
    if (enabled) {
      if (!(await flush())) return
      review(
        {
          form,
          action: existing ? 'say' : room ? 'room' : multiple ? 'separate' : 'direct',
          room: existing ? existing.id : undefined,
          target: existing ? to[0] : undefined,
          to,
          kind,
          urgency: level,
          title: topic.trim(),
          files: draft.files,
          body,
        },
        () => {
          if (clear(true)) close()
        },
      )
    }
  }
  const contacts = s.sessions.filter((a) => sessionMatches(a, query))
  return (
    <Modal title="New message" close={close} wide locked={uploads.busy}>
      <div className="workspace-row">
        <h3>Send to</h3>
        <small>{to.length} of 5 selected</small>
      </div>
      {s.sessions.length > 6 && (
        <input
          aria-label="Find recipients"
          type="search"
          className="topic"
          placeholder="Find a session"
          value={query}
          onChange={(e) => search(e.target.value)}
        />
      )}
      <div className="recipient-picker">
        {contacts.map((a) => {
          const on = to.includes(a.address)
          return (
            <Choice
              key={a.address}
              active={on}
              disabled={!on && to.length >= 5}
              onClick={() => select(on ? to.filter((t) => t !== a.address) : [...to, a.address])}
            >
              <Face s={s} id={a.address} size={28} />
              <div className="choice-copy">
                <b>{name(s, a.address, false)}</b>
                <small>
                  {a.provider} · {originalName(a) ? originalName(a) + ' · ' : ''}
                  {a.address.slice(-6)}
                </small>
              </div>
            </Choice>
          )
        })}
        {!contacts.length && <small>No sessions match this search.</small>}
      </div>
      {multiple && (
        <>
          <div className="switcher mode" role="group" aria-label="Audience">
            <button aria-pressed={room} onClick={() => split(false)}>
              <Users />
              {existing ? 'Continue room' : 'New room'}
            </button>
            <button aria-pressed={separate} onClick={() => split(true)}>
              <LockKeyhole />
              Answer separately
            </button>
          </div>
          {existing ? (
            <p className="existing-room">
              <b>{existing.title}</b>
              <span>
                You’re already in this room with the same sessions. Everyone will see your message.
              </span>
            </p>
          ) : room ? (
            <>
              <input
                className="topic"
                aria-label="Room name"
                placeholder="Room name (optional)"
                maxLength={160}
                value={topic}
                onChange={(e) => change({ title: e.target.value })}
              />
              <p className="fine">
                Everyone here can read the discussion. Leave the name blank to use the date and
                time.
              </p>
            </>
          ) : (
            <p className="fine">
              Each session gets its own question. Compare replies before deciding what to share.
            </p>
          )}
        </>
      )}
      <div className="composer">
        {uploads.list}
        <DraftField
          aria-label="Message"
          mention={
            room
              ? {
                  s,
                  ids: to,
                  choose: (first, body) =>
                    change({ body, to: [first, ...to.filter((a) => a !== first)] }),
                }
              : undefined
          }
          placeholder={
            multiple && separate ? 'Ask the same question privately…' : 'Write a message…'
          }
          rows={4}
          maxLength={32000}
          value={body}
          onChange={(e) => change({ body: e.target.value })}
          submit={submit}
        />
        <div className="compose-foot">
          {uploads.button}
          {room ? (
            <>
              <span>{existing ? 'Ask' : 'First reply'}</span>
              <Option
                label={existing ? 'Ask to reply' : 'First reply'}
                value={to[0]}
                items={to.map((id) => [id, name(s, id)])}
                onChange={(first) => select([first, ...to.filter((id) => id !== first)])}
              />
            </>
          ) : (
            <Delivery
              level={level}
              setLevel={setLevel}
              kind={kind}
              setKind={setKind}
              fixed={multiple}
            />
          )}
          <span className="space" />
          <small>{body.length.toLocaleString()} / 32,000</small>
        </div>
      </div>
      <div className="confirm">
        {body || topic || draft.files?.length ? (
          <button
            disabled={uploads.busy}
            className="quiet"
            onClick={() => {
              clear()
              close()
            }}
          >
            Discard draft
          </button>
        ) : (
          <button className="quiet" onClick={close} disabled={uploads.busy}>
            Cancel
          </button>
        )}
        <span className="space" />
        <SaveStatus saving={saving} retry={flush} />
        <button disabled={!enabled} className="new" onClick={submit}>
          Review message <ChevronRight />
        </button>
      </div>
    </Modal>
  )
}

function SaveStatus({ saving, retry }: { saving: string; retry: () => void }) {
  if (saving === 'failed')
    return (
      <button className="link" onClick={retry}>
        Retry save
      </button>
    )
  return saving === 'local' ? <span className="saved-draft" hidden /> : null
}

const reviewNames = {
  direct: 'Review message',
  separate: 'Review separate questions',
  room: 'Review room',
  share: 'Share selected replies',
  say: 'Review room message',
  addMember: 'Review invitation',
  close: 'Close discussion',
  lane: 'Review lane message',
  createLane: 'Create a work lane',
  invite: 'Invite an owner',
  receipt: 'Confirm receipt',
}
const confirmNames = {
  direct: 'Send message',
  separate: 'Send separately',
  room: 'Create room and send',
  share: 'Create room and share',
  say: 'Send to room',
  addMember: 'Invite to room',
  close: 'Close and share outcome',
  lane: 'Leave in lane',
  createLane: 'Create lane',
  invite: 'Send invitation',
  receipt: 'Mark as received',
}
export function Confirm({
  s,
  draft,
  back,
  confirm,
  sending,
}: {
  s: Snapshot
  draft: Envelope
  back: () => void
  confirm: () => void
  sending: boolean
}) {
  const kind = draft.action
  const group = ['say', 'close', 'share', 'room', 'addMember'].includes(kind)
  const focus = draft.target ?? draft.to[0]
  const room = s.rooms.find((r) => r.id === draft.room)
  const question = kind === 'separate'
  const writing = !['createLane', 'receipt'].includes(kind)
  const target = group && kind !== 'close'
  return (
    <Modal
      title={draft.retry ? 'Review retry' : reviewNames[kind]}
      close={back}
      locked={sending}
      wide
    >
      {group && <Table s={s} ids={draft.to} />}
      {group && <h2 className="review-room">{draft.title || room?.title}</h2>}
      <p className="fine">
        {kind === 'createLane'
          ? 'A shared inbox that stays with the work, even if the session changes.'
          : kind === 'lane'
            ? 'The current and future owners of this lane can read your message.'
            : kind === 'receipt'
              ? 'Records that Crossmail received this message. The task remains open.'
              : question
                ? 'Each session gets a separate question. Their answers stay in their own threads.'
                : kind === 'share'
                  ? 'All original recipients will see the question and only the replies you selected below.'
                  : kind === 'addMember'
                    ? 'The new session will see the room name above, your introduction and future messages. Everyone here will receive this invitation.'
                    : group
                      ? 'Everyone listed below can read this message.'
                      : kind === 'invite'
                        ? 'This asks the session to take ownership. The lane stays unassigned until it does.'
                        : 'Only this session will receive your direct message.'}
      </p>
      {draft.ended ? (
        <p className="notice">
          This room has ended. Completing the missing copies will not reopen it.
        </p>
      ) : null}
      <div className="review-addresses">
        {draft.to.map((id) => (
          <div key={id} className="hstack">
            <Face s={s} id={id} size={28} />
            <div>
              <b>{name(s, id)}</b>
              {agent(s, id)?.alias && originalName(agent(s, id)!) && (
                <small className="source-name">{originalName(agent(s, id)!)}</small>
              )}
              <code>{id}</code>
            </div>
            <span className="space" />
            {draft.stored[id] ? (
              <small>
                <Check /> Stored
              </small>
            ) : target ? (
              <small>
                {id === focus
                  ? kind === 'addMember'
                    ? 'New participant'
                    : 'Reply requested'
                  : 'FYI'}
              </small>
            ) : null}
          </div>
        ))}
      </div>
      {!!draft.newReaders?.length && (
        <p className="notice">
          {draft.newReaders.map((id) => name(s, id)).join(', ')} joined after the original message.
          Everyone here will see any text you quote.
        </p>
      )}
      {draft.replyPreview && (
        <blockquote className="reply-preview">
          In reply to · {previewText(draft.replyPreview)}
        </blockquote>
      )}
      {writing && !group && !question && (
        <p className="intent-label">
          {draft.kind === 'dispatch'
            ? 'Assignment'
            : draft.kind === 'question'
              ? 'Question'
              : 'Message'}
        </p>
      )}
      {kind === 'createLane' ? (
        <h2 className="note">{draft.slug}</h2>
      ) : (
        <div className="note review-body" tabIndex={0}>
          {draft.parts ? (
            <SharedReplies s={s} parts={draft.parts} exact={draft.body} />
          ) : (
            draft.body
          )}
        </div>
      )}
      {!!draft.files?.length && (
        <>
          <Attachments scope={s.scope} files={draft.files} />
          <div className="files-disclosure">
            <strong>Local copies.</strong> {kind === 'lane' ? 'Lane owners' : 'Recipients'} get
            paths to these copies. Anyone with access to this mailbox can open them.
          </div>
        </>
      )}
      {writing ? (
        <p className="live-info">
          <Info />
          {draft.urgency === 'fyi'
            ? kind === 'lane'
              ? 'Available on resume.'
              : 'FYI. A reply to an open request can still get attention.'
            : 'Delivery follows the receiver’s settings. An idle agent may wake.'}
        </p>
      ) : null}
      <div className="confirm">
        <button className="quiet" disabled={sending} onClick={back}>
          {kind === 'share' ? 'Edit selection' : 'Back'}
        </button>
        <button className="new" onClick={confirm} disabled={sending}>
          {sending ? 'Saving…' : draft.retry ? 'Retry same send' : confirmNames[kind]}
          <ArrowRight />
        </button>
      </div>
    </Modal>
  )
}

export function Composer({
  s,
  room,
  reply,
  clear,
  unreply,
  review,
  report,
}: {
  s: Snapshot
  room: Room
  reply?: Message & { excerpt?: string }
  clear: () => void
  unreply: () => void
  review: Review
  report: (m: string) => void
}) {
  const ids = peers(s, room)
  const talk = room.type === 'talk'
  const lane = room.type === 'lane'
  const label = title(s, room)
  const input = useRef<HTMLTextAreaElement>(null)
  const { reviewAll, quietDelivery } = useContext(Writing)
  const initialTarget = talk ? ids.find((id) => id === room.last?.from) || ids[0] : undefined
  const {
    draft,
    change,
    clear: reset,
    flush,
    saving,
  } = useDraft(
    s,
    room.id,
    {
      body: '',
      target: initialTarget,
      audience: talk ? ids : undefined,
      urgency: !talk && !lane && quietDelivery ? 'fyi' : 'next-turn',
    },
    report,
  )
  const { body, urgency: level = 'next-turn', kind = 'message', target = initialTarget } = draft
  const parent = draft.parent
  const { enterSends } = useContext(Writing)
  const uploads = useFiles(s.scope, room.id, draft, change)
  const empty = !body && !draft.files?.length
  const changedRoom =
    talk &&
    !empty &&
    (draft.audience?.length !== ids.length || !ids.every((id) => draft.audience?.includes(id)))
  const quick =
    !draft.files?.length &&
    !reviewAll &&
    !changedRoom &&
    !lane &&
    (talk || (room.count > 0 && kind === 'message'))

  useEffect(() => {
    if (reply) {
      const quoted = reply.excerpt?.replace(/^/gm, '> ')
      const next = quoted ? quoted + '\n\n' + body : body
      if (next.length > 32000) {
        report('The quote and draft exceed 32,000 characters. Select a shorter passage.')
        return
      }
      // Preserve the original audience even if the reply link is later removed.
      // A pasted quote remains part of the editable body.
      const previous = [reply.from, ...reply.receipts.map((r) => r.to)]
      const audience = (empty ? ids : (draft.audience ?? [])).filter(
        (id) => !quoted || previous.includes(id),
      )
      change({
        body: next,
        ...(talk ? { audience } : {}),
        parent: reply.replyId || reply.id,
        target: talk ? reply.from : undefined,
        parentPreview: (reply.body || reply.subject).slice(0, 152),
      })
      input.current?.focus()
      if (quoted) {
        const field = input.current
        requestAnimationFrame(() => {
          if (field && field.value === next && document.activeElement === field)
            field.setSelectionRange(next.length, next.length)
        })
      }
    }
  }, [reply])
  async function submit() {
    if (!uploads.ready) return
    if (!(await flush())) return
    review(
      {
        action: lane ? 'lane' : talk ? 'say' : 'direct',
        form: room.id,
        to: ids,
        room: room.id,
        files: draft.files,
        body,
        kind,
        urgency: level,
        target,
        parent,
      },
      () => {
        if (reset(true)) {
          clear()
          input.current?.focus()
        }
      },
      quick,
    )
  }
  if (talk && room.state === 'closed') {
    if (empty) return null
    return (
      <div className="composer ended-draft">
        <Attachments scope={s.scope} files={draft.files} />
        <label>
          Unsent draft · Discussion ended
          <textarea
            readOnly
            aria-label="Unsent draft"
            value={body}
            onFocus={(event) => event.target.select()}
          />
        </label>
        <div className="compose-foot">
          <span>Select the text to copy it.</span>
          <SaveStatus saving={saving} retry={flush} />
          <span className="space" />
          <button className="link" onClick={() => reset()}>
            Discard draft
          </button>
        </div>
      </div>
    )
  }
  return (
    <div className="composer">
      {changedRoom && (
        <p className="audience-change">Review who can read this draft before sending it.</p>
      )}
      {parent && (
        <div className="quoting">
          <Reply />
          <span>
            {previewText((draft.parentPreview || 'Original message unavailable').slice(0, 152))}
          </span>
          <button
            onClick={() => {
              change({ parent: undefined, parentPreview: undefined })
              unreply()
            }}
            aria-label="Remove reply"
          >
            <X />
          </button>
        </div>
      )}
      {uploads.list}
      <DraftField
        input={input}
        mention={
          talk && !parent
            ? {
                s,
                ids,
                choose: (target, text) =>
                  change({ target, body: text, ...(empty ? { audience: ids } : {}) }),
              }
            : undefined
        }
        aria-label="Write a message"
        placeholder={
          lane
            ? 'Leave a note for ' + label + '…'
            : talk
              ? 'Message the room · @ to choose who replies'
              : 'Message ' + label + '…'
        }
        maxLength={32000}
        rows={2}
        value={body}
        submit={submit}
        onChange={(e) => {
          change({ body: e.target.value, ...(talk && empty ? { audience: ids } : {}) })
        }}
      />
      <div className="compose-foot">
        {uploads.button}
        <span className="audience">
          {talk ? <Users /> : <LockKeyhole />}
          {talk ? plural(ids.length, 'agent') : lane ? 'Shared lane' : 'Direct'}
        </span>
        <span className="space" />
        <SaveStatus saving={saving} retry={flush} />
        {body.length > 28000 ? <small>{32000 - body.length} left</small> : null}
        {talk && parent && target ? (
          <span className="reply-target">To {name(s, target)}</span>
        ) : talk ? (
          <>
            <span>To</span>
            <Option
              label="Ask to reply"
              value={target || ''}
              onChange={(target) => change({ target })}
              items={ids.map((id) => [id, name(s, id)])}
            />
          </>
        ) : (
          <Delivery
            level={level}
            setLevel={(urgency) => change({ urgency })}
            kind={kind}
            setKind={(kind) => change({ kind })}
            lane={lane}
          />
        )}
        <button
          className="submit"
          disabled={!uploads.ready}
          onClick={submit}
          aria-label={quick ? 'Send message' : 'Review message'}
          title={
            (quick ? 'Send message' : 'Review message') +
            (enterSends ? ' (Enter)' : ' (Shift + Enter)')
          }
        >
          <ArrowUp />
        </button>
      </div>
    </div>
  )
}
