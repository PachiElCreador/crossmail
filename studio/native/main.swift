import AppKit
import Darwin
import WebKit

final class App: NSObject, NSApplicationDelegate, NSWindowDelegate, NSMenuItemValidation {
    private var window: NSWindow!
    private var web: WKWebView!
    private var bridge: WebBridge!
    private var settings: StudioSettings!
    private var lockFD: Int32 = -1
    private var quitting = false
    private var showingError = false
    #if STUDIO_QA
        var test: NativeCheck?
    #endif

    private func acquire(_ home: URL) throws {
        try FileManager.default.createDirectory(
            at: home, withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700])
        guard home.resolvingSymlinksInPath().standardizedFileURL.path == home.standardizedFileURL.path else {
            throw CocoaError(.fileReadNoPermission)
        }
        let path = home.appendingPathComponent(".running").path
        lockFD = Darwin.open(path, O_CREAT | O_RDWR | O_NOFOLLOW, 0o600)
        guard lockFD >= 0, flock(lockFD, LOCK_EX | LOCK_NB) == 0 else { throw CocoaError(.fileLocking) }
        _ = fchmod(lockFD, 0o600)
        _ = fcntl(lockFD, F_SETFD, FD_CLOEXEC)
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        signal(SIGPIPE, SIG_IGN)
        let manager = FileManager.default
        var home = manager.homeDirectoryForCurrentUser.appendingPathComponent(
            "Library/Application Support/Crossmail")
        #if STUDIO_QA
            guard let root = ProcessInfo.processInfo.environment["STUDIO_CHECK_HOME"] else { exit(15) }
            home = URL(fileURLWithPath: root).resolvingSymlinksInPath()
        #endif
        guard let html = Bundle.main.url(forResource: "desktop", withExtension: "html") else {
            fatalPanel("The app is incomplete.", "Open a fresh copy of Crossmail.")
            return
        }
        do {
            try acquire(home)
        } catch {
            if let id = Bundle.main.bundleIdentifier,
                let other = NSRunningApplication.runningApplications(withBundleIdentifier: id).first(where: {
                    $0.processIdentifier != getpid()
                })
            {
                other.activate(options: [.activateAllWindows])
                NSApp.terminate(nil)
            } else {
                fatalPanel(
                    "Crossmail cannot open its local settings.",
                    "Close other copies of Crossmail and check your Application Support folder.")
            }
            return
        }
        bridge = WebBridge(home: home, html: html)
        let options = WKWebViewConfiguration()
        #if STUDIO_QA
            // Independent runs must share only their explicit temporary directory.
            options.websiteDataStore = .nonPersistent()
        #endif
        options.preferences.javaScriptCanOpenWindowsAutomatically = false
        options.mediaTypesRequiringUserActionForPlayback = .all
        options.userContentController.addScriptMessageHandler(bridge, contentWorld: .page, name: "studio")
        // Only the window under the traffic lights reserves this space. Settings
        // and the browser demo have their own layout.
        options.userContentController.addUserScript(
            WKUserScript(
                source: "document.documentElement.dataset.macWindow='true'",
                injectionTime: .atDocumentStart, forMainFrameOnly: true))
        let area = NSScreen.main?.visibleFrame.size ?? NSSize(width: 1400, height: 960)
        let frame = NSRect(x: 0, y: 0, width: min(area.width - 60, 1460), height: min(area.height - 80, 930))
        window = NSWindow(
            contentRect: frame, styleMask: [.titled, .closable, .resizable, .miniaturizable, .fullSizeContentView],
            backing: .buffered, defer: false)
        window.title = "Crossmail"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.titlebarSeparatorStyle = .none
        window.tabbingMode = .disallowed
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = NSColor(srgbRed: 16 / 255, green: 17 / 255, blue: 22 / 255, alpha: 1)
        window.contentMinSize = NSSize(width: 720, height: 520)
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.center()
        #if !STUDIO_QA
            window.setFrameAutosaveName("StudioMain")
        #endif
        web = WKWebView(frame: NSRect(origin: .zero, size: frame.size), configuration: options)
        web.navigationDelegate = bridge
        web.underPageBackgroundColor = window.backgroundColor
        web.allowsBackForwardNavigationGestures = false
        web.allowsMagnification = false
        web.isInspectable = false
        window.contentView = web
        settings = StudioSettings(primary: web, html: html, home: home)
        menu()
        bridge.failed = { [weak self] in self?.showFailure() }
        window.makeKeyAndOrderFront(nil)
        loadPage()
        #if STUDIO_QA
            test = NativeCheck(web: web, mailbox: bridge.mailbox)
            test?.start()
        #else
            NSApp.activate(ignoringOtherApps: true)
        #endif
    }

    private func loadPage() {
        web.loadFileURL(bridge.html, allowingReadAccessTo: bridge.html)
    }

    private func fatalPanel(_ title: String, _ details: String) {
        #if STUDIO_QA
            fputs("Crossmail: " + title + "\n", stderr)
            exit(1)
        #else
            let alert = NSAlert()
            alert.messageText = title
            alert.informativeText = details
            alert.runModal()
            NSApp.terminate(nil)
        #endif
    }

    private func showFailure() {
        guard !showingError, !quitting else { return }
        showingError = true
        let alert = NSAlert()
        alert.messageText = "The workspace closed unexpectedly."
        alert.informativeText = "Reopen your local view and check the outbox before repeating a send."
        alert.addButton(withTitle: "Reopen")
        alert.addButton(withTitle: "Quit")
        alert.beginSheetModal(for: window) { [weak self] response in
            self?.showingError = false
            if response == .alertFirstButtonReturn { self?.loadPage() } else { NSApp.terminate(nil) }
        }
    }

    private func menu() {
        let bar = NSMenu()
        func root(_ title: String) -> NSMenu {
            let item = NSMenuItem()
            let submenu = NSMenu(title: title)
            item.submenu = submenu
            bar.addItem(item)
            return submenu
        }
        func command(_ menu: NSMenu, _ title: String, _ key: String, _ code: String) {
            let item = menu.addItem(withTitle: title, action: #selector(handleMenu(_:)), keyEquivalent: key)
            item.target = self
            item.representedObject = code
        }
        let app = root("Crossmail")
        app.addItem(
            withTitle: "About Crossmail",
            action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(
            withTitle: "Settings…", action: #selector(StudioSettings.present(_:)), keyEquivalent: ","
        ).target = settings
        app.addItem(.separator())
        app.addItem(
            withTitle: "Hide Crossmail", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        app.addItem(
            withTitle: "Quit Crossmail", action: #selector(NSApplication.terminate(_:)),
            keyEquivalent: "q")
        let file = root("File")
        command(file, "New Message", "n", "new")
        command(file, "Workspace…", "o", "workspace")
        file.addItem(.separator())
        file.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        let edit = root("Edit")
        for (name, action, key) in [
            ("Undo", "undo:", "z"), ("Redo", "redo:", "Z"), ("Cut", "cut:", "x"),
            ("Copy", "copy:", "c"), ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a"),
        ] {
            edit.addItem(withTitle: name, action: Selector(action), keyEquivalent: key)
        }
        command(edit, "Find Messages", "f", "search")
        let view = root("View")
        command(view, "Back", "[", "back")
        command(view, "Forward", "]", "forward")
        command(view, "Jump To…", "k", "jump")
        view.addItem(.separator())
        command(view, "Office", "1", "office")
        command(view, "Messages", "2", "messages")
        command(view, "Requests", "3", "attention")
        command(view, "Work Lanes", "4", "lanes")
        view.addItem(.separator())
        command(view, "Refresh", "r", "refresh")
        view.addItem(
            withTitle: "Enter Full Screen", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f"
        ).keyEquivalentModifierMask = [.control, .command]
        let windows = root("Window")
        windows.addItem(
            withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windows.addItem(withTitle: "Zoom", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        NSApp.windowsMenu = windows
        NSApp.mainMenu = bar
    }

    func validateMenuItem(_ menuItem: NSMenuItem) -> Bool {
        menuItem.action != #selector(handleMenu(_:)) || NSApp.keyWindow === window
    }

    @objc private func handleMenu(_ sender: NSMenuItem) {
        guard validateMenuItem(sender), let code = sender.representedObject as? String else { return }
        web.callAsyncJavaScript(
            "window.dispatchEvent(new CustomEvent('studio-command',{detail:op}))",
            arguments: ["op": code], in: nil, in: .page, completionHandler: nil)
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if !quitting { NSApp.terminate(nil) }
        return false
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let bridge else { return .terminateNow }
        if quitting { return .terminateLater }
        quitting = true
        web.callAsyncJavaScript(
            "return window.studioSaveBeforeQuit ? await window.studioSaveBeforeQuit() : true",
            arguments: [:], in: nil, in: .page
        ) { [weak self] result in
            if case .success(let saved) = result, (saved as? Bool) == true {
                bridge.mailbox.finish { sender.reply(toApplicationShouldTerminate: true) }
                return
            }
            #if STUDIO_QA
                fputs("Quit blocked because the last save failed.\n", stderr)
                exit(7)
            #else
                let alert = NSAlert()
                alert.messageText = "Crossmail could not confirm your last save."
                alert.informativeText =
                    "Keep the window open to check your drafts and settings. Quitting now may lose recent edits."
                alert.addButton(withTitle: "Keep Open")
                alert.addButton(withTitle: "Quit Anyway")
                if alert.runModal() == .alertSecondButtonReturn {
                    bridge.mailbox.finish { sender.reply(toApplicationShouldTerminate: true) }
                } else {
                    self?.quitting = false
                    sender.reply(toApplicationShouldTerminate: false)
                }
            #endif
        }
        return .terminateLater
    }
}

let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
