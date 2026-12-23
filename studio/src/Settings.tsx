import { Check, MessageSquare, Palette, RotateCcw, Settings as Gear, X } from 'lucide-react'
import {
  createContext,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { Portrait } from './Profile'
import { StudioMark, themes } from './Theme'
import {
  defaults,
  Writing,
  ReduceMotion,
  sizes,
  usePreferences,
  valid,
  type Preferences,
  type Saved,
} from './preferences'
import './settings.css'

const OpenSettings = createContext<() => void>(() => {})

export function SettingsButton({ onOpen }: { onOpen?: () => void }) {
  const open = useContext(OpenSettings)
  return (
    <button
      type="button"
      className="settings-button"
      aria-haspopup="dialog"
      onClick={() => {
        onOpen?.()
        open()
      }}
    >
      <Gear aria-hidden="true" /> Settings
      <kbd aria-hidden="true">{/Mac|iPhone|iPad/.test(navigator.platform) ? '⌘,' : 'Ctrl+,'}</kbd>
    </button>
  )
}

export function StudioFrame({ children, live = false }: { children: ReactNode; live?: boolean }) {
  const host = live ? window.webkit?.messageHandlers?.openSettings : undefined
  const { value, apply } = usePreferences(!!host)
  const [visible, show] = useState(false)
  const dialog = useRef<HTMLDialogElement>(null)
  function open() {
    if (host) void host.postMessage('open').catch(() => show(true))
    else if (!document.querySelector('dialog[open]')) show(true)
  }
  useEffect(() => {
    if (
      !live &&
      (new URLSearchParams(location.search).has('appearance') ||
        location.pathname.toLowerCase().endsWith('/palettes.html'))
    )
      show(true)
    function shortcut(e: KeyboardEvent) {
      if (e.key !== ',' || (!e.metaKey && !e.ctrlKey) || e.altKey || e.shiftKey) return
      e.preventDefault()
      if (!e.repeat) open()
    }
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  }, [live, host])
  function dismiss() {
    // The browser queues its close event. Do not let a late event dismiss
    // a new dialog opened immediately with the shortcut.
    dialog.current?.close()
    show(false)
  }
  useLayoutEffect(() => {
    if (visible) dialog.current?.showModal()
  }, [visible])
  return (
    <OpenSettings.Provider value={open}>
      <ReduceMotion.Provider value={value.reduceMotion}>
        <div
          className={live ? 'studio live' : 'studio'}
          data-theme={value.theme}
          data-size={value.size}
          data-reduce-motion={value.reduceMotion}
        >
          {live && value.temporary && (
            <div className="toast settings-warning" role="status">
              Your settings are temporary.
              <button className="link" onClick={open}>
                Check settings
              </button>
            </div>
          )}
          <Writing.Provider value={value}>{children}</Writing.Provider>
          {visible && (
            <dialog
              ref={dialog}
              aria-label="Settings"
              className="settings-dialog"
              onCancel={(e) => {
                e.preventDefault()
                dismiss()
              }}
            >
              <div className="settings-bar">
                Settings
                <button type="button" aria-label="Close settings" onClick={dismiss}>
                  <X />
                </button>
              </div>
              <Appearance value={value} change={apply} live={live} />
            </dialog>
          )}
        </div>
      </ReduceMotion.Provider>
    </OpenSettings.Provider>
  )
}

// A separate AppKit window, served by the same offline HTML. This entry point
// does not mount Desktop or install a mailbox bridge, poller or draft handler.
export function SettingsWindow() {
  const port = window.webkit!.messageHandlers!.studioSettings!
  const [value, set] = useState<Saved>()
  const [error, fail] = useState(false)
  const serial = useRef(0)
  async function sync(next: Preferences | null) {
    const request = ++serial.current
    if (next) set({ ...next, temporary: value?.temporary ?? false })
    try {
      const reply = await port.postMessage(next ?? 'read')
      if (!valid(reply) || !('temporary' in reply) || typeof reply.temporary !== 'boolean')
        throw Error()
      if (request === serial.current) {
        set({ ...reply, temporary: reply.temporary })
        fail(false)
      }
    } catch {
      if (request === serial.current) fail(true)
    }
  }
  useEffect(() => {
    void sync(null)
    function close(e: KeyboardEvent) {
      if (e.key === 'Escape') void port.postMessage('close').catch(() => fail(true))
    }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [])
  return (
    <div
      className="studio settings-window"
      data-theme={value?.theme ?? defaults.theme}
      data-size={value?.size}
      data-reduce-motion={value?.reduceMotion}
    >
      {error ? (
        <div role="alert" className="settings-problem">
          Crossmail couldn’t sync your settings.
          <button type="button" onClick={() => void sync(null)}>
            Reload settings
          </button>
        </div>
      ) : (
        value && <Appearance value={value} change={sync} live />
      )}
    </div>
  )
}

function Appearance({
  value,
  change,
  live,
}: {
  value: Saved
  change: (next: Preferences) => void
  live: boolean
}) {
  const { theme, size, reduceMotion, enterSends, reviewAll, quietDelivery, temporary } = value
  const [messages, section] = useState(false)
  const [system, follow] = useState(() => matchMedia('(prefers-reduced-motion: reduce)').matches)
  useEffect(() => {
    const query = matchMedia('(prefers-reduced-motion: reduce)')
    function update() {
      follow(query.matches)
    }
    query.addEventListener('change', update)
    return () => query.removeEventListener('change', update)
  }, [])
  const pristine =
    theme === defaults.theme &&
    size === defaults.size &&
    !reduceMotion &&
    (!live || (enterSends && !reviewAll && !quietDelivery))
  function patch(update: Partial<Preferences>) {
    change({ theme, size, reduceMotion, enterSends, reviewAll, quietDelivery, ...update })
  }
  return (
    <section className="settings-pane" aria-labelledby="appearance-title">
      {live && (
        <div className="settings-sections" role="group" aria-label="Settings sections">
          <button type="button" aria-pressed={!messages} onClick={() => section(false)}>
            <Palette /> Appearance
          </button>
          <button type="button" aria-pressed={messages} onClick={() => section(true)}>
            <MessageSquare /> Messages
          </button>
        </div>
      )}
      <div className="settings-heading">
        <h1 id="appearance-title">{messages ? 'Messages' : 'Appearance'}</h1>
        <button type="button" disabled={pristine && !temporary} onClick={() => change(defaults)}>
          <RotateCcw aria-hidden="true" /> Restore defaults
        </button>
      </div>
      {!messages && (
        <>
          <div className="theme-grid" role="radiogroup" aria-label="Color theme">
            {themes.map(([id, name, description]) => (
              <label key={id} title={description}>
                <input
                  type="radio"
                  name="color-theme"
                  value={id}
                  checked={theme === id}
                  onChange={() => patch({ theme: id })}
                />
                <span className="swatch" data-theme={id} aria-hidden="true">
                  <span className="sample-rail">
                    <StudioMark />
                    <i />
                    <i />
                    <i />
                  </span>
                  <span className="sample-chat">
                    <i />
                    <b />
                    <i />
                  </span>
                </span>
                <span className="theme-name">
                  {name}
                  {id === theme && <Check aria-hidden="true" />}
                </span>
              </label>
            ))}
          </div>
          <div className="settings-row text-row">
            <div>
              <h2 id="reading-title">Message text size</h2>
              <div className="type-preview" aria-hidden="true">
                <Portrait id={1} variant={0} width={25} />
                Ready for review.
              </div>
            </div>
            <div className="reading-choices" role="radiogroup" aria-labelledby="reading-title">
              {sizes.map(([id, name]) => (
                <label key={id}>
                  <input
                    type="radio"
                    name="text-size"
                    value={id}
                    checked={size === id}
                    onChange={() => patch({ size: id })}
                  />
                  {name}
                </label>
              ))}
            </div>
          </div>
          <label className="settings-row motion-row">
            <span>
              <strong>Reduce motion</strong>
              <small id="motion-hint">
                {system
                  ? 'Enabled in system settings.'
                  : 'Skip walking animations and transitions.'}
              </small>
            </span>
            <input
              type="checkbox"
              role="switch"
              aria-label="Reduce motion"
              aria-describedby="motion-hint"
              disabled={system}
              checked={system || reduceMotion}
              onChange={(e) => patch({ reduceMotion: e.target.checked })}
            />
          </label>
        </>
      )}
      {messages && (
        <>
          <label className="settings-row motion-row sending-row">
            <span>
              <strong>Enter to send</strong>
              <small id="enter-hint">
                {enterSends
                  ? 'Shift + Enter starts a new line.'
                  : 'Enter starts a new line. Shift + Enter sends.'}{' '}
                ⌘ + Enter always uses the send shortcut.
              </small>
            </span>
            <input
              type="checkbox"
              role="switch"
              aria-label="Enter to send"
              aria-describedby="enter-hint"
              checked={enterSends}
              onChange={(e) => patch({ enterSends: e.target.checked })}
            />
          </label>
          <label className="settings-row motion-row">
            <span>
              <strong>Review every message</strong>
              <small>
                Preview even ordinary messages before sending. Crossmail always asks before sharing
                files, writing to a new contact or group, or assigning work.
              </small>
            </span>
            <input
              type="checkbox"
              role="switch"
              aria-label="Review every message"
              checked={reviewAll}
              onChange={(e) => patch({ reviewAll: e.target.checked })}
            />
          </label>
          <label className="settings-row motion-row">
            <span>
              <strong>Start direct messages as FYI</strong>
              <small>
                Prefer quiet delivery for new drafts. You can change it for each message. Replies to
                open requests can still alert the recipient.
              </small>
            </span>
            <input
              type="checkbox"
              role="switch"
              aria-label="Start direct messages as FYI"
              checked={quietDelivery}
              onChange={(e) => patch({ quietDelivery: e.target.checked })}
            />
          </label>
          <div className="settings-row motion-row">
            <span>
              <strong>Dictate a draft</strong>
              <small>
                Click in a message and press the Mac microphone key or your Dictation shortcut. Set
                the shortcut and language in System Settings › Keyboard. Check the text before
                sending.
              </small>
            </span>
          </div>
          <p className="message-note">Each agent controls when it reads mail or wakes up.</p>
        </>
      )}
      {temporary && (
        <p role="status">Storage is unavailable. These settings will last until you reload.</p>
      )}
    </section>
  )
}
