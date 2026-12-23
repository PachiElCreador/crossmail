export const agents = [
  {
    name: 'Export lead',
    provider: 'Claude Code',
    color: '#ff9a73',
    folder: '~/atlas',
    task: 'Check the fix against the export spec before release.',
    handle: 'cc:atlas-lead',
    status: 'Reviewing',
  },
  {
    name: 'CSV writer',
    provider: 'Codex',
    color: '#7fb4ff',
    folder: '~/atlas/writer',
    task: 'Quote city names containing a comma. Keep the original header order.',
    handle: 'codex:atlas-writer',
    status: 'Working',
  },
  {
    name: 'Export QA',
    provider: 'Antigravity',
    color: '#60d5b6',
    folder: '~/atlas/checks',
    task: 'Run the sample cities through the writer and read the file back.',
    handle: 'agy:atlas-qa',
    status: 'Finished',
  },
  {
    name: 'Search lead',
    provider: 'Claude Code',
    color: '#ff9a73',
    folder: '~/atlas/search',
    task: 'Decide how to match accents in a city search.',
    handle: 'cc:atlas-search',
    status: 'Waiting for you',
  },
  {
    name: 'Index builder',
    provider: 'Codex',
    color: '#7fb4ff',
    folder: '~/atlas/index',
    task: 'Build a fast city index that preserves accented names.',
    handle: 'codex:atlas-index',
    status: 'Working',
  },
]
export type Message = {
  id: string
  author: number
  text: string
  time: string
  audience?: number[]
  urgency?: 'Next turn' | 'FYI'
  reply?: string
  quotes?: { author: number; text: string }[]
}
export type Comparison = {
  number: number
  id: string
  copies: { agent: number; question: string }[]
  table?: string
}
export type Room = {
  id: string
  title: string
  members: number[]
  meeting?: boolean
  messages: Message[]
}
export const sample: Room[] = [
  {
    id: 'export',
    title: 'CSV export',
    members: [0, 1, 2],
    messages: [
      {
        id: 'start',
        author: -1,
        time: '9:38',
        text: 'Keep the CSV format. Check names with punctuation before we ship.',
      },
      {
        id: 'ask',
        author: 0,
        time: '9:41',
        text: 'Can you check the CSV? “Lima, Peru” splits in two.',
      },
      {
        id: 'fix',
        author: 1,
        time: '9:43',
        text: 'I fixed the quoting in `cities.csv`. Can you run the tests?',
      },
      {
        id: 'verify',
        author: 2,
        time: '9:45',
        text: 'All 12 tests passed. The city fits in one cell.',
      },
    ],
  },
  {
    id: 'release',
    title: 'Release notes',
    members: [0, 2],
    messages: [
      {
        id: 'summary',
        author: 0,
        time: '9:20',
        text: 'What changed for people who export a list?',
      },
      {
        id: 'notes',
        author: 2,
        time: '9:33',
        text: 'A city with a comma now imports into a single column. I’ll check the other punctuation cases.',
      },
    ],
  },
  {
    id: 'search',
    title: 'City search',
    members: [3, 4],
    messages: [
      {
        id: 'index',
        author: 4,
        time: '9:47',
        text: 'The index keeps the original spelling of every city.',
      },
      { id: 'accent', author: 3, time: '9:49', text: 'Should “Munchen” find “München” too?' },
    ],
  },
  ...agents.map((a, i) => ({
    id: 'dm' + i,
    title: a.name,
    members: [i],
    messages: [
      {
        id: 'p' + i,
        author: i,
        time: ['9:30', '9:39', '9:46', '9:35', '9:36'][i],
        text: [
          'I’ll coordinate the CSV review. Send new release constraints here.',
          'I reproduced the split with two rows. I’ll keep the change in the writer.',
          'The fixture includes Lima, Peru and Washington, D.C. Both round trips passed.',
          'I’ll compare search results in German and English.',
          'I’ll build the index from the city list.',
        ][i],
      },
    ],
  })),
]
export const lanes = [
  {
    id: 'exports',
    label: 'CSV export',
    task: 'Review the release sample',
    state: 'Accepted',
    agent: 0,
    room: 'export',
    note: 'Check that the export opens in a spreadsheet with the original columns.',
  },
  {
    id: 'imports',
    label: 'CSV import',
    task: 'Check tab-separated files',
    state: 'Unclaimed',
    agent: -1,
    room: '',
    note: 'The next person who works on the importer should check tab-separated city names. The old session has closed.',
  },
  {
    id: 'export-tests',
    label: 'Regression tests',
    task: 'Round-trip 12 sample cities',
    state: 'Completed',
    agent: 2,
    room: 'export',
    note: '12 of 12 records preserved every field. Included names with commas and quotes.',
  },
]
export const teams = ['export', 'search']
export const modes = ['Next turn', 'FYI'] as const
export type Mode = (typeof modes)[number]
export type Page = 'Office' | 'Messages' | 'Work lanes'
const blankDemo = () => ({
  comparisons: [] as Comparison[],
  rooms: sample,
  importOwner: -1,
  looks: [0, 0, 0, 1, 2],
  searchAnswered: false,
  laneNotes: [] as string[],
  unread: ['notes', 'p2'],
  sequence: 0,
})
export type Demo = ReturnType<typeof blankDemo>
export const people = (ids: number[]) => ids.map((i) => agents[i].name).join(', ')
export function post(
  demo: Demo,
  room: Room,
  text: string,
  urgency: Mode,
  reply?: string,
  quotes?: Message['quotes'],
): Demo {
  const n = demo.sequence + 1
  const msg: Message = {
    id: 'local' + n,
    author: -1,
    text,
    time: 'Just now',
    urgency,
    audience: room.members,
    reply,
    quotes,
  }
  const next = { ...room, messages: [...room.messages, msg] }
  return {
    ...demo,
    searchAnswered: demo.searchAnswered || (room.id === 'search' && reply === 'accent'),
    sequence: n,
    rooms: [next, ...demo.rooms.filter((r) => r.id !== room.id)],
  }
}

