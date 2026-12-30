import AppKit
import Foundation
import UniformTypeIdentifiers
import WebKit

/// Strongly owns the reusable main NSWindow, WKWebView, LocalAssetSchemeHandler, and NativeBridge.
/// Sets `isReleasedWhenClosed = false` so closing the window never leaves a dangling NSWindow pointer.
/// Registers `studio98-app://` so ES modules load reliably in WKWebView without `file://` CORS blocks.
@MainActor
final class MainWindowController: NSWindowController, NSWindowDelegate, WKUIDelegate, WKNavigationDelegate {
    private(set) var webView: WKWebView!
    private var bridge: NativeBridge!
    private var schemeHandler: LocalAssetSchemeHandler!
    private var pendingDroppedFilenames: [String] = []
    private var hasFinishedInitialLoad = false
    private(set) var isClosedByUser = false
    private(set) var lastNavigationError: String?
    private(set) var didInvalidateCacheOnLaunch = false
    var onNavigationDidFinish: (@MainActor () -> Void)?

    private static let lastWebCacheBuildKey = "Studio98LastWebCacheBuildId"
    private static let safeCacheDataTypes: Set<String> = [
        WKWebsiteDataTypeDiskCache,
        WKWebsiteDataTypeMemoryCache,
        WKWebsiteDataTypeFetchCache
    ]

