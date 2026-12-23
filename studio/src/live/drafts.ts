import { useEffect, useSyncExternalStore } from 'react'
import { call, explain, type Draft, type Snapshot } from './api'

// A draft belongs to a workspace and form, not the lifetime of a React editor.
// Keep failed edits visible on navigation, and distinguish disk state from local text.
type Edit = {
  value?: Draft
  state: 'local' | 'writing' | 'failed' | 'empty'
  save?: Promise<boolean>
  timer?: number
}
type Report = (message: string) => void
const edits = new Map<string, Edit>()
const listeners = new Set<() => void>()
let version = 0
function changed() {
  version++
  listeners.forEach((fn) => fn())
}
function subscribe(fn: () => void) {
  listeners.add(fn)
  return () => {
    listeners.delete(fn)
  }
}
function key(s: Snapshot, form: string) {
  return s.scope + '|' + form
}
function forms(s: Snapshot) {
  const prefix = s.scope + '|'
  return Array.from(edits.keys())
    .filter((k) => k.startsWith(prefix))
    .map((k) => k.slice(prefix.length))
}
function recoverable(e: Edit) {
  return e.state === 'failed' || e.state === 'writing'
}
export function draftsFor(s: Snapshot) {
  const all: Record<string, Draft | undefined> = { ...s.drafts }
  for (const form of forms(s)) all[form] = edits.get(key(s, form))?.value
  return all
}
function hasContent(d?: Draft) {
  return !!(d?.body || d?.title || d?.files?.length)
}
export function useDraftFlags(s: Snapshot | undefined) {
  // The sidebar needs to update only when the set of drafts changes.
  const flagList = () =>
    s
      ? Object.entries(draftsFor(s))
          .filter(([, d]) => hasContent(d))
          .map(([k]) => k)
          .sort()
          .join('|')
      : ''
  const flags = useSyncExternalStore(subscribe, flagList)
  return new Set(flags.split('|').filter(Boolean))
}
function saveEdit(s: Snapshot, form: string, report: Report): Promise<boolean> {
  const k = key(s, form)
  const e = edits.get(k)
  if (!e || !recoverable(e)) return Promise.resolve(true)
  if (e.save) return e.save
  window.clearTimeout(e.timer)
  e.state = 'writing'
  e.save = call('draft', { room: form, entry: hasContent(e.value) ? e.value : null }, s.scope)
    .then(() => {
      if (edits.get(k) === e) {
        e.state = hasContent(e.value) ? 'local' : 'empty'
        changed()
      }
      return true
    })
    .catch((error) => {
      if (edits.get(k) === e) {
        e.state = 'failed'
        delete e.save
        changed()
        report('This draft could not be saved. ' + explain(error))
      }
      return false
    })
  changed()
  return e.save
}
export async function flushDrafts(s: Snapshot, report: Report) {
  const done = await Promise.all(forms(s).map((form) => saveEdit(s, form, report)))
  return done.every(Boolean) && !forms(s).some((form) => recoverable(edits.get(key(s, form))!))
}
export function beginWorkspace() {
  for (const entry of edits.values()) window.clearTimeout(entry.timer)
  edits.clear()
  changed()
}
export function recoverDrafts(old: Snapshot, next: Snapshot, report: Report) {
  const carry = forms(old)
    .map((form) => ({ form, e: edits.get(key(old, form))! }))
    .filter(({ e }) => recoverable(e))
  if (!carry.length) return beginWorkspace()
  if (
    old.workspace !== next.workspace ||
    old.me !== next.me ||
    old.sessions
      .map((a) => a.address)
      .sort()
      .join('|') !==
      next.sessions
        .map((a) => a.address)
        .sort()
        .join('|')
  )
    throw new Error(
      'The workspace selection changed. Reopen the original workspace to save your draft.',
    )
  if (carry.some(({ form }) => !form.startsWith('new/') && !next.rooms.some((r) => r.id === form)))
    throw new Error(
      'A draft belongs to a conversation that is no longer available. Copy the text before leaving.',
    )
  beginWorkspace()
  for (const { form, e } of carry) {
    edits.set(key(next, form), { value: e.value, state: 'failed' })
    void saveEdit(next, form, report)
  }
}
export function useDraft(s: Snapshot, form: string, fallback: Draft, report: Report) {
  const k = key(s, form)
  useSyncExternalStore(subscribe, () => version)
  const saved = edits.get(k)
  const draft = (saved ? saved.value : s.drafts[form]) || fallback
  const saving = saved?.state || (hasContent(draft) ? 'local' : 'empty')
  const flush = () => saveEdit(s, form, report)
  useEffect(() => {
    const onExit = () => {
      void flush()
    }
    window.addEventListener('pagehide', onExit)
    window.addEventListener('blur', onExit)
    return () => {
      window.removeEventListener('pagehide', onExit)
      window.removeEventListener('blur', onExit)
      void flush()
    }
  }, [k])
  function change(patch: Partial<Draft>) {
    const active = edits.get(k)
    window.clearTimeout(active?.timer)
    const value = { ...(active ? active.value || fallback : draft), ...patch }
    const entry: Edit = { value, state: 'writing' }
    edits.set(k, entry)
    // Empty input may still have a reply target or selected recipients in the editor.
    entry.timer = window.setTimeout(flush, 300)
    changed()
  }
  function clear(sent = false) {
    const current = edits.get(k)
    // A send can finish after a newer edit. Keep what came later, without the text that already went.
    if (sent && current && current.value !== draft) {
      const newer = current.value
      if (newer?.body?.startsWith(draft.body)) {
        change({
          body: newer.body.slice(draft.body.length).trimStart(),
          files: newer.files?.filter((f) => !draft.files?.some((old) => old.id === f.id)),
          ...(newer.parent === draft.parent ? { parent: undefined, parentPreview: undefined } : {}),
        })
      }
      return false
    }
    window.clearTimeout(current?.timer)
    edits.set(k, { state: sent ? 'empty' : 'writing' })
    changed()
    if (!sent) void flush()
    return true
  }
  return { draft, change, clear, flush, saving }
}
