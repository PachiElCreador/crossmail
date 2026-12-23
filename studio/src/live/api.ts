import { previewText } from '../markdown'

export type Session = {
  address: string
  name: string
  folder: string
  provider: string
  state: 'unknown' | 'idle' | 'working' | 'blocked' | 'done'
  observed: string | null
  alias: string
  providerName: string
  paneName: string
  recentAt: number | null
  look: number
}

export type Catalog = {
  scope: string
  project: string
  root: string
  path: string
  me: string
  selected: string[]
  selectedLanes: string[]
  outside: string[]
  sessions: Session[]
  observer: 'connected' | 'off' | 'unavailable'
  server: string
  servers: string[]
  directory: { enabled: boolean; profile: string; issues: string[] }
  lanes: string[]
}

export type Receipt = {
  id: string
  to: string
  by: string
  state: 'pending' | 'received' | 'accepted' | 'completed' | 'rejected'
  at: number
}
export type Summary = {
  id: string
  key: string
  readStamp?: string
  room: string
  from: string
  to: string
  kind: string
  subject: string
  preview?: string
  time: number
  thread: string
  parent: string
  urgency: 'next-turn' | 'fyi' | 'now'
  receipts: Receipt[]
  attention: boolean
  closing?: boolean
  target?: string
  claimedBy?: string
  seen?: string[]
  mine?: boolean
  replyId?: string
  invited?: string
}
export type SharedParts = { question: string; quotes: { from: string; body: string }[] }
export type Attachment = { id: string; name: string; size: number; sha256: string }
export type Message = Summary & {
  files?: Attachment[]
  parentPreview?: string
  parentKey?: string
  parts?: SharedParts | null
  body: string
  clipped: boolean
  bodyStamp?: string
  note: string
  history: { by: string; state: string; at: number; note: string }[]
}
export type Page = {
  id: string
  items: Message[]
  earlier: boolean
  later: boolean
  topics: { key: string; label: string; count: number }[]
  otherTopics: number
  latest: string | null
}
export type Room = {
  id: string
  members: string[]
  type: 'direct' | 'pair' | 'talk' | 'lane'
  title?: string
  count: number
  last: Summary | null
  unread: number
  state?: 'open' | 'spent' | 'expired' | 'closed'
  until?: number
  left?: number
  incomplete?: boolean
}
export type Lane = {
  slug: string
  address: string
  owner: string | null
  version: number
  pending: number
  claimed: number
  history: { action: string; when: number; owner: string; by: string; reason: string }[]
}
export type Reply = {
  id: string
  from: string
  key: string
  body: string
  time: number
  clipped: boolean
}
export type Batch = {
  files?: Attachment[]
  key: string
  question: string
  at: number
  rows: { agent: string; question: string; room: string; state: string; answers: Reply[] }[]
  to: string[]
  table: string | null
  shared: string[]
  pending: boolean
}
export type Snapshot = Pick<
  Catalog,
  'scope' | 'project' | 'path' | 'me' | 'sessions' | 'observer' | 'server'
> & {
  version: string
  workspace: string
  rooms: Room[]
  lanes: Lane[]
  incomplete: boolean
  outside: number
  activity: Summary[]
  dismissed: string[]
  delegatedCount: number
  delegated: Summary[]
  waitingCount: number
  sentCount: number
  waiting: Summary[]
  sent: Summary[]
  drafts: Record<string, Draft>
  batches: {
    key: string
    to: string[]
    at: number
    subject: string
    answered: number
    table: string | null
  }[]
  outbox: {
    key: string
    subject: string
    to: string[]
    at: number
    stored: string[]
    error?: string
  }[]
}
export type Action =
  | 'direct'
  | 'separate'
  | 'room'
  | 'say'
  | 'addMember'
  | 'close'
  | 'share'
  | 'lane'
  | 'createLane'
  | 'invite'
  | 'receipt'
