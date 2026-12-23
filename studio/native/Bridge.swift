import AppKit
import Darwin
import Foundation
import WebKit

/// One serial process, with private pipes inherited directly from its parent.
/// A lost response is an unknown delivery. Never replay a write on reconnection.
// All mutable process and pipe state is confined to queue.
final class LocalMailbox: @unchecked Sendable {
    enum Failure: Error { case stopped, tooLarge, malformed, stalled }
    static let disconnected = "The local helper stopped. Reconnect and check the outbox before sending again."
    let home: URL
    private var helper: Process?
    private var exited: DispatchSemaphore?
    private var reader: FileHandle?
    private var writer: FileHandle?
    private let queue = DispatchQueue(label: "studio.crossmail.mailbox", qos: .userInitiated)

    init(home: URL) { self.home = home }

    private func start() throws {
        guard helper == nil else { throw Failure.stopped }
        guard let resources = Bundle.main.resourceURL,
            let bin = Bundle.main.executableURL?.deletingLastPathComponent()
        else {
            throw Failure.stopped
        }
        let python = Process()
        let input = Pipe()
        let output = Pipe()
        python.executableURL = bin.appendingPathComponent("StudioPython")
        python.arguments = [
            "-I", "-B", "-S", "-u", resources.appendingPathComponent("bridge/main.py").path, home.path,
        ]
        #if STUDIO_QA
            if !CommandLine.arguments.contains("--with-herdr") { python.arguments?.append("--offline") }
        #endif
        python.currentDirectoryURL = resources
        python.standardInput = input
        python.standardOutput = output
        python.standardError = FileHandle.nullDevice
        // Do not pass through credentials, harness bindings, search paths or a project mailbox override.
        python.environment = [
            "HOME": FileManager.default.homeDirectoryForCurrentUser.path,
            "USER": NSUserName(), "TMPDIR": NSTemporaryDirectory(), "LANG": "en_US.UTF-8",
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        ]
        #if STUDIO_QA
            python.environment?["HOME"] = home.deletingLastPathComponent().path
        #else
            let environment = ProcessInfo.processInfo.environment
            for key in ["CODEX_HOME", "CLAUDE_CONFIG_DIR", "CROSSMAIL_HERDR_BIN"] {
                if let path = environment[key], path.hasPrefix("/") { python.environment?[key] = path }
            }
        #endif
        let exitSignal = DispatchSemaphore(value: 0)
        python.terminationHandler = { _ in exitSignal.signal() }
        try python.run()
        self.helper = python
        self.exited = exitSignal
        self.reader = output.fileHandleForReading
        self.writer = input.fileHandleForWriting
        for pipe in [output.fileHandleForReading, input.fileHandleForWriting] {
            let fd = pipe.fileDescriptor
            let flags = fcntl(fd, F_GETFL)
            guard flags >= 0, fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0 else { throw Failure.stopped }
        }
    }

    private func stop() {
        guard let child = helper else { return }
        let connected = writer != nil
        try? writer?.close()
        try? reader?.close()
        writer = nil
        reader = nil
        if connected && child.isRunning {
            child.terminate()
            #if STUDIO_QA
                if suspended {
                    _ = child.resume()
                    suspended = false
                }
            #endif
            // SIGTERM is a request. Wait only on the mailbox queue and only for this child.
            if exited?.wait(timeout: .now() + .milliseconds(400)) == .timedOut && child.isRunning {
                _ = Darwin.kill(child.processIdentifier, SIGKILL)
                _ = exited?.wait(timeout: .now() + .milliseconds(400))
            }
        }
        // A blocked filesystem can delay even SIGKILL. Retain the process without pipes until
        // it actually exits so a reconnect cannot start a competing writer.
        if !child.isRunning {
            helper = nil
            exited = nil
        }
    }

    #if STUDIO_QA
        private var suspended = false
        func stallCheckHelper() async -> Bool {
            await withCheckedContinuation { callback in
                queue.async {
                    self.suspended = self.helper?.suspend() == true
                    callback.resume(returning: self.suspended)
                }
            }
        }
    #endif

    // A stalled filesystem or helper must not block the window, saving or quit.
    // Count both pipe writes and reads against one monotonic budget. A confirmation
    // may acquire the talk lock, then two 5 s locks per copy (up to five copies).
    private func wait(_ fd: Int32, for event: Int16, until deadline: DispatchTime) throws {
        var p = pollfd(fd: fd, events: event, revents: 0)
        while true {
            let t = DispatchTime.now().uptimeNanoseconds
            guard t < deadline.uptimeNanoseconds else { throw Failure.stalled }
            let ms = Int32((deadline.uptimeNanoseconds - t + 999_999) / 1_000_000)
            let result = Darwin.poll(&p, 1, ms)
            if result == -1 && errno == EINTR { continue }
            guard result != 0 else { throw Failure.stalled }
            guard result > 0, p.revents & event != 0 else { throw Failure.stopped }
            return
        }
    }