    init(
        config: StudioConfig,
        uiRootPath: String,
        onRetryConnection: @escaping @MainActor () -> Void,
        diagnosticsSupervisor: @escaping @MainActor () -> BrokerSupervisor?,
        onRequestAutoClose: @escaping @MainActor () -> Void
    ) {
        let rect = NSRect(x: 0, y: 0, width: 1240, height: 840)
        let win = NSWindow(
            contentRect: rect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        // CRITICAL: Prevent AppKit from over-releasing the reusable NSWindow on close.
        win.isReleasedWhenClosed = false
        win.title = "Audiobook Studio 98 — Luca Alberti Edition"
        win.minSize = NSSize(width: 820, height: 640)
        // Dream Corporation desktop slate-lavender backdrop prevents any white flash during load.
        win.backgroundColor = NSColor(red: 0.298, green: 0.357, blue: 0.486, alpha: 1.0)
        win.center()
        win.setFrameAutosaveName("AudiobookStudio98MainWindow")

        super.init(window: win)
        win.delegate = self

        let webConfig = WKWebViewConfiguration()
        webConfig.preferences.setValue(true, forKey: "developerExtrasEnabled")

        let handler = LocalAssetSchemeHandler(uiRootPath: uiRootPath)
        self.schemeHandler = handler
        webConfig.setURLSchemeHandler(handler, forURLScheme: LocalAssetSchemeHandler.scheme)

        let nativeBridge = NativeBridge(
            config: config,
            onRetryConnection: onRetryConnection,
            diagnosticsSupervisor: diagnosticsSupervisor,
            onRequestAutoClose: onRequestAutoClose,
            onRefreshInterface: { [weak self] in
                self?.refreshInterface()
            }
        )
        self.bridge = nativeBridge

        let appVersionJSON = (try? String(data: JSONEncoder().encode(StudioConfig.releaseVersion), encoding: .utf8)) ?? "\"1.0.0-beta.3\""
        let appBuildJSON = (try? String(data: JSONEncoder().encode(StudioConfig.buildIdentifier), encoding: .utf8)) ?? "\"98.19.dev\""

        let userContent = WKUserContentController()
        userContent.add(WeakScriptMessageHandler(nativeBridge), name: "studio98Native")
        let bridgeScript = WKUserScript(
            source: """
            window.__STUDIO98_APP_BUILD__ = { version: \(appVersionJSON), buildId: \(appBuildJSON) };
            window.__STUDIO98_NATIVE__ = {
              platform: 'macos-wkwebview',
              invoke(action, payload = {}) {
                return new Promise((resolve) => {
                  const callbackId = 'cb_' + Date.now() + '_' + Math.random().toString(36).slice(2, 8);
                  window.__studio98NativePending = window.__studio98NativePending || {};
                  window.__studio98NativePending[callbackId] = resolve;
                  window.webkit.messageHandlers.studio98Native.postMessage({ action, callbackId, ...payload });
                });
              }
            };
            window.__studio98NativeResolve = function(callbackId, result) {
              const map = window.__studio98NativePending || {};
              if (map[callbackId]) {
                const fn = map[callbackId];
                delete map[callbackId];
                fn(result);
              }
            };
            window.__studio98JsErrors = [];
            window.addEventListener('error', function(ev) {
              const msg = (ev && ev.message ? ev.message : 'Script error') + (ev && ev.filename ? ' @ ' + ev.filename + ':' + ev.lineno : '');
              window.__studio98JsErrors.push(msg);
              try { window.webkit.messageHandlers.studio98Native.postMessage({ action: 'reportJsError', message: msg }); } catch (_) {}
            });
            window.addEventListener('unhandledrejection', function(ev) {
              const msg = 'UnhandledRejection: ' + (ev && ev.reason ? String(ev.reason) : 'unknown');
              window.__studio98JsErrors.push(msg);
              try { window.webkit.messageHandlers.studio98Native.postMessage({ action: 'reportJsError', message: msg }); } catch (_) {}
            });
            """,
            injectionTime: .atDocumentStart,
            forMainFrameOnly: true
        )
        userContent.addUserScript(bridgeScript)
        webConfig.userContentController = userContent

        let contentBounds = win.contentView?.bounds ?? rect
        let wv = WKWebView(frame: contentBounds, configuration: webConfig)
        wv.autoresizingMask = [.width, .height]
        wv.setValue(false, forKey: "drawsBackground")
        wv.uiDelegate = self
        wv.navigationDelegate = self
        nativeBridge.webView = wv
        nativeBridge.window = win
        self.webView = wv

        win.contentView?.addSubview(wv)
        invalidateWebCacheIfBuildChanged()
    }

    /// Invalidates ONLY HTTP/disk/memory/fetch caches when the app build identifier changes.
    /// Explicitly preserves localStorage, IndexedDB, cookies, preferences, jobs, and model caches.
    func invalidateWebCacheIfBuildChanged(completion: (@MainActor () -> Void)? = nil) {
        let currentBuild = StudioConfig.buildIdentifier
        let previousBuild = UserDefaults.standard.string(forKey: Self.lastWebCacheBuildKey)
        if previousBuild == currentBuild {
            completion?()
            return
        }
        didInvalidateCacheOnLaunch = true
        let store = webView?.configuration.websiteDataStore ?? WKWebsiteDataStore.default()
        store.removeData(ofTypes: Self.safeCacheDataTypes, modifiedSince: .distantPast) { [weak self] in
            Task { @MainActor [weak self] in
                UserDefaults.standard.set(currentBuild, forKey: Self.lastWebCacheBuildKey)
                self?.didInvalidateCacheOnLaunch = true
                completion?()
            }
        }
    }

    /// Safe UI refresh: clears ONLY HTTP/memory/fetch caches and reloads from origin without
    /// touching localStorage, session cookies, host settings, jobs, or model caches.
    func refreshInterface() {
        let store = webView?.configuration.websiteDataStore ?? WKWebsiteDataStore.default()
        store.removeData(ofTypes: Self.safeCacheDataTypes, modifiedSince: .distantPast) { [weak self] in
            Task { @MainActor [weak self] in
                guard let self, let wv = self.webView else { return }
                wv.reloadFromOrigin()
            }
        }
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    func tearDown() {
        onNavigationDidFinish = nil
        webView?.configuration.userContentController.removeScriptMessageHandler(forName: "studio98Native")
        webView?.uiDelegate = nil
        webView?.navigationDelegate = nil
        window?.delegate = nil
        bridge?.webView = nil
        bridge?.window = nil
    }

    func presentWindow() {
        guard let win = window else { return }
        isClosedByUser = false
        if win.isMiniaturized {
            win.deminiaturize(nil)
        }
        showWindow(nil)
        win.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func loadRemoteURL(_ url: URL) {
        hasFinishedInitialLoad = false
        lastNavigationError = nil
        let req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 30)
        webView?.load(req)
    }

    func loadBundledApp(queryItems: [URLQueryItem] = []) {
        hasFinishedInitialLoad = false
        lastNavigationError = nil
        let url = LocalAssetSchemeHandler.appURL(queryItems: queryItems)
        let req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 30)
        webView?.load(req)
    }

    func evaluateJavaScriptSafely(_ script: String) {
        webView?.evaluateJavaScript(script, completionHandler: nil)
    }

    func enqueueDroppedBookFilename(_ filename: String) {
        if hasFinishedInitialLoad {
            deliverDroppedBookFilename(filename)
        } else {
            pendingDroppedFilenames.append(filename)
        }
    }

    private func deliverDroppedBookFilename(_ filename: String) {
        let nameJSON = (try? String(data: JSONEncoder().encode(filename), encoding: .utf8)) ?? "\"\""
        evaluateJavaScriptSafely("window.__studio98NotifyDroppedPath && window.__studio98NotifyDroppedPath(\(nameJSON));")
    }

    // MARK: - NSWindowDelegate

    func windowWillClose(_ notification: Notification) {
        isClosedByUser = true
    }

    func windowDidResize(_ notification: Notification) {
        notifyViewportChanged()
    }

    func windowDidEndLiveResize(_ notification: Notification) {
        notifyViewportChanged()
    }

    func windowDidEnterFullScreen(_ notification: Notification) {
        notifyViewportChanged()
    }

    func windowDidExitFullScreen(_ notification: Notification) {
        notifyViewportChanged()
    }

    func windowDidChangeScreen(_ notification: Notification) {
        notifyViewportChanged()
    }

    func windowDidChangeBackingProperties(_ notification: Notification) {
        notifyViewportChanged()
    }

    private func notifyViewportChanged() {
        guard hasFinishedInitialLoad else { return }
        evaluateJavaScriptSafely("window.__studio98NotifyViewportChange && window.__studio98NotifyViewportChange();")
    }

    // MARK: - WKNavigationDelegate

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        hasFinishedInitialLoad = true
        let queued = pendingDroppedFilenames
        pendingDroppedFilenames.removeAll()
        for name in queued {
            deliverDroppedBookFilename(name)
        }
        onNavigationDidFinish?()
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        handleWebNavigationFailure(error)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        handleWebNavigationFailure(error)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        fputs("[Studio98] WKWebView content process terminated; reloading bundled UI.\n", stderr)
        loadBundledApp(queryItems: [URLQueryItem(name: "connectionError", value: "Web content process restarted. Click Retry Connection to reconnect.")])
    }

