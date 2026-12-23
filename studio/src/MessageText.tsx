import { Fragment, memo, useEffect, useState, type ReactNode, type Ref } from 'react'
import { Check, CodeXml, Copy, Eye, Image as ImageIcon, WrapText } from 'lucide-react'
import type { MarkedToken, Token, Tokens } from 'marked'
import { prose, tokensFor } from './markdown'
import './markdown.css'

function copySelection(text: string, button: HTMLButtonElement) {
  // A bundled file in a WebView may have no async clipboard. Keep focus in the current dialog.
  const field = document.createElement('textarea')
  field.readOnly = true
  field.className = 'md-copy-buffer'
  field.value = text
  const active = document.activeElement
  const container = button.closest('dialog') || document.body
  container.append(field)
  try {
    field.focus({ preventScroll: true })
    field.select()
    return document.execCommand('copy')
  } finally {
    field.remove()
    if (active instanceof HTMLElement) active.focus({ preventScroll: true })
  }
}

function CopyText({
  text,
  label,
  iconOnly = false,
}: {
  text: string
  label: string
  iconOnly?: boolean
}) {
  const [result, setResult] = useState<'copied' | 'failed'>()
  useEffect(() => {
    if (!result) return
    const timer = window.setTimeout(() => setResult(undefined), result === 'failed' ? 4500 : 1800)
    return () => window.clearTimeout(timer)
  }, [result])
  async function copy(button: HTMLButtonElement) {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text)
        setResult('copied')
        return
      }
    } catch {
      // Try the WebView's selection-based copy while the click is still active.
    }
    try {
      setResult(copySelection(text, button) ? 'copied' : 'failed')
    } catch {
      setResult('failed')
    }
  }
  return (
    <button
      className="md-copy"
      data-state={result}
      type="button"
      title={label}
      aria-label={label}
      onClick={(e) => void copy(e.currentTarget)}
    >
      {result === 'copied' ? <Check /> : <Copy />}
      <span
        role="status"
        className={result === 'failed' ? 'md-failure' : iconOnly ? 'md-sr' : undefined}
      >
        {result === 'failed'
          ? 'Couldn’t copy. Select the text and copy it manually.'
          : result
            ? 'Copied'
            : iconOnly
              ? ''
              : 'Copy'}
      </span>
    </button>
  )
}

export function MessageTools({
  text,
  raw,
  toggle,
  part = false,
}: {
  text?: string
  raw: boolean
  toggle: () => void
  part?: boolean
}) {
  const label = raw ? 'Show formatted message' : 'Show original text'
  return (
    <>
      <button
        className="md-source"
        type="button"
        aria-label={label}
        title={label}
        aria-pressed={raw}
        onClick={toggle}
      >
        {raw ? <Eye /> : <CodeXml />}
      </button>
      {text && (
        <CopyText text={text} label={part ? 'Copy this part' : 'Copy original message'} iconOnly />
      )}
    </>
  )
}

function CodeBlock({ token, compact }: { token: Tokens.Code; compact: boolean }) {
  const [wrap, setWrap] = useState(false)
  const language = token.lang?.split(/\s+/)[0]
  return (
    <div className="md-code" data-wrap={wrap}>
      <div className="md-code-bar">
        <bdi>{language || 'Code'}</bdi>
        {!compact && (
          <>
            <span className="space" />
            <button
              type="button"
              aria-label="Wrap lines"
              title="Wrap lines"
              aria-pressed={wrap}
              onClick={() => setWrap(!wrap)}
            >
              <WrapText />
            </button>
            <CopyText text={token.text} label="Copy code" />
          </>
        )}
      </div>
      <pre dir="ltr" tabIndex={compact ? undefined : 0} aria-label={language || 'Code block'}>
        <code>{token.text}</code>
      </pre>
    </div>
  )
}