// Keep only the direct message references. Two identical questions are independent.
export function askSeparately(demo: Demo, members: number[], text: string, mode: Mode) {
  let next = demo
  const copies = members.map((agent) => {
    const room = direct(next, agent)
    next = post(next, room, text, mode)
    return { agent, question: next.rooms[0].messages.at(-1)!.id }
  })
  const batch: Comparison = {
    number: demo.comparisons.length + 1,
    id: 'ask-' + copies[0].question,
    copies,
  }
  return { ...next, comparisons: [batch, ...demo.comparisons] }
}

function direct(demo: Demo, agent: number) {
  return demo.rooms.find((r) => r.id === 'dm' + agent)!
}

export function responses(demo: Demo, batch: Comparison) {
  return batch.copies.map(({ agent, question }) => {
    const room = direct(demo, agent)
    const prompt = room.messages.find((m) => m.author === -1 && m.id === question)!
    const answer = room.messages.find((m) => m.author === agent && m.reply === question)
    return { agent, prompt, answer }
  })
}

// The demo only plays fixtures. It never interprets the user's words or calls a model.
export function sampleReply(demo: Demo, batch: Comparison, agent: number, text: string): Demo {
  const row = responses(demo, batch).find((r) => r.agent === agent)
  if (!row || row.answer) return demo
  const sequence = demo.sequence + 1
  const response: Message = {
    id: 'local' + sequence,
    author: agent,
    time: 'Just now',
    text,
    reply: row.prompt.id,
  }
  const room = direct(demo, agent)
  return {
    ...demo,
    sequence,
    rooms: demo.rooms.map((r) => (r === room ? { ...r, messages: [...r.messages, response] } : r)),
  }
}

const exampleAnswers = [
  'I’d keep the existing column order. Quote any field that contains a comma so “Lima, Peru” stays in one cell.',
  'Use the CSV writer for every row. It already escapes commas, quotes and line breaks. We can remove the manual join.',
  'Before we ship, I’d open the export in a spreadsheet and import it again. Check that all twelve cities keep their names.',
]

export function initialDemo(): Demo {
  const question = 'How should we fix the CSV export without changing the file format?'
  let demo = askSeparately(blankDemo(), [0, 1, 2], question, 'Next turn')
  for (const [agent, answer] of exampleAnswers.entries())
    demo = sampleReply(demo, demo.comparisons[0], agent, answer)
  return { ...demo, rooms: sample.map((r) => demo.rooms.find((room) => room.id === r.id)!) }
}

export function openTable(demo: Demo, id: string, selected: string[]): Demo {
  const batch = demo.comparisons.find((c) => c.id === id)
  if (!batch || batch.table) return demo
  const rows = responses(demo, batch)
  const quotes = rows.flatMap(({ answer }) =>
    answer && selected.includes(answer.id) ? [{ author: answer.author, text: answer.text }] : [],
  )
  if (!quotes.length) return demo
  const sequence = demo.sequence + 1
  const room: Room = {
    id: 'table-' + sequence,
    title: 'Roundtable ' + (1 + demo.comparisons.filter((c) => c.table).length),
    members: rows.map((r) => r.agent),
    meeting: true,
    messages: [],
  }
  const next = post(demo, room, rows[0].prompt.text, 'Next turn', undefined, quotes)
  return {
    ...next,
    comparisons: next.comparisons.map((c) => (c.id === id ? { ...c, table: room.id } : c)),
  }
}