    private func handleWebNavigationFailure(_ error: Error) {
        let nsErr = error as NSError
        if nsErr.domain == NSURLErrorDomain && nsErr.code == NSURLErrorCancelled {
            return
        }
        lastNavigationError = error.localizedDescription
        fputs("[Studio98 WebView Navigation Error] \(error.localizedDescription)\n", stderr)
        if webView?.url?.scheme != LocalAssetSchemeHandler.scheme {
            loadBundledApp(queryItems: [
                URLQueryItem(name: "connectionError", value: "Failed to load local broker UI: \(error.localizedDescription)")
            ])
        }
    }

    // MARK: - WKUIDelegate (Native file picker & JS dialogs)

    func webView(
        _ webView: WKWebView,
        runJavaScriptAlertPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping () -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "Audiobook Studio 98"
        alert.informativeText = message
        alert.addButton(withTitle: "OK")
        if let win = window, win.isVisible {
            alert.beginSheetModal(for: win) { _ in completionHandler() }
        } else {
            alert.runModal()
            completionHandler()
        }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptConfirmPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping (Bool) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "Audiobook Studio 98"
        alert.informativeText = message
        alert.addButton(withTitle: "Continue")
        alert.addButton(withTitle: "Cancel")
        if let win = window, win.isVisible {
            alert.beginSheetModal(for: win) { response in
                completionHandler(response == .alertFirstButtonReturn)
            }
        } else {
            let response = alert.runModal()
            completionHandler(response == .alertFirstButtonReturn)
        }
    }

    func webView(
        _ webView: WKWebView,
        runOpenPanelWith parameters: WKOpenPanelParameters,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping ([URL]?) -> Void
    ) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.allowedContentTypes = [
            UTType(filenameExtension: "epub") ?? .data,
            .pdf,
            .plainText,
            UTType(filenameExtension: "md") ?? .plainText
        ]
        if let win = window, win.isVisible {
            panel.beginSheetModal(for: win) { response in
                completionHandler(response == .OK ? panel.urls : nil)
            }
        } else {
            let response = panel.runModal()
            completionHandler(response == .OK ? panel.urls : nil)
        }
    }
}
