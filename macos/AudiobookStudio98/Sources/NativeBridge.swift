import AppKit
import CryptoKit
import Foundation
import UniformTypeIdentifiers
@preconcurrency import UserNotifications
import WebKit

/// Breaks the strong retain cycle between WKUserContentController and NativeBridge.
final class WeakScriptMessageHandler: NSObject, WKScriptMessageHandler {
    private weak var target: WKScriptMessageHandler?

    init(_ target: WKScriptMessageHandler) {
        self.target = target
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        target?.userContentController(userContentController, didReceive: message)
    }
}

/// Strictly allowlisted native macOS bridge exposed to WKWebView.
/// Zero unrestricted shell execution is exposed to JavaScript.
@MainActor
final class NativeBridge: NSObject, WKScriptMessageHandler {
    weak var webView: WKWebView?
    weak var window: NSWindow?
    private let config: StudioConfig
    private let onRetryConnection: @MainActor () -> Void
    private let diagnosticsSupervisor: @MainActor () -> BrokerSupervisor?
    private let onRequestAutoClose: @MainActor () -> Void
    private let onRefreshInterface: @MainActor () -> Void

    init(
        config: StudioConfig,
        onRetryConnection: @escaping @MainActor () -> Void,
        diagnosticsSupervisor: @escaping @MainActor () -> BrokerSupervisor?,
        onRequestAutoClose: @escaping @MainActor () -> Void,
        onRefreshInterface: @escaping @MainActor () -> Void = {}
    ) {
        self.config = config
        self.onRetryConnection = onRetryConnection
        self.diagnosticsSupervisor = diagnosticsSupervisor
        self.onRequestAutoClose = onRequestAutoClose
        self.onRefreshInterface = onRefreshInterface
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any],
              let action = body["action"] as? String else {
            return
        }
        let callbackId = body["callbackId"] as? String