    private func exchange(_ input: Data, op: String) throws -> [String: Any] {
        if helper?.isRunning != true {
            guard op == "restore" || op == "open" else { throw Failure.stopped }
            stop()
            try start()
        }
        guard let sink = writer, let source = reader else { throw Failure.stopped }
        var deadline = DispatchTime.now() + .seconds(["confirm", "stageFiles", "filePreview"].contains(op) ? 75 : 20)
        #if STUDIO_QA
            if suspended { deadline = DispatchTime.now() + .milliseconds(400) }
        #endif
        let outFD = sink.fileDescriptor
        let inFD = source.fileDescriptor
        try input.withUnsafeBytes { (bytes: UnsafeRawBufferPointer) in
            guard let start = bytes.baseAddress else { throw Failure.malformed }
            var position = 0
            while position < bytes.count {
                try wait(outFD, for: Int16(POLLOUT), until: deadline)
                let n = Darwin.write(outFD, start.advanced(by: position), bytes.count - position)
                if n < 0 && (errno == EINTR || errno == EAGAIN) { continue }
                guard n > 0 else { throw Failure.stopped }
                position += n
            }
        }
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 65536)
        while data.last != 10 {
            try wait(inFD, for: Int16(POLLIN), until: deadline)
            let count = Darwin.read(inFD, &buffer, buffer.count)
            if count < 0 && (errno == EINTR || errno == EAGAIN) { continue }
            guard count > 0 else { throw Failure.stopped }
            data.append(buffer, count: count)
            guard data.count < 13 * 1024 * 1024 else { throw Failure.tooLarge }
        }
        guard let object = try JSONSerialization.jsonObject(with: data) as? [String: Any],
            object["ok"] is Bool
        else { throw Failure.malformed }
        return object
    }

    func handle(_ op: String, data: [String: Any], completion: @escaping ([String: Any]) -> Void) {
        guard JSONSerialization.isValidJSONObject(data),
            var bytes = try? JSONSerialization.data(withJSONObject: ["op": op, "data": data]),
            bytes.count < 1024 * 1024
        else {
            completion(["ok": false, "error": "Try a shorter message or a smaller selection."])
            return
        }
        bytes.append(10)
        let input = bytes
        queue.async {
            let response: [String: Any]
            do {
                response = try self.exchange(input, op: op)
            } catch {
                self.stop()
                let opening = op == "open" || op == "restore"
                let problem =
                    opening
                    ? "Crossmail couldn’t open the workspace. Check the drive and choose the project folder again."
                    : Self.disconnected
                response = ["ok": false, "error": problem]
            }
            CFRunLoopPerformBlock(CFRunLoopGetMain(), CFRunLoopMode.commonModes.rawValue) {
                completion(response)
            }
            CFRunLoopWakeUp(CFRunLoopGetMain())
        }
    }

    func finish(_ done: @escaping () -> Void) {
        queue.async {
            self.stop()
            // AppKit runs a nested loop while waiting for .terminateLater. This must work
            // even if the quit request itself came from a main-queue callback.
            CFRunLoopPerformBlock(CFRunLoopGetMain(), CFRunLoopMode.commonModes.rawValue) { done() }
            CFRunLoopWakeUp(CFRunLoopGetMain())
        }
    }
}

final class WebBridge: NSObject, WKScriptMessageHandlerWithReply, WKNavigationDelegate {
    // Opt-in smoke check via Launch Services. Never include paths, message text,
    // identifiers or project names. The app creates no logs during ordinary use.
    private let countChecks = ProcessInfo.processInfo.environment["CROSSMAIL_STUDIO_METRICS"] == "1"

    private func report(_ op: String, _ response: [String: Any], since start: DispatchTime) {
        guard countChecks, ["restore", "refresh", "select"].contains(op) else { return }
        let elapsed = (DispatchTime.now().uptimeNanoseconds - start.uptimeNanoseconds) / 1_000_000
        let result = response["result"] as? [String: Any]
        let data = result?["snapshot"] as? [String: Any] ?? result
        let people = (data?["sessions"] as? [Any])?.count ?? 0
        let offered = data?["suggested"] is String
        let rooms = (data?["rooms"] as? [Any])?.count ?? 0
        let state = response["ok"] as? Bool == true ? "ok" : "unavailable"
        let line =
            "studio \(op) \(state) ms=\(elapsed) snapshot=\(data?["rooms"] != nil) picker=\(offered) sessions=\(people) rooms=\(rooms)\n"
        try? FileHandle.standardOutput.write(contentsOf: Data(line.utf8))
    }