export type Kind = 'question' | 'message' | 'dispatch'
export type Level = 'next-turn' | 'fyi'
export type Draft = {
  files?: Attachment[]
  body: string
  title?: string
  to?: string[]
  kind?: Kind
  urgency?: Level
  parent?: string
  parentPreview?: string
  audience?: string[]
  target?: string
  separate?: boolean
}
export type Spec = {
  files?: Attachment[]
  form?: string
  action: Action | 'retry'
  kind?: Kind
  urgency?: Level
  to?: string[]
  room?: string
  target?: string
  body?: string
  title?: string
  parent?: string
  message?: string
  batch?: string
  quotes?: string[]
  slug?: string
  key?: string
}
export type Envelope = Spec & {
  parts?: SharedParts | null
  replyPreview?: string
  newReaders?: string[]
  firstContact?: boolean
  retry?: boolean
  ended?: boolean
  key: string
  action: Action
  to: string[]
  subject: string
  at: number
  body: string
  kind: Kind
  stored: Record<string, string>
  complete: boolean
  error?: string
}
export type Restore = { snapshot: Snapshot } | null
export type Suggestion = { suggested: string; mailbox: boolean }
type Result = { ok: true; result: unknown } | { ok: false; error: string }
declare global {
  interface Window {
    webkit?: {
      messageHandlers?: {
        openSettings?: { postMessage: (action: 'open') => Promise<boolean> }
        preferenceStore?: { postMessage: (value: unknown) => Promise<unknown> }
        studioSettings?: { postMessage: (request: unknown) => Promise<unknown> }
        studio?: { postMessage: (req: { op: string; data: object }) => Promise<Result> }
      }
    }
  }
}

// No HTTP fallback. A standalone HTML file cannot connect to local mail.
export async function call<T>(op: string, data: object = {}, scope?: string): Promise<T> {
  const host = window.webkit?.messageHandlers?.studio
  if (!host) throw new Error('Open Crossmail on your Mac to use a local mailbox.')
  let reply: Result
  try {
    reply = await host.postMessage({ op, data: { ...data, scope } })
  } catch {
    throw new Error('The local helper stopped. Reconnect and check the outbox before trying again.')
  }
  if (!reply.ok) throw new Error(reply.error)
  return reply.result as T
}
export function explain(error: unknown) {
  return error instanceof Error ? error.message : 'Crossmail could not open this view. Try again.'
}
export const direct = (address: string) => 'direct/' + address
export const agent = (s: Snapshot, id: string) => s.sessions.find((a) => a.address === id)
export const shortId = (id: string) => id.split(':')[0] + ' · ' + id.slice(-6)
// Where a second line already identifies the provider, only add detail
// for namesakes within that provider. Routing always uses the full address.
export function name(s: Snapshot, id: string, includeProvider = true) {
  if (id === s.me) return 'You'
  if (id.startsWith('lane:')) return id.slice(5)
  const found = agent(s, id)
  if (!found) return shortId(id)
  const same = s.sessions.filter((a) => a.name === found.name)
  if (same.length === 1) return found.name
  if (same.filter((a) => a.provider === found.provider).length === 1)
    return includeProvider ? found.name + ' · ' + found.provider : found.name
  // Handles and generated UUIDs can share both a prefix and an ending.
  // Keep the shortest distinguishable suffix. Resolving a contact always uses the full address.
  const peers = same.filter((a) => a.address !== id)
  let n = 6
  while (n < id.length && peers.some((a) => a.address.slice(-n) === id.slice(-n))) n++
  const generated = found.provider + ' ' + id.slice(-6)
  if (found.name === generated) return found.provider + ' ' + id.slice(-n)
  return id.slice(-n) + ' · ' + found.name
}
export const peers = (s: Snapshot, r: Room) => r.members.filter((m) => m !== s.me)
// The sidebar must distinguish sessions with a shared project name even
// when a one-line title would truncate the only meaningful difference.
export function railLabel(s: Snapshot, r: Room) {
  if (r.type !== 'pair' && r.type !== 'direct') return
  const [first, second] = peers(s, r)
  const a = agent(s, first)
  if (!a) return
  if (r.type === 'direct') {
    if (!s.sessions.some((b) => b.address !== first && b.name === a.name)) return
    return { primary: name(s, first, false), secondary: a.provider }
  }
  const b = agent(s, second)
  if (!b || a.name !== b.name) return
  const sameProvider = s.sessions.some(
    (other) =>
      other.name === a.name &&
      (other.provider === a.provider || other.provider === b.provider) &&
      other.address !== first &&
      other.address !== second,
  )
  if (sameProvider || a.provider === b.provider) {
    return { primary: name(s, first), secondary: name(s, second) }
  }
  return { primary: a.name, secondary: a.provider + ' & ' + b.provider }
}
export function title(s: Snapshot, r: Room) {
  if (r.type === 'pair' && r.members.length === 1) return name(s, r.members[0]) + ' · Notes to self'
  return (
    r.title ||
    peers(s, r)
      .map((a) => name(s, a))
      .join(' & ')
  )
}
export function portrait(address: string) {
  const type = address.split(':')[0]
  return type === 'cc' ? 0 : type === 'codex' ? 1 : 2
}
export const tones = ['#ff9d71', '#7bb7ff', '#52dbc6']
export const status = {
  unknown: 'Unknown',
  done: 'Finished',
  working: 'Working',
  idle: 'Idle',
  blocked: 'Blocked',
}
export const sessionState = (a: Session) =>
  a.observed ? status[a.state] : a.recentAt ? 'Recent · ' + when(a.recentAt) : 'Not observed'