// A closed vocabulary of React nodes. No HTML injection, external navigation, images,
// active task inputs or message-provided attributes. Preserve the copyable destination.
function render(tokens: Token[], compact: boolean): ReactNode {
  const children = (items: Token[]) => render(items, compact)
  function node(t: MarkedToken): ReactNode {
    switch (t.type) {
      case 'space':
        return null
      case 'br':
        return <br />
      case 'hr':
        return <hr />
      case 'paragraph':
        return <p dir="auto">{children(t.tokens)}</p>
      case 'heading': {
        const Heading = (['h1', 'h2', 'h3', 'h4', 'h5', 'h6'] as const)[t.depth - 1]
        return <Heading dir="auto">{children(t.tokens)}</Heading>
      }
      case 'strong':
        return <strong>{children(t.tokens)}</strong>
      case 'em':
        return <em>{children(t.tokens)}</em>
      case 'del':
        return <del>{children(t.tokens)}</del>
      case 'text':
        return t.tokens ? children(t.tokens) : prose(t.text)
      case 'escape':
        return t.text
      case 'codespan':
        return <code dir="auto">{t.text}</code>
      case 'code':
        return <CodeBlock token={t} compact={compact} />
      case 'blockquote':
        return <blockquote>{children(t.tokens)}</blockquote>
      case 'list':
        return t.ordered ? (
          <ol start={t.start === '' ? 1 : t.start}>{children(t.items)}</ol>
        ) : (
          <ul>{children(t.items)}</ul>
        )
      case 'list_item':
        return (
          <li className={t.task ? 'md-task' : undefined} dir="auto">
            {children(t.tokens)}
          </li>
        )
      case 'checkbox':
        return (
          <span role="img" aria-label={t.checked ? 'Completed' : 'Open'} className="md-check">
            {t.checked ? '☑' : '☐'}
          </span>
        )
      case 'table': {
        const cells = (row: Tokens.TableCell[]) =>
          row.map((cell, i) => {
            const Cell = cell.header ? 'th' : 'td'
            return (
              <Cell
                key={i}
                scope={cell.header ? 'col' : undefined}
                dir="auto"
                style={{ textAlign: cell.align || 'start' }}
              >
                {children(cell.tokens)}
              </Cell>
            )
          })
        return (
          <div
            className="md-table"
            tabIndex={compact ? undefined : 0}
            role="region"
            aria-label="Message table"
          >
            <table>
              <thead>
                <tr>{cells(t.header)}</tr>
              </thead>
              <tbody>
                {t.rows.map((row, i) => (
                  <tr key={i}>{cells(row)}</tr>
                ))}
              </tbody>
            </table>
          </div>
        )
      }
      case 'link':
      case 'image': {
        const image = t.type === 'image'
        const target = t.href
        const label = image ? t.text || 'Image' : t.text
        const auto = !image && t.autolink
        const same = auto || label === target
        return (
          <span className="md-reference" title={t.title || undefined}>
            {image && <ImageIcon aria-label="Image reference" />}
            {auto ? t.text : t.text ? children(t.tokens) : label}
            {!same && target && (
              <bdi className="md-destination" dir="ltr">
                {label ? ' (' + target + ')' : target}
              </bdi>
            )}
          </span>
        )
      }
      case 'html': {
        if (/^<br\s*\/?>$/i.test(t.text.trim())) return <br />
        return t.block ? <div className="md-literal">{t.text}</div> : t.text
      }
      case 'def':
        return <div className="md-literal">{t.raw}</div>
    }
  }
  return (tokens as MarkedToken[]).map((t, i) => <Fragment key={i}>{node(t)}</Fragment>)
}

export const MessageText = memo(function MessageText({
  text,
  raw = false,
  compact = false,
}: {
  text: string
  raw?: boolean
  compact?: boolean
}) {
  const tokens = raw ? undefined : tokensFor(text)
  if (!tokens?.length) {
    return (
      <div className="md-literal" dir="auto">
        {text}
      </div>
    )
  }
  return <div className="markdown">{render(tokens, compact)}</div>
})

// A long brief, table or checklist should not become a page-sized heading.
export function Question({ text, heading }: { text: string; heading?: Ref<HTMLHeadingElement> }) {
  const [raw, toggle] = useState(false)
  const tokens = text.length <= 150 && !text.includes('\n') ? tokensFor(text) : undefined
  const line = tokens?.length === 1 && tokens[0]
  if (line && (line.type === 'paragraph' || line.type === 'heading')) {
    return (
      <h1 ref={heading} tabIndex={-1} dir="auto">
        {render(line.tokens, false)}
      </h1>
    )
  }
  return (
    <>
      <div className="md-question-heading">
        <h1 ref={heading} tabIndex={-1}>
          Original question
        </h1>
        <div className="md-tools">
          <MessageTools text={text} raw={raw} toggle={() => toggle(!raw)} />
        </div>
      </div>
      <div className="msg-text md-question" tabIndex={0}>
        <MessageText text={text} raw={raw} />
      </div>
    </>
  )
}

// Source mode belongs to a message, not a slot that may show a newer reply.
export function useOriginals() {
  const [ids, set] = useState<string[]>([])
  return {
    original: (key: string) => ids.includes(key),
    toggle: (key: string) =>
      set((prev) => (prev.includes(key) ? prev.filter((id) => id !== key) : [...prev, key])),
  }
}
