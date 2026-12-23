import { decodeHTMLStrict } from 'entities'
import { Marked, type MarkedToken, type Token } from 'marked'

// Only tokenize. Neither the browser nor the native shell should interpret a message as HTML.
// Keep the same control-character policy as the mailbox reader after decoding entities.
export function prose(text: string) {
  if (!text.includes('&')) return text
  return decodeHTMLStrict(text).replace(/(?![\n\t\u200c-\u200f])[\p{Cc}\p{Cf}\p{Cs}]/gu, '�')
}

// Treat terminal tables as preformatted blocks while leaving the surrounding prose
// and ordinary fenced code to the Markdown lexer.
const lexer = new Marked({
  gfm: true,
  breaks: true,
  extensions: [
    {
      name: 'terminalTable',
      level: 'block',
      start: (src) => src.search(/\n[ \t]*[╔┌┏╭][─━═]{2}/u),
      tokenizer(src) {
        const match =
          /^[ \t]*[╔┌┏╭][─━═]{2}[^\n]*\n(?:[ \t]*[│┃║├┣╠][^\n]*\n)+[ \t]*[╚└┗╰][─━═]{2}[^\n]*(?:\n|$)/u.exec(
            src,
          )
        if (!match) return
        const raw = match[0]
        return { type: 'code', raw, text: raw.trimEnd(), lang: 'text' }
      },
    },
  ],
})

function asCode(text: string, lang: string): MarkedToken[] {
  return [{ type: 'code', raw: text, text, lang }]
}

export function tokensFor(text: string): MarkedToken[] | undefined {
  // Pages are limited to 64k Unicode characters. Bound syntax density independently
  // of length so large machine dumps can use the plain, selectable reading path.
  if (text.length > 128000 || !text.trim()) return
  if (/^diff --git |^--- [^\n]+\n\+\+\+ [^\n]+\n@@ /.test(text)) return asCode(text, 'diff')
  if (/^\s*[[{]/.test(text) && /[\]}]\s*$/.test(text)) {
    try {
      JSON.parse(text)
      return asCode(text, 'json')
    } catch {
      // It could be a reference, or ordinary prose in brackets.
    }
  }
  const lines = text.split('\n')
  if (lines.length > 2000 || (text.match(/[*_~<>|\[\]`]/g)?.length ?? 0) > 6000) return
  if (lines.some((line) => line.split('|', 66).length > 65)) return
  try {
    const tokens = lexer.lexer(text)
    const references = new Set<string>()
    let remaining = 4000
    function fits(input: Token[], depth: number): boolean {
      if (depth > 24) return false
      for (const t of input as MarkedToken[]) {
        if (--remaining < 0) return false
        if (t.type === 'link' || t.type === 'image') references.add(t.href)
        if (t.type === 'list' && !fits(t.items, depth + 1)) return false
        if (t.type === 'table') {
          for (const row of [t.header, ...t.rows]) {
            for (const cell of row) {
              if (--remaining < 0 || !fits(cell.tokens, depth + 1)) return false
            }
          }
        }
        if ('tokens' in t && t.tokens && !fits(t.tokens, depth + 1)) return false
      }
      return true
    }
    if (!fits(tokens, 0)) return
    // An unreferenced line like [CI]: pending is useful agent output, not invisible metadata.
    return (tokens as MarkedToken[]).filter((t) => t.type !== 'def' || !references.has(t.href))
  } catch {
    // Incomplete or excessively nested input must never take down the thread.
  }
}

function unstyled(tokens: Token[]): string {
  return (tokens as MarkedToken[])
    .map((t) => {
      switch (t.type) {
        case 'br':
        case 'space':
        case 'hr':
          return ' '
        case 'def':
          return t.raw
        case 'table':
          return [t.header, ...t.rows].flatMap((r) => r.map((c) => unstyled(c.tokens))).join(' · ')
        case 'list':
          return t.items.map((item) => unstyled(item.tokens)).join(' · ')
        case 'checkbox':
          return t.checked ? '☑ ' : '☐ '
        case 'code':
        case 'codespan':
        case 'escape':
          return t.text
        case 'html':
          return /^<br\s*\/?>$/i.test(t.text) ? ' ' : t.text
        case 'text':
          return t.tokens ? unstyled(t.tokens) : prose(t.text)
        case 'link':
        case 'image':
          return unstyled(t.tokens) || t.href
        case 'paragraph':
        case 'heading':
        case 'blockquote':
          return unstyled(t.tokens) + ' '
        default:
          return unstyled(t.tokens)
      }
    })
    .join('')
}

// A preview is presentation only. Never use it to form a reply, id or outgoing envelope.
export function previewText(text: string): string {
  if (!/[*_`~\[\n&]|^ {0,3}(?:>|#|[-+]\s)/.test(text)) return text
  const tokens = tokensFor(text)
  return (tokens && unstyled(tokens).replace(/\s+/g, ' ').trim()) || text
}
