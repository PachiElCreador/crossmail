import AppKit
import Quartz
import WebKit

/// The renderer works with opaque Studio file IDs. Only the native picker supplies
/// paths and only a validated, private copy can be returned to the preview panel.
@MainActor
final class AttachmentPreview: NSObject, NSWindowDelegate {
  private var panel: NSPanel?
  private var view: QLPreviewView?

  func display(_ url: URL, name: String, from window: NSWindow) -> Bool {
    guard url.isFileURL else { return false }
    let allowed: Set<String> = [
      "png", "jpg", "jpeg", "heic", "avif", "gif", "webp", "tif", "tiff", "bmp",
      "mp4", "mov", "m4v", "mp3", "wav", "m4a", "aac", "pdf", "txt",
    ]
    if !allowed.contains(url.pathExtension.lowercased()) {
      NSWorkspace.shared.activateFileViewerSelecting([url])
      return true
    }
    panel?.close()
    let available = window.screen?.visibleFrame.size ?? window.frame.size
    let rect = NSRect(
      x: 0, y: 0, width: min(840, available.width * 0.8), height: min(620, available.height * 0.8))
    guard let view = QLPreviewView(frame: rect, style: .normal) else { return false }
    let panel = NSPanel(
      contentRect: rect, styleMask: [.titled, .closable, .resizable, .utilityWindow],
      backing: .buffered, defer: false)
    panel.isReleasedWhenClosed = false
    panel.appearance = window.appearance
    panel.title = name
    panel.delegate = self
    panel.contentView = view
    panel.minSize = NSSize(width: 280, height: 220)
    panel.setFrameOrigin(
      NSPoint(
        x: window.frame.midX - panel.frame.width / 2, y: window.frame.midY - panel.frame.height / 2)
    )
    self.view = view
    self.panel = panel
    view.previewItem = url as NSURL
    panel.makeKeyAndOrderFront(nil)
    return true
  }

  func windowWillClose(_ notification: Notification) {
    guard let closing = notification.object as? NSPanel, closing === panel else { return }
    view?.close()
    view = nil
    panel = nil
  }
}

extension WebBridge {
  @MainActor
  func previewAttachment(
    _ data: [String: Any], from window: NSWindow,
    reply: @escaping (Any?, String?) -> Void
  ) {
    let unavailable =
      ["ok": false, "error": "Crossmail couldn’t preview this attachment."] as [String: Any]
    guard let file = data["file"] as? [String: Any], let name = file["name"] as? String else {
      reply(unavailable, nil)
      return
    }
    mailbox.handle("filePreview", data: data) { [weak self, weak window] response in
      guard response["ok"] as? Bool == true else {
        reply(response, nil)
        return
      }
      guard let self, let window, let path = response["result"] as? String, path.hasPrefix("/"),
        self.preview.display(URL(fileURLWithPath: path), name: name, from: window)
      else {
        reply(unavailable, nil)
        return
      }
      reply(["ok": true, "result": true], nil)
    }
  }

  @MainActor
  func chooseAttachments(
    _ data: [String: Any], from window: NSWindow,
    reply: @escaping (Any?, String?) -> Void
  ) {
    let panel = NSOpenPanel()
    panel.title = "Attach files"
    panel.prompt = "Attach"
    panel.message = "Up to eight files, 256 MB total. Review the copies before sending."
    panel.canCreateDirectories = false
    panel.canChooseDirectories = false
    panel.canChooseFiles = true
    panel.allowsMultipleSelection = true
    panel.resolvesAliases = false
    let request: ([URL]) -> Void = { [weak self] urls in
      guard let self, !urls.isEmpty, urls.allSatisfy(\.isFileURL) else {
        self?.choosing = false
        reply(["ok": true, "result": NSNull()], nil)
        return
      }
      self.mailbox.handle(
        "stageFiles",
        data: [
          "paths": urls.map(\.path), "prior": data["prior"] ?? [],
          "scope": data["scope"] as? String ?? "",
        ]
      ) { response in
        self.choosing = false
        reply(response, nil)
      }
    }
    #if STUDIO_QA
      // Only the isolated binary can supply its own synthetic screenshot.
      if let fixture = qaFile {
        qaFile = nil
        request([fixture])
        return
      }
    #endif
    panel.beginSheetModal(for: window) { result in request(result == .OK ? panel.urls : []) }
  }
}
