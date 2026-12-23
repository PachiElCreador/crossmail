import { createContext, useLayoutEffect, useRef, useState } from 'react'
import { themes, type Theme } from './Theme'

export const sizes = [
  ['default', 'Default'],
  ['large', 'Large'],
  ['larger', 'Larger'],
] as const
export type Preferences = {
  theme: Theme
  size: (typeof sizes)[number][0]
  reduceMotion: boolean
  enterSends: boolean
  reviewAll: boolean
  quietDelivery: boolean
}
export type Saved = Preferences & { temporary: boolean }
export const defaults: Preferences = {
  theme: 'original',
  size: 'default',
  reduceMotion: false,
  enterSends: true,
  reviewAll: false,
  quietDelivery: false,
}
export const Writing = createContext(defaults)
export const ReduceMotion = createContext(false)
const key = 'crossmail.studio.appearance'
function validTheme(value: unknown): value is Theme {
  return themes.some(([id]) => value === id)
}

export function valid(value: unknown): value is Preferences {
  if (!value || typeof value !== 'object') return false
  const p = value as Partial<Preferences>
  return (
    validTheme(p.theme) &&
    sizes.some(([id]) => p.size === id) &&
    typeof p.reduceMotion === 'boolean' &&
    [p.enterSends, p.reviewAll, p.quietDelivery].every(
      (field) => field === undefined || typeof field === 'boolean',
    )
  )
}
function browserPreferences(): Saved {
  const link = new URLSearchParams(location.search).get('theme')
  let saved = { ...defaults }
  try {
    const stored = JSON.parse(localStorage.getItem(key) || 'null')
    if (valid(stored)) saved = stored
    else {
      const previous = localStorage.getItem('crossmail.studio.theme')
      if (validTheme(previous)) saved.theme = previous
    }
  } catch {
    // A sandboxed demo can have no local storage.
  }
  return {
    theme: validTheme(link) ? link : saved.theme,
    size: saved.size,
    reduceMotion: saved.reduceMotion,
    enterSends: saved.enterSends ?? true,
    reviewAll: saved.reviewAll ?? false,
    quietDelivery: saved.quietDelivery ?? false,
    temporary: false,
  }
}

// Read once per page load, before mounting any composer. A missing file
// preserves choices from earlier releases. A damaged file must not silently
// turn off review or re-enable Enter to send.
let nativeChoices: Saved | undefined
let pending: Promise<Saved | undefined> = Promise.resolve(undefined)
export async function loadPreferences() {
  const store = window.webkit?.messageHandlers?.preferenceStore
  if (!store) return
  try {
    const record = await store.postMessage('read')
    if (record === null) {
      const previous = browserPreferences()
      const { temporary: _, ...choices } = previous
      nativeChoices = {
        ...choices,
        temporary: (await store.postMessage(choices).catch(() => false)) !== true,
      }
      return
    }
    if (valid(record)) {
      nativeChoices = { ...record, temporary: false }
      return
    }
  } catch {
    // Settings can still be edited while storage is unavailable.
  }
  nativeChoices = {
    ...defaults,
    reviewAll: true,
    enterSends: false,
    quietDelivery: true,
    temporary: true,
  }
}

export async function flushPreferences() {
  return !(await pending)?.temporary
}

declare global {
  interface Window {
    studioPreferences?: (value: unknown) => Saved | Promise<Saved>
  }
}

// Capture the top visible message before reflow. Preserve an intentional
// scroll to the very end, including histories that only just fit.
function readingPosition() {
  const history = document.querySelector<HTMLElement>('.studio .history')
  if (!history) return
  if (history.scrollHeight - history.clientHeight - history.scrollTop < 2)
    return () => {
      history.scrollTop = history.scrollHeight
    }
  const top = history.getBoundingClientRect().top
  const message = Array.from(history.querySelectorAll<HTMLElement>('.msg')).find(
    (row) => row.getBoundingClientRect().bottom > top,
  )
  if (!message) return
  const previous = message.getBoundingClientRect().top - top
  return () => {
    if (!history.contains(message)) return
    const row = message.getBoundingClientRect()
    history.scrollTop +=
      row.top - history.getBoundingClientRect().top - Math.max(previous, 1 - row.height)
  }
}

// Only the primary view owns persistence. The settings window can read and
// replace these preferences, even if the file viewer blocks storage.
export function usePreferences(native: boolean) {
  const [value, set] = useState(() => nativeChoices ?? browserPreferences())
  const current = useRef(value)
  const restore = useRef<(() => void) | undefined>(undefined)
  useLayoutEffect(() => {
    restore.current?.()
    restore.current = undefined
  }, [value])
  function apply({
    theme,
    size,
    reduceMotion,
    enterSends = true,
    reviewAll = false,
    quietDelivery = false,
  }: Preferences) {
    const choices = { theme, size, reduceMotion, enterSends, reviewAll, quietDelivery }
    const store = native && window.webkit?.messageHandlers?.preferenceStore
    if (store) {
      const save = pending.then(async () => {
        let temporary = false
        try {
          temporary = (await store.postMessage(choices)) !== true
        } catch {
          temporary = true
        }
        nativeChoices = { ...choices, temporary }
        return display(nativeChoices)
      })
      pending = save
      return save
    }
    let temporary = false
    try {
      localStorage.setItem(key, JSON.stringify(choices))
    } catch {
      temporary = true
    }
    return display({ ...choices, temporary })
  }
  function display(next: Saved) {
    const { theme, size } = next
    const url = new URL(location.href)
    if (url.searchParams.has('theme')) {
      url.searchParams.set('theme', theme)
      try {
        history.replaceState(null, '', url)
      } catch {
        /* Local files may restrict history. */
      }
    }
    if (size !== current.current.size) restore.current ??= readingPosition()
    current.current = next
    set(next)
    return next
  }
  useLayoutEffect(() => {
    if (!native) return
    window.studioPreferences = (update) => {
      if (update === null) return pending.then(() => current.current)
      if (!valid(update)) throw new Error('Invalid appearance')
      return apply(update)
    }
    return () => {
      delete window.studioPreferences
    }
  }, [native])
  return { value, apply }
}