    let html: URL
    let mailbox: LocalMailbox
    var choosing = false
    @MainActor lazy var preview = AttachmentPreview()
    #if STUDIO_QA
        var qaFile: URL?
    #endif
    private var suggestion: (URL, Bool)?
    var failed: (() -> Void)?
    static let allowed: Set<String> = [
        "restore", "choose", "chooseProfile", "chooseFiles", "previewFile", "catalog", "select", "refresh", "detail", "body", "search", "compare",
        "profile", "seen", "draft", "dismiss", "preview", "confirm", "cancel", "savedMessage",
    ]

    init(home: URL, html: URL) {
        self.mailbox = LocalMailbox(home: home)
        self.html = html.standardizedFileURL
    }

    func webView(
        _ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        let main = action.targetFrame?.isMainFrame == true
        let local = action.request.url?.standardizedFileURL == html && action.request.url?.isFileURL == true
        decisionHandler(main && local && action.navigationType == .other ? .allow : .cancel)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { failed?() }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { failed?() }
    func webView(
        _ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error
    ) { failed?() }

    func userContentController(
        _ userContentController: WKUserContentController,
        didReceive message: WKScriptMessage,
        replyHandler: @escaping (Any?, String?) -> Void
    ) {
        guard message.frameInfo.isMainFrame,
            message.frameInfo.request.url?.standardizedFileURL == html,
            let window = message.webView?.window,
            let request = message.body as? [String: Any],
            let op = request["op"] as? String, Self.allowed.contains(op),
            let data = request["data"] as? [String: Any]
        else {
            replyHandler(nil, "Unavailable request.")
            return
        }
        let profile = op == "chooseProfile"
        if op == "previewFile" {
            previewAttachment(data, from: window, reply: replyHandler)
            return
        }
        if op != "choose" && op != "chooseFiles" && !profile {
            let start = DispatchTime.now()
            mailbox.handle(op, data: data) { [weak self] response in
                if op == "restore", let value = response["result"] as? [String: Any],
                    let folder = value["suggested"] as? String, folder.hasPrefix("/"),
                    let isMailbox = value["mailbox"] as? Bool
                {
                    self?.suggestion = (URL(fileURLWithPath: folder, isDirectory: true), isMailbox)
                }
                self?.report(op, response, since: start)
                replyHandler(response, nil)
            }
            return
        }
        if choosing {
            replyHandler(["ok": true, "result": NSNull()], nil)
            return
        }
        choosing = true
        if op == "chooseFiles" {
            chooseAttachments(data, from: window, reply: replyHandler)
            return
        }
        let inbox = (data["mailbox"] as? Bool) == true
        let panel = NSOpenPanel()
        if let (folder, isMailbox) = suggestion, isMailbox == inbox { panel.directoryURL = folder }
        panel.title = inbox ? "Choose a Crossmail mailbox" : "Choose a project"
        panel.prompt = "Choose"
        panel.message =
            inbox
            ? "Choose the folder containing local session mailboxes."
            : "Choose the project or a linked worktree. Select the sessions to include in the next step."
        if profile {
            panel.directoryURL = FileManager.default.homeDirectoryForCurrentUser
            panel.title = "Choose a Codex profile"
            panel.message = "Select the folder containing state_5.sqlite. Crossmail uses session names for this project only."
        }
        panel.showsHiddenFiles = inbox || profile
        panel.canCreateDirectories = false
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.beginSheetModal(for: window) { [weak self] result in
            self?.choosing = false
            guard result == .OK, let url = panel.url, url.isFileURL, let self else {
                replyHandler(["ok": true, "result": NSNull()], nil)
                return
            }
            if profile {
                self.mailbox.handle("openProfile", data: [
                    "path": url.resolvingSymlinksInPath().path,
                    "scope": data["scope"] as? String ?? "",
                    "server": data["server"] as? String ?? "",
                ]) { replyHandler($0, nil) }
                return
            }
            self.suggestion = nil
            self.mailbox.handle("open", data: ["path": url.path, "mailbox": inbox]) { replyHandler($0, nil) }
        }
    }
}