        switch action {
        case "openInFinder":
            if let rawPath = body["path"] as? String {
                let ok = handleOpenInFinder(rawPath)
                reply(callbackId: callbackId, payload: ["ok": ok])
            }
        case "openInAppleBooks":
            if let rawPath = body["path"] as? String {
                let ok = handleOpenInAppleBooks(rawPath)
                reply(callbackId: callbackId, payload: ["ok": ok])
            }
        case "notifyDelivery":
            let title = body["title"] as? String ?? "Audiobook Ready"
            let outputPath = body["outputPath"] as? String ?? ""
            postNativeNotification(title: "Audiobook Delivered — \(title)", body: "Verified M4B saved to \(outputPath)")
            reply(callbackId: callbackId, payload: ["ok": true])
        case "verifyLocalSha256":
            if let rawPath = body["path"] as? String,
               let expected = body["expectedSha256"] as? String {
                let res = verifyLocalM4B(path: rawPath, expectedSha256: expected)
                reply(callbackId: callbackId, payload: res)
            }
        case "exportPng":
            if let dataUrl = body["dataUrl"] as? String,
               let filename = body["filename"] as? String {
                handleExportPng(dataUrl: dataUrl, defaultFilename: filename, callbackId: callbackId)
            }
        case "requestAutoClose":
            let verified = body["verified"] as? Bool ?? false
            reply(callbackId: callbackId, payload: ["ok": verified])
            if verified {
                onRequestAutoClose()
            }
        case "reportJsError":
            let msg = body["message"] as? String ?? "Unknown JS error"
            fputs("[Studio98 JS ERROR] \(msg)\n", stderr)
            reply(callbackId: callbackId, payload: ["ok": true])
        case "retryConnection":
            reply(callbackId: callbackId, payload: ["ok": true])
            onRetryConnection()
        case "refreshInterface":
            reply(callbackId: callbackId, payload: ["ok": true])
            onRefreshInterface()
        case "openSetup":
            reply(callbackId: callbackId, payload: ["ok": true])
            NotificationCenter.default.post(name: Notification.Name("Studio98OpenSetup"), object: nil)
        case "copyToClipboard":
            let text = body["text"] as? String ?? ""
            NSPasteboard.general.clearContents()
            let ok = NSPasteboard.general.setString(text, forType: .string)
            reply(callbackId: callbackId, payload: ["ok": ok])
        case "runDiagnostics":
            guard let supervisor = diagnosticsSupervisor() else {
                reply(callbackId: callbackId, payload: ["ok": false, "error": "Studio backend unavailable"])
                return
            }
            DispatchQueue.global(qos: .userInitiated).async { [weak self] in
                let report = supervisor.runDiagnostics()
                guard let data = try? JSONEncoder().encode(report),
                      let jsonStr = String(data: data, encoding: .utf8) else {
                    return
                }
                DispatchQueue.main.async {
                    self?.replyRawJSON(callbackId: callbackId, rawJSON: jsonStr)
                }
            }
        default:
            reply(callbackId: callbackId, payload: ["ok": false, "error": "Unsupported native action"])
        }
    }

    private func allowedDeliverableURL(_ rawPath: String) -> URL? {
        let expanded = (rawPath as NSString).expandingTildeInPath
        let url = URL(fileURLWithPath: expanded).standardizedFileURL
        guard url.pathExtension.lowercased() == "m4b",
              FileManager.default.fileExists(atPath: url.path) else {
            return nil
        }
        let desktopDir = URL(fileURLWithPath: config.expandedPath(config.desktopPath)).standardizedFileURL.path
        let homeDir = FileManager.default.homeDirectoryForCurrentUser.standardizedFileURL.path
        guard url.path.hasPrefix(desktopDir) || url.path.hasPrefix(homeDir) else {
            return nil
        }
        return url
    }

    private func handleOpenInFinder(_ rawPath: String) -> Bool {
        guard let url = allowedDeliverableURL(rawPath) else { return false }
        NSWorkspace.shared.activateFileViewerSelecting([url])
        return true
    }

    private func handleOpenInAppleBooks(_ rawPath: String) -> Bool {
        guard let url = allowedDeliverableURL(rawPath) else { return false }
        if let booksApp = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.apple.iBooksX") {
            let cfg = NSWorkspace.OpenConfiguration()
            NSWorkspace.shared.open([url], withApplicationAt: booksApp, configuration: cfg)
            return true
        }
        return NSWorkspace.shared.open(url)
    }

    private func verifyLocalM4B(path: String, expectedSha256: String) -> [String: Any] {
        guard let url = allowedDeliverableURL(path),
              let handle = try? FileHandle(forReadingFrom: url) else {
            return ["ok": false, "verified": false, "error": "File not found on local Desktop"]
        }
        defer { try? handle.close() }
        var hasher = SHA256()
        while true {
            let chunk = handle.readData(ofLength: 1024 * 1024)
            if chunk.isEmpty { break }
            hasher.update(data: chunk)
        }
        let digest = hasher.finalize().map { String(format: "%02x", $0) }.joined()
        let matches = digest.caseInsensitiveCompare(expectedSha256) == .orderedSame
        return ["ok": true, "verified": matches, "sha256": digest]
    }

    private func handleExportPng(dataUrl: String, defaultFilename: String, callbackId: String?) {
        guard let comma = dataUrl.firstIndex(of: ","),
              let pngData = Data(base64Encoded: String(dataUrl[dataUrl.index(after: comma)...])) else {
            reply(callbackId: callbackId, payload: ["ok": false, "error": "Invalid PNG payload"])
            return
        }
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.png]
        panel.nameFieldStringValue = defaultFilename
        panel.canCreateDirectories = true
        let completion: (NSApplication.ModalResponse) -> Void = { [weak self] response in
            guard let self else { return }
            guard response == .OK, let dest = panel.url else {
                self.reply(callbackId: callbackId, payload: ["ok": false, "cancelled": true])
                return
            }
            do {
                try pngData.write(to: dest, options: .atomic)
                self.reply(callbackId: callbackId, payload: ["ok": true, "path": dest.path])
            } catch {
                self.reply(callbackId: callbackId, payload: ["ok": false, "error": error.localizedDescription])
            }
        }
        if let win = window, win.isVisible {
            panel.beginSheetModal(for: win, completionHandler: completion)
        } else {
            completion(panel.runModal())
        }
    }

    func postNativeNotification(title: String, body: String) {
        // UNUserNotificationCenter requires a valid app bundle identifier; guard for standalone test binaries.
        guard Bundle.main.bundleIdentifier != nil else { return }
        let center = UNUserNotificationCenter.current()
        center.requestAuthorization(options: [.alert, .sound]) { granted, _ in
            guard granted else { return }
            let content = UNMutableNotificationContent()
            content.title = title
            content.body = body
            content.sound = .default
            let req = UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil)
            center.add(req, withCompletionHandler: nil)
        }
    }

    private func reply(callbackId: String?, payload: [String: Any]) {
        guard let jsonData = try? JSONSerialization.data(withJSONObject: payload),
              let jsonStr = String(data: jsonData, encoding: .utf8) else {
            return
        }
        replyRawJSON(callbackId: callbackId, rawJSON: jsonStr)
    }

    private func replyRawJSON(callbackId: String?, rawJSON: String) {
        guard let callbackId, let webView else { return }
        let js = "window.__studio98NativeResolve && window.__studio98NativeResolve(\(jsonStringLiteral(callbackId)), \(rawJSON));"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    private func jsonStringLiteral(_ value: String) -> String {
        if let data = try? JSONSerialization.data(withJSONObject: [value]),
           let str = String(data: data, encoding: .utf8),
           str.count >= 2 {
            return String(str.dropFirst().dropLast())
        }
        return "\"\""
    }
}
