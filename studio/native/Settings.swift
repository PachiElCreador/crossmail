import AppKit
import WebKit

/// The secondary window gets a preferences-only port. It has no mailbox
/// handler and does not open a project or start a second helper.
@MainActor
final class StudioSettings: NSObject, NSWindowDelegate, WKNavigationDelegate, WKScriptMessageHandlerWithReply {
    private let html: URL
    private let preferences: URL
    private weak var primary: WKWebView?
    private var panel: NSWindow?
    static let identifier = NSUserInterfaceItemIdentifier("StudioSettings")

    init(primary: WKWebView, html: URL, home: URL) {
        self.primary = primary
        self.html = html.standardizedFileURL
        preferences = home.appendingPathComponent("preferences.json")
        super.init()
        primary.configuration.userContentController.addScriptMessageHandler(
            self, contentWorld: .page, name: "openSettings")
        primary.configuration.userContentController.addScriptMessageHandler(
            self, contentWorld: .page, name: "preferenceStore")
    }

    // A tiny, fixed record independent of the current workspace or helper.
    // The main actor orders consecutive writes before acknowledging the change.
    private struct Choices: Codable {
        let theme, size: String
        let reduceMotion, enterSends, reviewAll, quietDelivery: Bool
    }

    private func store(_ request: Any) throws -> Any {
        if request as? String == "read" {
            do {
                let file = try FileHandle(forReadingFrom: preferences)
                defer { try? file.close() }
                guard let data = try file.read(upToCount: 4097), data.count <= 4096 else {
                    throw CocoaError(.fileReadCorruptFile)
                }
                let choices = try JSONDecoder().decode(Choices.self, from: data)
                return try JSONSerialization.jsonObject(with: JSONEncoder().encode(choices))
            } catch CocoaError.fileNoSuchFile, CocoaError.fileReadNoSuchFile {
                return NSNull()
            }
        }
        guard let update = request as? [String: Any] else { throw CocoaError(.fileWriteUnknown) }
        let data = try JSONSerialization.data(withJSONObject: update)
        guard data.count <= 4096 else { throw CocoaError(.fileWriteUnknown) }
        let choices = try JSONDecoder().decode(Choices.self, from: data)
        try JSONEncoder().encode(choices).write(to: preferences, options: .atomic)
        return true
    }

    @objc func present(_ sender: Any?) {
        if let panel {
            panel.makeKeyAndOrderFront(nil)
            return
        }

        let screen = primary?.window?.screen ?? NSScreen.main
        let area = screen?.visibleFrame ?? NSRect(x: 0, y: 0, width: 960, height: 720)
        let size = NSSize(width: min(620, area.width - 32), height: min(562, area.height - 64))
        let window = NSWindow(
            contentRect: NSRect(origin: .zero, size: size),
            styleMask: [.titled, .closable], backing: .buffered, defer: false)
        window.title = "Settings"
        window.identifier = Self.identifier
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = NSColor(srgbRed: 18 / 255, green: 19 / 255, blue: 25 / 255, alpha: 1)
        window.isReleasedWhenClosed = false
        window.collectionBehavior = [.fullScreenAuxiliary, .moveToActiveSpace]
        window.delegate = self
        window.isRestorable = false
        let main = primary?.window?.frame ?? area
        var frame = window.frame
        frame.origin = NSPoint(x: main.midX - frame.width / 2, y: main.midY - frame.height / 2)
        window.setFrame(window.constrainFrameRect(frame, to: screen), display: false)

        let config = WKWebViewConfiguration()
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.websiteDataStore = .nonPersistent()
        config.userContentController.addScriptMessageHandler(self, contentWorld: .page, name: "studioSettings")
        let view = WKWebView(frame: NSRect(origin: .zero, size: size), configuration: config)
        view.navigationDelegate = self
        view.underPageBackgroundColor = window.backgroundColor
        window.contentView = view
        panel = window
        view.loadFileURL(html, allowingReadAccessTo: html)
        window.makeKeyAndOrderFront(nil)
    }

    func windowWillClose(_ notification: Notification) {
        guard let view = panel?.contentView as? WKWebView else { return }
        view.navigationDelegate = nil
        view.configuration.userContentController.removeScriptMessageHandler(
            forName: "studioSettings", contentWorld: .page)
        view.stopLoading()
        panel = nil
    }

    func webView(
        _ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        let allowed =
            action.targetFrame?.isMainFrame == true && action.navigationType == .other
            && action.request.url?.isFileURL == true && action.request.url?.standardizedFileURL == html
        decisionHandler(allowed ? .allow : .cancel)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { showError() }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        showError()
    }
    func webView(
        _ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
        withError error: Error
    ) { showError() }
    private func showError() {
        guard let panel, panel.attachedSheet == nil else { return }
        let alert = NSAlert()
        alert.messageText = "Settings couldn’t open."
        alert.informativeText = "Close this window and try opening Settings again."
        alert.beginSheetModal(for: panel) { _ in panel.close() }
    }

    func userContentController(
        _ userContentController: WKUserContentController,
        didReceive message: WKScriptMessage, replyHandler: @escaping (Any?, String?) -> Void
    ) {
        guard message.frameInfo.isMainFrame, message.frameInfo.request.url?.standardizedFileURL == html,
            let primary
        else {
            replyHandler(nil, "Settings unavailable.")
            return
        }
        if message.webView === primary, message.name == "preferenceStore" {
            do { replyHandler(try store(message.body), nil) }
            catch { replyHandler(nil, "Settings storage unavailable.") }
            return
        }
        if message.webView === primary, message.name == "openSettings", message.body as? String == "open" {
            present(nil)
            replyHandler(true, nil)
            return
        }
        guard message.name == "studioSettings", let panel, message.webView === panel.contentView else {
            replyHandler(nil, "Unknown settings request.")
            return
        }
        if message.body as? String == "close" {
            replyHandler(true, nil)
            panel.performClose(nil)
            return
        }
        let value: Any
        if message.body as? String == "read" {
            value = NSNull()
        } else if let update = message.body as? [String: Any], update.count == 6, update["enterSends"] is Bool,
            update["reviewAll"] is Bool, update["quietDelivery"] is Bool,
            update["theme"] is String, update["size"] is String, update["reduceMotion"] is Bool
        {
            value = update
        } else {
            replyHandler(nil, "Invalid appearance.")
            return
        }
        primary.callAsyncJavaScript(
            "return window.studioPreferences(value)",
            arguments: ["value": value], in: nil, in: .page
        ) { result in
            switch result {
            case .success(let saved): replyHandler(saved, nil)
            case .failure: replyHandler(nil, "Settings unavailable.")
            }
        }
    }
}
