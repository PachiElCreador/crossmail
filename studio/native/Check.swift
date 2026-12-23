#if STUDIO_QA
    import AppKit
    import WebKit
    import Foundation

    /// Compiled only into the separate local check target. The production binary has no
    /// scripting interface or test options. All write checks require a synthetic mailbox.
    @MainActor
    final class NativeCheck {
        let web: WKWebView
        let env = ProcessInfo.processInfo.environment
        let mailbox: LocalMailbox
        init(web: WKWebView, mailbox: LocalMailbox) {
            self.web = web
            self.mailbox = mailbox
        }

        enum Failed: Error { case didNotRender, missingFixture, unexpectedState, noImage }
        var folder: URL { URL(fileURLWithPath: env["STUDIO_CHECK_OUTPUT"]!) }

        func start() {
            Task { @MainActor in
                do {
                    try await run()
                    print("Native checks passed.")
                    NSApp.perform(
                        #selector(NSApplication.terminate(_:)), with: nil, afterDelay: 0,
                        inModes: [.default, .common])
                } catch {
                    fputs("Native check failed: \(error)\n", stderr)
                    try? await snapshot("failure")
                    exit(2)
                }
            }
        }

        func evaluate(_ code: String) async throws -> String {
            return try await web.evaluateJavaScript(code) as? String ?? ""
        }

        func waitFor(_ selector: String, in target: WKWebView? = nil) async throws {
            for _ in 0..<130 {
                let ok = try? await (target ?? web).evaluateJavaScript(
                    "!!document.querySelector('\(selector)')")
                if ok as? Bool == true { return }
                try await Task.sleep(nanoseconds: 150_000_000)
            }
            fputs("Did not find \(selector)\n", stderr)
            throw Failed.didNotRender
        }

        func snapshot(_ name: String, in target: WKWebView? = nil) async throws {
            try await Task.sleep(nanoseconds: 270_000_000)
            let config = WKSnapshotConfiguration()
            config.snapshotWidth = target == nil ? 1360 : 1240
            let image = try await (target ?? web).takeSnapshot(configuration: config)
            guard let data = image.tiffRepresentation, let bitmap = NSBitmapImageRep(data: data),
                let png = bitmap.representation(using: .png, properties: [:])
            else { throw Failed.noImage }
            try png.write(to: folder.appendingPathComponent("native-\(name).png"))
            print("Captured \(name)")
        }

        private var settingsWindows: [NSWindow] {
            NSApp.windows.filter { $0.identifier == StudioSettings.identifier && $0.isVisible }
        }

        private func showSettings(fromSidebar: Bool = false) async throws -> WKWebView {
            guard let menu = NSApp.mainMenu?.items.first?.submenu,
                let item = menu.item(withTitle: "Settings…"), item.keyEquivalent == ",",
                item.keyEquivalentModifierMask == .command
            else { throw Failed.unexpectedState }
            if fromSidebar {
                _ = try await evaluate("document.querySelector('.settings-button').click()")
            } else {
                menu.performActionForItem(at: menu.index(of: item))
            }
            for _ in 0..<100 {
                if let panel = settingsWindows.first, let child = panel.contentView as? WKWebView {
                    guard settingsWindows.count == 1, panel !== web.window,
                        child.configuration.websiteDataStore.isPersistent == false
                    else { throw Failed.unexpectedState }
                    try await waitFor(".settings-pane", in: child)
                    guard
                        try await child.evaluateJavaScript(
                            """
                                !window.webkit.messageHandlers.studio && !window.webkit.messageHandlers.preferenceStore &&
                                !window.studioSaveBeforeQuit &&
                                !document.querySelector('.live') && (document.querySelectorAll('.theme-grid input').length === 6 ||
                                  document.querySelectorAll('.settings-pane input[role=switch]').length === 3)
                            """) as? Bool == true
                    else { throw Failed.unexpectedState }
                    return child
                }
                try await Task.sleep(nanoseconds: 50_000_000)
            }
            throw Failed.didNotRender
        }

        private func restoreAppearance() async throws {
            let child = try await showSettings()
            _ = try await child.evaluateJavaScript("document.querySelector('.settings-heading button').click()")
            try await waitFor(".studio[data-theme=original][data-size=default][data-reduce-motion=false]")
            try await waitFor(".settings-heading button:disabled", in: child)
            child.window?.performClose(nil)
            guard settingsWindows.isEmpty, web.window?.isVisible == true else { throw Failed.unexpectedState }
        }

        /// Deliver the key equivalent to this test app's own menu only.
        private func shortcut(_ key: String, code: UInt16, in target: NSWindow?) throws {
            print(
                "Testing Command-\(key), active=\(NSApp.isActive), key matches=\(NSApp.keyWindow === target), windows=\(settingsWindows.count)"
            )
            guard let target,
                let event = NSEvent.keyEvent(
                    with: .keyDown, location: .zero, modifierFlags: .command,
                    timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: target.windowNumber,
                    context: nil,
                    characters: key, charactersIgnoringModifiers: key, isARepeat: false, keyCode: code),
                NSApp.mainMenu?.performKeyEquivalent(with: event) == true
            else { throw Failed.unexpectedState }
            print("Key equivalent received, windows=\(settingsWindows.count)")
        }

        private func checkSettings() async throws {
            let child = try await showSettings(fromSidebar: true)
            let again = try await showSettings()
            guard child === again else { throw Failed.unexpectedState }
            try await snapshot("settings", in: child)
            _ = try await child.evaluateJavaScript(
                "document.querySelector('.settings-sections button:last-child').click()")
            try await waitFor(".sending-row", in: child)
            guard try await child.evaluateJavaScript("""
                (() => {
                    const tabs = document.querySelectorAll('.settings-sections button')
                    return tabs[1].getAttribute('aria-pressed') === 'true' &&
                      getComputedStyle(tabs[1]).backgroundColor !== getComputedStyle(tabs[0]).backgroundColor &&
                      document.querySelector('.settings-pane').scrollHeight <= innerHeight
                })()
                """) as? Bool == true else { throw Failed.unexpectedState }
            try await snapshot("settings-messages", in: child)
            _ = try await child.evaluateJavaScript(
                "document.querySelector('.settings-sections button:first-child').click()")
            try await waitFor("input[value=sage]", in: child)
            _ = try await child.evaluateJavaScript(
                """
                    document.querySelector('input[value=sage]').click()
                    document.querySelector('input[value=larger]').click()
                    document.querySelector('.motion-row input').click()
                """)
            try await waitFor(".studio[data-theme=sage][data-size=larger]")
            try await waitFor(".motion-row input:checked", in: child)
            guard
                try await child.evaluateJavaScript(
                    """
                        document.querySelector('.settings-pane').scrollHeight <= innerHeight &&
                        getComputedStyle(document.querySelector('.type-preview')).fontSize === '18px'
                    """) as? Bool == true
            else { throw Failed.unexpectedState }
            try await snapshot("settings-sage", in: child)
            _ = try await child.evaluateJavaScript(
                "window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}))")
            for _ in 0..<30 {
                if settingsWindows.isEmpty { break }
                try await Task.sleep(nanoseconds: 50_000_000)
            }
            guard settingsWindows.isEmpty, web.window?.isVisible == true else { throw Failed.unexpectedState }
            try shortcut(",", code: 43, in: web.window)
            guard settingsWindows.count == 1 else { throw Failed.unexpectedState }
            let next = try await showSettings()
            guard next !== child else { throw Failed.unexpectedState }
            try await waitFor("input[value=sage]:checked", in: next)
            try await waitFor("input[value=larger]:checked", in: next)
            if env["STUDIO_CHECK_SHORTCUTS"] == "1" {
                // A background process has no key window for the normal responder chain.
                NSApp.activate(ignoringOtherApps: true)
                next.window?.makeKeyAndOrderFront(nil)
                for _ in 0..<50 {
                    if NSApp.isActive && NSApp.keyWindow === next.window { break }
                    try await Task.sleep(nanoseconds: 50_000_000)
                }
                guard NSApp.isActive, NSApp.keyWindow === next.window else { throw Failed.unexpectedState }
                try shortcut("w", code: 13, in: next.window)
                for _ in 0..<30 {
                    if settingsWindows.isEmpty { break }
                    try await Task.sleep(nanoseconds: 50_000_000)
                }
                print("Command-comma and Command-W dispatched to the test app.")
            } else {
                next.window?.performClose(nil)
            }
            guard settingsWindows.isEmpty, web.window?.isVisible == true else { throw Failed.unexpectedState }
            try await restoreAppearance()
            print(
                "Settings menu, single window, live updates, no mailbox port, Escape, reopen and reset passed.")
        }

        func run() async throws {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            guard !web.configuration.websiteDataStore.isPersistent else { throw Failed.unexpectedState }
            if env["STUDIO_CHECK_EMPTY"] != nil {
                try await waitFor(".welcome .new:not(:disabled)")
                if env["STUDIO_CHECK_DAMAGED"] != nil {
                    try await waitFor(".settings-warning")
                    let child = try await showSettings()
                    _ = try await child.evaluateJavaScript(
                        "document.querySelector('.settings-sections button:last-child').click()")
                    try await waitFor("input[aria-label=\"Review every message\"]:checked", in: child)
                    try await waitFor("input[aria-label=\"Enter to send\"]:not(:checked)", in: child)
                } else {
                    guard try await evaluate("document.querySelector('.settings-warning') ? 'bad' : 'ok'") == "ok"
                    else { throw Failed.unexpectedState }
                }
                try await restoreAppearance()
                try await snapshot("welcome")
                return
            }
            let settings = URL(fileURLWithPath: env["STUDIO_CHECK_HOME"]!).resolvingSymlinksInPath()
            let seed = settings.deletingLastPathComponent().appendingPathComponent("Lighthouse/.studio-fixture")
            guard FileManager.default.fileExists(atPath: seed.path) else { throw Failed.missingFixture }
            try await waitFor(".floor")
            guard try await evaluate("document.querySelector('.project span').textContent") == "Lighthouse"
            else { throw Failed.unexpectedState }
            if env["STUDIO_CHECK_RESTART"] != nil {
                try await waitFor(".studio[data-theme=apricot][data-size=large]")
                let child = try await showSettings()
                _ = try await child.evaluateJavaScript(
                    "document.querySelector('.settings-sections button:last-child').click()")
                try await waitFor("input[aria-label=\"Review every message\"]:checked", in: child)
                try await restoreAppearance()
                print("Settings persisted on restart.")
                let shared = try await evaluate(
                    "document.querySelector('nav').innerText.includes('Roundtable')?'yes':''")
                guard shared == "yes" else { throw Failed.unexpectedState }
                _ = try await evaluate("document.querySelector('.worker').click()")
                try await waitFor(".composer textarea")
                guard try await evaluate("document.querySelector('.composer textarea').value") == "Last draft ☕"
                else { throw Failed.unexpectedState }
                try await snapshot("reopened")
                guard await mailbox.stallCheckHelper() else { throw Failed.unexpectedState }
                _ = try await evaluate(
                    "window.dispatchEvent(new CustomEvent('studio-command',{detail:'refresh'}))")
                try await waitFor(".offline")
                try await snapshot("offline")
                _ = try await evaluate(
                    """
                      (()=>{const el=document.querySelector('.composer textarea');
                        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(el,'Still editing offline');
                        el.dispatchEvent(new Event('input',{bubbles:true}));return el.value})()
                    """)
                try await waitFor("dialog[open] .confirm .new")
                _ = try await evaluate("document.querySelector('dialog[open] .confirm .new').click()")
                _ = try await evaluate("document.querySelector('.offline button:last-child').click()")
                try await waitFor(".toast")
                try await waitFor(".composer .saved-draft")
                guard
                    try await evaluate("document.querySelector('.composer textarea').value")
                        == "Still editing offline"
                else { throw Failed.unexpectedState }
                try await snapshot("reconnected")
                print("Stalled helper, offline editing and reconnect passed.")
                return
            }
            try await snapshot("office")
            try await checkSettings()
            _ = try await evaluate(
                "window.dispatchEvent(new CustomEvent('studio-command',{detail:'jump'}))")
            try await waitFor(".jump-field input")
            _ = try await evaluate(
                """
                (() => {const el = document.querySelector('.jump-field input');
                Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,'export');
                el.dispatchEvent(new Event('input',{bubbles:true}));return el.value})()
                """)
            try await waitFor("#jump-3")
            try await snapshot("jump")
            _ = try await evaluate("document.querySelector('dialog[open] .modal-top button').click()")
            _ = try await evaluate("document.querySelector('.worker').click()")
            try await waitFor(".msg")
            try await snapshot("direct")
            // Exercise macOS text insertion without recording audio or using the clipboard.
            _ = try await evaluate("document.querySelector('.composer textarea').focus()")
            let inserted = try await evaluate("""
                (() => {
                  const box = document.querySelector('.composer textarea')
                  document.execCommand('insertText',false,'Café notes, still a draft.')
                  box.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,isComposing:true}))
                  return box.value
                })()
                """)
            guard inserted == "Café notes, still a draft." else { throw Failed.unexpectedState }
            try await waitFor(".composer .saved-draft")
            guard try await evaluate("String(!document.querySelector('dialog[open]'))") == "true"
            else { throw Failed.unexpectedState }
            _ = try await evaluate("""
                (() => {
                  const box = document.querySelector('.composer textarea')
                  box.select()
                  document.execCommand('delete')
                  return box.value
                })()
                """)
            print("Text insertion and composition without submitting passed.")
            guard let bridge = web.navigationDelegate as? WebBridge,
                !WebBridge.allowed.contains("stageFiles"), !WebBridge.allowed.contains("filePreview")
            else { throw Failed.unexpectedState }
            bridge.qaFile = folder.appendingPathComponent("native-office.png")
            _ = try await evaluate("document.querySelector('.composer .file-add').click()")
            try await waitFor(".composer .file-preview")
            try await snapshot("attachment")
            _ = try await evaluate("document.querySelector('.composer .file-preview').click()")
            try await waitFor(".composer .file-preview:not(:disabled)")
            for _ in 0..<50 {
                if NSApp.windows.contains(where: { $0.title == "native-office.png" && $0.isVisible }) { break }
                try await Task.sleep(nanoseconds: 50_000_000)
            }
            guard let panel = NSApp.windows.first(where: { $0.title == "native-office.png" && $0.isVisible })
            else { throw Failed.unexpectedState }
            panel.close()
            _ = try await evaluate("document.querySelector('.composer .file-remove').click()")
            try await waitFor(".composer:not(:has(.file-preview))")
            print("Local attachment, Quick Look and removal passed.")
            try await waitFor(".msg-text .markdown strong")
            try await waitFor(".msg-text .markdown code")
            _ = try await evaluate("document.querySelector('.msg:has(strong) .md-source').click()")
            try await waitFor(".msg-text .md-literal")
            guard
                try await evaluate(
                    "document.querySelector('.msg-text .md-literal').textContent.startsWith('**Keep the column order.**')?'ok':''"
                ) == "ok"
            else { throw Failed.unexpectedState }
            _ = try await evaluate("document.querySelector('.msg:has(.md-literal) .md-source').click()")
            try await waitFor(".msg-text .markdown strong")
            _ = try await evaluate(
                "Array.from(document.querySelectorAll('nav .channels button')).find(btn=>btn.innerText.includes('CSV export')).click()"
            )
            try await waitFor(".msg-text .markdown table")
            try await waitFor(".msg-text .markdown pre code")
            guard
                try await evaluate(
                    "document.querySelector('.history').scrollWidth <= document.querySelector('.history').clientWidth + 1 ? 'ok':''"
                ) == "ok"
            else { throw Failed.unexpectedState }
            try await snapshot("markdown")
            print("Markdown conversation, original source, code and table rendered.")
            _ = try await evaluate(
                "window.dispatchEvent(new CustomEvent('studio-command',{detail:'messages'}))")
            try await waitFor(".batch-item")
            _ = try await evaluate("document.querySelector('.batch-item').click()")
            try await waitFor(".response input")
            _ = try await evaluate("document.querySelector('.response input').click()")
            try await waitFor(".response-text .markdown strong")
            try await snapshot("compare")
            _ = try await evaluate("document.querySelector('.reply-author button[title^=Open]').click()")
            try await waitFor(".msg[data-highlight=true]")
            _ = try await evaluate(
                "window.dispatchEvent(new CustomEvent('studio-command',{detail:'back'}))")
            try await waitFor(".response input:checked")
            _ = try await evaluate(
                "window.dispatchEvent(new CustomEvent('studio-command',{detail:'forward'}))")
            try await waitFor(".msg[data-highlight=true]")
            _ = try await evaluate("document.querySelector('.thread-top button').click()")
            try await waitFor(".response input:checked")
            _ = try await evaluate("document.querySelector('.compare-footer .new').click()")
            try await waitFor("dialog[open] .review-body")
            try await snapshot("confirm")
            guard
                try await evaluate(
                    "document.querySelector('.review-body').innerText.includes('Use the CSV writer')?'exposed':'ok'"
                ) == "ok"
            else { throw Failed.unexpectedState }
            _ = try await evaluate("document.querySelector('dialog[open] .confirm .new').click()")
            try await waitFor(".context .roundtable")
            try await waitFor(".msg")
            try await snapshot("room")
            _ = try await evaluate("window.dispatchEvent(new CustomEvent('studio-command',{detail:'lanes'}))")
            try await waitFor(".lane-title")
            try await snapshot("lanes")
            _ = try await evaluate(
                "window.dispatchEvent(new CustomEvent('studio-command',{detail:'workspace'}))")
            try await waitFor(".session-picker")
            try await snapshot("workspace")
            _ = try await evaluate("document.querySelector('.workspace-footer .new').click()")
            try await waitFor(".floor")
            _ = try await evaluate("document.querySelector('.worker').click()")
            try await waitFor(".composer textarea")
            _ = try await evaluate(
                """
                  (()=>{const el=document.querySelector('.composer textarea');
                    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(el,'Last draft ☕');
                    el.dispatchEvent(new Event('input',{bubbles:true}));return el.value})()
                """)
            let child = try await showSettings()
            _ = try await child.evaluateJavaScript(
                """
                    document.querySelector('input[value=apricot]').click()
                    document.querySelector('input[value=large]').click()
                """)
            try await waitFor(".studio[data-theme=apricot][data-size=large]")
            _ = try await child.evaluateJavaScript(
                "document.querySelector('.settings-sections button:last-child').click()")
            try await waitFor(".sending-row", in: child)
            _ = try await child.evaluateJavaScript(
                "document.querySelector('input[aria-label=\"Review every message\"]').click()")
            guard try await evaluate("document.querySelector('.composer textarea').value") == "Last draft ☕",
                try await evaluate("getComputedStyle(document.querySelector('.composer textarea')).fontSize")
                    == "16px"
            else { throw Failed.unexpectedState }
            child.window?.performClose(nil)
        }
    }
#endif
