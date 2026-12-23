import { useEffect, useState, type RefObject } from 'react'
import { TextQuote } from 'lucide-react'
import type { Message } from './api'

type Choice = { key: string; text: string; left: number; top: number }

// Only quote text visible in a single replyable message. Never read the clipboard,
// or guess an addressee from a selection spanning more than one speaker.
function selected(history: HTMLElement | null): Choice | undefined {
  const selection = window.getSelection()
  if (!history || !selection || selection.isCollapsed || selection.rangeCount !== 1) return
  const range = selection.getRangeAt(0)
  const container = range.commonAncestorContainer
  const element = container instanceof Element ? container : container.parentElement
  const field = element?.closest<HTMLElement>('[data-quote-key]')
  const key = field?.dataset.quoteKey
  if (!field || !key || !history.contains(field)) return
  if (Array.from(field.querySelectorAll('button')).some((button) => range.intersectsNode(button)))
    return
  const text = selection.toString().trim()
  if (!text) return
  const bounds = history.getBoundingClientRect()
  const rect = range.getBoundingClientRect()
  if (rect.bottom < bounds.top || rect.top > bounds.bottom) return
  return {
    key,
    text,
    left: Math.min(Math.max(bounds.left + 5, rect.left), bounds.right - 156),
    top: rect.top > bounds.top + 40 ? rect.top - 39 : Math.min(rect.bottom + 6, bounds.bottom - 38),
  }
}

export function SelectionQuote({
  history,
  rows,
  onReply,
}: {
  history: RefObject<HTMLDivElement | null>
  rows: Message[]
  onReply: (message: Message, excerpt: string) => void
}) {
  const [choice, setChoice] = useState<Choice>()
  useEffect(() => {
    const list = history.current
    const update = () => setChoice(selected(list))
    const hide = () => setChoice(undefined)
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') hide()
    }
    document.addEventListener('selectionchange', update)
    document.addEventListener('keydown', escape)
    list?.addEventListener('scroll', hide)
    window.addEventListener('resize', hide)
    return () => {
      document.removeEventListener('selectionchange', update)
      document.removeEventListener('keydown', escape)
      list?.removeEventListener('scroll', hide)
      window.removeEventListener('resize', hide)
    }
  }, [history])
  const message = choice && rows.find((m) => m.key === choice.key)
  if (!message || !choice) return null
  return (
    <button
      className="quote-selection"
      style={{ left: choice.left, top: choice.top }}
      onMouseDown={(e) => e.preventDefault()}
      onClick={() => {
        window.getSelection()?.removeAllRanges()
        setChoice(undefined)
        onReply(message, choice.text)
      }}
    >
      <TextQuote /> Quote selection
    </button>
  )
}
