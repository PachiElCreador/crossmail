import { previewText } from './markdown'
import { useMeeting } from './meeting'
import { useState } from 'react'
import {
  ArrowUpRight,
  Check,
  ChevronRight,
  Play,
  Square,
  Users,
  UserPlus,
  MessageCircleQuestion,
} from 'lucide-react'
import { agents, sample, teams, type Demo } from './data'
import { Portrait } from './Profile'
import floor from './art/floor.svg'
import './overview.css'

type Props = { demo: Demo; open: (id: string) => void; assign: () => void }
const review = sample.find((room) => room.id === 'export')!
const meeting = review.messages.filter((m) => m.author >= 0)

export function Overview({ demo, open, assign }: Props) {
  const { worker, turn, playing, toggle } = useMeeting(meeting.length)
  const [hover, setHover] = useState<number>()
  const current = meeting[turn]
  const pending = Number(!demo.searchAnswered) + Number(demo.importOwner < 0)
  return (
    <div className="overview">
      <section className="floor-plan">
        <div className="office-title">
          <span>
            <span className="live-dot" />
            {agents.length} sessions · {teams.length} teams
          </span>
          <button onClick={toggle}>
            {playing ? <Square /> : <Play />}
            {playing ? 'End replay' : 'Replay meeting'}
          </button>
        </div>
        <div className={'floor' + (playing ? ' meeting' : '')}>
          <img
            src={floor}
            alt="The export team at the window, city search in front and a meeting table on the right."
          />
          {agents.map((agent, i) => {
            const { x, y, posture } = worker(i)
            return (
              <button
                key={agent.handle}
                className={'worker ' + posture + (current?.author === i ? ' speaker' : '')}
                style={{ left: x / 4.8 + '%', top: y / 2.74 + '%', color: agent.color }}
                onClick={() => open('dm' + i)}
                aria-label={'Message ' + agent.name}
                onFocus={() => setHover(i)}
                onBlur={() => setHover(undefined)}
                onMouseEnter={() => setHover(i)}
                onMouseLeave={() => setHover(undefined)}
              >
                {posture.startsWith('walking') && <span className="boots" aria-hidden="true" />}
                <Portrait id={i} />
                {posture === 'home' && <span className="nameplate">{agent.name}</span>}
                {hover === i && !playing && posture === 'home' && (
                  <span className={'profile column-' + (i % 3)}>
                    <b>{agent.name}</b>
                    <span>
                      {agent.provider} ·{' '}
                      {i === 3 && demo.searchAnswered ? 'Answered' : agent.status}
                    </span>
                    <small>{agent.folder}</small>
                  </span>
                )}
              </button>
            )
          })}
          <button
            className="table-spot"
            aria-label={playing ? 'Return to desks' : 'Gather the export team'}
            onClick={toggle}
          >
            <span>{playing ? 'Back to desks' : 'Meet here'}</span>
          </button>
          {current && (
            <button
              className={'meeting-caption voice' + current.author}
              aria-label="Open meeting conversation"
              onClick={() => open(review.id)}
            >
              <div>
                <b>{agents[current.author].name}</b>
                <small>
                  {review.title} · {turn + 1} / {meeting.length} ↗
                </small>
              </div>
              <span role="status">{previewText(current.text)}</span>
            </button>
          )}
        </div>
        <div className="team-list">
          <h2>Teams</h2>
          {teams.map((id) => {
            const team = demo.rooms.find((r) => r.id === id)!
            const last = team.messages.at(-1)!
            return (
              <button
                className="team-row"
                key={id}
                onClick={() => open(id)}
                aria-label={'Open ' + team.title}
              >
                <span className="team-art">
                  {team.members.map((i) => (
                    <Portrait key={i} id={i} />
                  ))}
                </span>
                <span className="team-summary">
                  <b>{team.title}</b>
                  <span>
                    {agents[last.author]?.name ?? 'You'} · {previewText(last.text)}
                  </span>
                </span>
                <time>{last.time}</time>
                <ChevronRight />
              </button>
            )
          })}
        </div>
      </section>
      <aside className="overview-side">
        <h2>
          Waiting for you <span>{pending || ''}</span>
        </h2>
        {!demo.searchAnswered && (
          <button className="decision" onClick={() => open('search')}>
            <MessageCircleQuestion />
            <span>
              <b>City search</b>
              {previewText(sample.find((r) => r.id === 'search')!.messages.at(-1)!.text)}
              <strong>
                Reply to {agents[3].name} <ArrowUpRight />
              </strong>
            </span>
          </button>
        )}
        {demo.importOwner < 0 && (
          <button className="decision" onClick={assign}>
            <UserPlus />
            <span>
              <b>CSV import</b>The previous session closed. Who should take over?
              <strong>
                Choose an owner <ArrowUpRight />
              </strong>
            </span>
          </button>
        )}
        {!pending && (
          <p className="settled" role="status">
            <Check /> No decisions left.
          </p>
        )}
        <h2 className="sessions-title">
          Sessions <Users />
        </h2>
        {agents.map((a, i) => (
          <button key={a.handle} className="person" onClick={() => open('dm' + i)}>
            <Portrait width={32} id={i} />
            <span>
              <b>{a.name}</b>
              <small>
                {a.provider} · {i === 3 && demo.searchAnswered ? 'Answered' : a.status}
              </small>
            </span>
            <ArrowUpRight />
          </button>
        ))}
      </aside>
    </div>
  )
}
