import { useEffect, useRef, useState } from 'react'
import {
  ArrowLeft,
  ArrowUpRight,
  Check,
  ChevronRight,
  Clock3,
  LockKeyhole,
  Users,
} from 'lucide-react'
import { agents, people, responses, type Comparison, type Demo } from './data'
import { MessageText, MessageTools, Question, useOriginals } from './MessageText'
import { Portrait } from './Profile'
import table from './art/table.svg'
import './comparison.css'

export function Table({ members }: { members: number[] }) {
  return (
    <div className="roundtable" aria-hidden="true">
      <div>
        <img className="table-art" src={table} alt="" />
        <div className="table-team">
          {members.map((agent) => (
            <Portrait key={agent} id={agent} />
          ))}
        </div>
      </div>
    </div>
  )
}

type Props = {
  demo: Demo
  batch: Comparison
  open: (id: string) => void
  back: () => void
  simulate: (agent: number, text: string) => void
  share: (selected: string[]) => void
}

export function Compare({ demo, batch, open, back, simulate, share }: Props) {
  const [selected, select] = useState<string[]>([])
  const [review, preview] = useState(false)
  const { original, toggle } = useOriginals()
  const [editing, edit] = useState<number>()
  const [draft, setDraft] = useState('')
  const page = useRef<HTMLDivElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    if (page.current) page.current.scrollTop = 0
    heading.current?.focus({ preventScroll: true })
  }, [review])
  const table = demo.rooms.find((r) => r.id === batch.table)
  const rows = responses(demo, batch)
  const ready = rows.filter((r) => r.answer).length
  const audience = rows.map((r) => r.agent)
  const chosen = rows.filter((r) => r.answer && selected.includes(r.answer.id))
  const change = (id: string) =>
    select((ids) => (ids.includes(id) ? ids.filter((v) => v !== id) : [...ids, id]))
  return (
    <section className="compare">
      <div ref={page} className="compare-page">
        <button className="compare-back" onClick={() => (review ? preview(false) : back())}>
          <ArrowLeft />
          {review ? 'Edit selection' : 'All messages'}
        </button>
        <div className="compare-meta">
          <b>
            {review ? (
              <>
                <Users /> Shared room preview
              </>
            ) : (
              <>
                <LockKeyhole /> {table ? 'Your comparison' : 'Only you'}
              </>
            )}
          </b>
          <span role="status">
            {review
              ? people(audience)
              : 'Request ' + batch.number + ' · ' + ready + ' of ' + rows.length + ' replies'}
          </span>
        </div>
        <Question key={batch.id} text={rows[0].prompt.text} heading={heading} />
        {review ? (
          <p>
            Everyone listed above will see your question and the replies below. The rest of each
            chat stays private.
          </p>
        ) : batch.table ? (
          <p>
            {table?.title} contains only the replies marked as shared. Later replies stay private.
          </p>
        ) : (
          <p>
            {ready
              ? 'Choose the replies you want to discuss together.'
              : 'Waiting for private replies. You can add a sample below.'}
          </p>
        )}
        {review && <Table members={audience} />}
        <div className="response-grid">
          {(review ? chosen : rows).map(({ agent, answer }) => {
            const a = agents[agent]
            const picked = answer && selected.includes(answer.id)
            return (
              <article className="response" data-picked={!!picked && !review} key={agent}>
                <div className="reply-author">
                  <Portrait id={agent} />
                  <div>
                    <b>{a.name}</b>
                    <small>{a.provider}</small>
                  </div>
                  <div className="md-tools">
                    {answer && (
                      <MessageTools
                        text={answer.text}
                        raw={original(answer.id)}
                        toggle={() => toggle(answer.id)}
                      />
                    )}
                    {!review && (
                      <button
                        aria-label={'Open direct chat with ' + a.name}
                        title="Open direct chat"
                        onClick={() => open('dm' + agent)}
                      >
                        <ArrowUpRight />
                      </button>
                    )}
                  </div>
                </div>
                {answer ? (
                  <>
                    <div className="response-text" key={answer.id}>
                      <MessageText text={answer.text} raw={original(answer.id)} />
                    </div>
                    {table && (
                      <small className="shared-marker">
                        {table.messages[0].quotes?.some((q) => q.author === agent)
                          ? 'Shared at the table'
                          : 'Kept private'}
                      </small>
                    )}
                    {!batch.table && !review && (
                      <label>
                        <input
                          type="checkbox"
                          checked={picked}
                          onChange={() => change(answer.id)}
                          aria-label={'Include reply from ' + a.name}
                        />
                        {picked ? 'Included' : 'Include reply'}
                      </label>
                    )}
                  </>
                ) : editing === agent ? (
                  <form
                    onSubmit={(event) => {
                      event.preventDefault()
                      const text = draft.trim()
                      if (text) {
                        simulate(agent, text)
                        edit(undefined)
                      }
                    }}
                  >
                    <textarea
                      value={draft}
                      onChange={(e) => setDraft(e.target.value)}
                      autoFocus
                      required
                      maxLength={2400}
                      aria-label={'Sample reply from ' + a.name}
                      placeholder="Write a sample reply…"
                    />
                    <div>
                      <button type="button" onClick={() => edit(undefined)}>
                        Cancel
                      </button>
                      <button className="new" disabled={!draft.trim()}>
                        Add reply
                      </button>
                    </div>
                  </form>
                ) : (
                  <>
                    <div className="pending-reply">
                      <Clock3 /> Waiting for a reply
                    </div>
                    <button
                      className="sample-response"
                      disabled={editing !== undefined}
                      onClick={() => {
                        setDraft('')
                        edit(agent)
                      }}
                    >
                      Simulate reply
                    </button>
                  </>
                )}
              </article>
            )
          })}
        </div>
      </div>
      <div className="compare-footer">
        {batch.table ? (
          <>
            <span>
              <Check /> Shared in this demo
            </span>
            <button className="new" onClick={() => open(batch.table!)}>
              Open roundtable <ChevronRight />
            </button>
          </>
        ) : review ? (
          <>
            <span>New room · {audience.length} sessions</span>
            <button className="new" onClick={() => share(selected)}>
              Create room and share <Users />
            </button>
          </>
        ) : (
          <>
            <span>{selected.length ? selected.length + ' selected' : 'Nothing shared'}</span>
            <button
              className="new"
              disabled={!chosen.length || editing !== undefined}
              onClick={() => {
                preview(true)
                edit(undefined)
              }}
            >
              Bring to table <ChevronRight />
            </button>
          </>
        )}
      </div>
    </section>
  )
}