export function sessionMatches(a: Session, query: string) {
  const normalize = (value: string) => value.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
  const q = normalize(query.trim())
  return (
    !q ||
    [a.name, a.address, a.folder, a.provider, a.providerName, a.paneName].some(
      (value) => value && normalize(value).includes(q),
    )
  )
}
export function originalName(a: Session) {
  return a.alias && (a.providerName || a.paneName) !== a.alias ? a.providerName || a.paneName : ''
}

export const delivery: Record<string, string> = {
  pending: 'Stored',
  received: 'Received',
  accepted: 'Accepted',
  completed: 'Completed',
  rejected: 'Declined',
  unknown: 'Unverified',
}
export const plural = (n: number, word: string) => n + ' ' + word + (n === 1 ? '' : 's')
export function when(time: number, full = false) {
  if (!time) return 'Undated'
  const d = new Date(time),
    today = new Date()
  if (Number.isNaN(d.getTime())) return 'Undated'
  const date = d.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    year: full || today.getFullYear() !== d.getFullYear() ? 'numeric' : undefined,
  })
  const clock = d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: false })
  return full ? date + ' · ' + clock : d.toDateString() === today.toDateString() ? clock : date
}
export const subject = (value: string) => previewText(value.replace(/^(?:Crossmail|Studio) · /, ''))
export const snippet = (m: Summary) => (m.preview ? previewText(m.preview) : subject(m.subject))
export type Route = {
  page: 'office' | 'messages' | 'lanes' | 'outbox' | 'attention' | 'settings' | 'compare' | 'room'
  id?: string
  hit?: string
  filter?: string
  list?: { query: string; unread: boolean; filter: string }
  comparison?: {
    first: string
    topic: string
    picked: Record<string, string>
    showing: Record<string, string>
  }
  desks?: number
}
export type PageMemory = Pick<Route, 'list' | 'comparison' | 'desks'>
export type Remember = (change: PageMemory) => void
export type ReturnPath = { label: string; back: () => void }
export type Navigate = (page: Route['page'], id?: string, hit?: string, filter?: string) => void
export type Review = (spec: Spec, success?: () => void, quick?: boolean) => void
export interface Actions {
  s: Snapshot
  go: Navigate
  review: Review
  report: (message: string) => void
  update: (s: Snapshot) => void
}
