import { useEffect, useRef, useState } from 'react'
import { File, FileText, FileVideo, Image, Music, Paperclip, X } from 'lucide-react'
import { call, explain, type Attachment, type Draft } from './api'
import './attachments.css'

function displaySize(bytes: number) {
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1048576) return Math.ceil(bytes / 1024) + ' KB'
  return Number((bytes / 1048576).toFixed(1)) + ' MB'
}

function info(name: string) {
  const ext = name.match(/\.([a-z0-9]{1,12})$/i)?.[1].toLowerCase() || ''
  const icon = /^(png|jpg|jpeg|heic|avif|gif|webp|tif|tiff|bmp)$/.test(ext)
    ? Image
    : /^(mp4|mov|m4v)$/.test(ext)
      ? FileVideo
      : /^(mp3|wav|m4a|aac)$/.test(ext)
        ? Music
        : /^(txt|pdf)$/.test(ext)
          ? FileText
          : File
  return {
    icon,
    type: ext.toUpperCase() || 'File',
    action: icon === File ? 'Show in Finder' : 'Preview',
  }
}

export function Attachments({
  scope,
  files,
  remove,
  busy,
}: {
  scope: string
  files?: Attachment[]
  remove?: (file: Attachment) => void
  busy?: boolean
}) {
  const [pending, setPending] = useState('')
  const [failure, failed] = useState('')
  async function open(item: Attachment) {
    if (pending) return
    failed('')
    setPending(item.id)
    try {
      await call('previewFile', { file: item }, scope)
    } catch (error) {
      failed(explain(error))
    } finally {
      setPending('')
    }
  }
  if (!files?.length) return null
  return (
    <div className="files-wrap">
      <div className="file-list" role="list" aria-label="Attachments">
        {files.map((f) => {
          const { icon: Icon, type, action } = info(f.name)
          return (
            <div key={f.id} className="file-item" role="listitem">
              <button
                type="button"
                className="file-preview"
                disabled={!!pending}
                onClick={() => open(f)}
                title={action + ' · ' + f.name}
                aria-label={action + ' ' + f.name}
              >
                <Icon />
                <span>
                  <b dir="auto">{f.name}</b>
                  <small>
                    {pending === f.id ? 'Opening…' : type + ' · ' + displaySize(f.size)}
                  </small>
                </span>
              </button>
              {remove && (
                <button
                  type="button"
                  className="file-remove"
                  disabled={busy}
                  onClick={() => {
                    failed('')
                    remove(f)
                  }}
                  aria-label={'Remove ' + f.name}
                  title="Remove"
                >
                  <X />
                </button>
              )}
            </div>
          )
        })}
      </div>
      {failure && (
        <p className="files-error" role="alert">
          {failure}
        </p>
      )}
    </div>
  )
}

// Hold the editor to its original workspace and form while the system picker is open.
// Only a bridge result can add an attachment, never a URL typed into the message.
export function useFiles(
  scope: string,
  form: string,
  draft: Draft,
  change: (patch: Partial<Draft>) => void,
) {
  const [busy, wait] = useState(false)
  const [error, failed] = useState('')
  const current = useRef<symbol | undefined>(undefined)
  useEffect(
    () => () => {
      current.current = undefined
    },
    [scope, form],
  )
  const files = draft.files ?? []
  function update(next: Attachment[]) {
    change({ files: next })
    failed('')
  }
  async function choose() {
    if (current.current) return
    const ticket = Symbol()
    current.current = ticket
    wait(true)
    failed('')
    try {
      const items = await call<Attachment[] | null>('chooseFiles', { prior: files }, scope)
      if (items?.length && current.current === ticket) update([...files, ...items])
    } catch (cause) {
      if (current.current === ticket) failed(explain(cause))
    } finally {
      if (current.current === ticket) {
        current.current = undefined
        wait(false)
      }
    }
  }
  const label = files.length === 8 ? 'Eight files attached' : 'Attach files'
  return {
    busy,
    ready: !busy && !!(draft.body.trim() || files.length),
    list: (
      <>
        <Attachments
          scope={scope}
          files={files}
          busy={busy}
          remove={(item) => update(files.filter((f) => f.id !== item.id))}
        />
        {error && (
          <p className="files-error" role="alert">
            {error}
          </p>
        )}
      </>
    ),
    button: (
      <button
        className="file-add"
        type="button"
        disabled={busy || files.length >= 8}
        title={label + ' · 256 MB total'}
        aria-label={label}
        aria-busy={busy}
        onClick={choose}
      >
        <Paperclip />
        {busy && <span role="status">Attaching…</span>}
      </button>
    ),
  }
}
