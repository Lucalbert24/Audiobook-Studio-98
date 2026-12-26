import AppKit
import Foundation
import WebKit

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private(set) var windowController: MainWindowController?
    private var config: StudioConfig = StudioConfig.defaultConfig
    private var supervisor: BrokerSupervisor?
    private var instanceGuard: SingleInstanceGuard?
    private var headlessLifecycleTest = false
    private var isTerminating = false
    private var reopenObserver: NSObjectProtocol?

    init(instanceGuard: SingleInstanceGuard? = nil) {
        self.instanceGuard = instanceGuard
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let args = CommandLine.arguments
        headlessLifecycleTest = args.contains("--headless-lifecycle-test")
        let bypassSingleInstance = args.contains("--allow-multiple-for-test")
            || args.contains("--verify-snapshots")
            || headlessLifecycleTest

        if !bypassSingleInstance {
            if self.instanceGuard == nil {
                let guardObj = SingleInstanceGuard()
                if !guardObj.acquirePrimaryLock() {
                    fputs("[Studio98] Existing instance detected — activating primary window and exiting.\n", stderr)
                    guardObj.signalExistingInstance()
                    exit(0)
                }
                self.instanceGuard = guardObj
            }
            self.reopenObserver = DistributedNotificationCenter.default().addObserver(
                forName: .studio98ReopenExisting,
                object: nil,
                queue: .main
            ) { [weak self] note in
                let files = note.userInfo?["files"] as? [String] ?? []
                Task { @MainActor [weak self] in
                    guard let self, !self.isTerminating else { return }
                    let wc = self.ensureWindowController()
                    wc.presentWindow()
                    NSApp.activate(ignoringOtherApps: true)
                    if let first = files.first {
                        wc.enqueueDroppedBookFilename(URL(fileURLWithPath: first).lastPathComponent)
                    }
                }
            }
        }

        config = StudioConfig.loadOrCreate()
        let uiRoot = resolveUIRoot()
        supervisor = BrokerSupervisor(config: config, uiRootPath: uiRoot)

        NotificationCenter.default.addObserver(
            self,
            selector: #selector(handleOpenSetupNotification),
            name: Notification.Name("Studio98OpenSetup"),
            object: nil
        )
        setupMenuBar()
        let wc = ensureWindowController()
        wc.presentWindow()

        if let idx = args.firstIndex(of: "--verify-snapshots"), idx + 1 < args.count {
            let outDir = args[idx + 1]
            runNativeSnapshotVerification(outputDir: outDir)
            return
        }

        connectOrFallback(uiRoot: uiRoot)
    }

    func applicationWillTerminate(_ notification: Notification) {
        isTerminating = true
        if let obs = reopenObserver {
            DistributedNotificationCenter.default().removeObserver(obs)
            reopenObserver = nil
        }
        supervisor?.stopBroker()
        windowController?.tearDown()
        instanceGuard?.release()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        guard !isTerminating else { return false }
        let wc = ensureWindowController()
        wc.presentWindow()
        return true
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        guard !isTerminating, let url = urls.first else { return }
        let wc = ensureWindowController()
        wc.presentWindow()
        let allowed = ["epub", "pdf", "txt", "md"]
        guard allowed.contains(url.pathExtension.lowercased()) else { return }
        wc.enqueueDroppedBookFilename(url.lastPathComponent)
    }

    @discardableResult
    func ensureWindowController() -> MainWindowController {
        if let existing = windowController, existing.window != nil {
            return existing
        }
        let wc = MainWindowController(
            config: config,
            uiRootPath: resolveUIRoot(),
            onRetryConnection: { [weak self] in
                guard let self, !self.isTerminating else { return }
                self.connectOrFallback(uiRoot: self.resolveUIRoot())
            },
            diagnosticsSupervisor: { [weak self] in self?.supervisor },
            onRequestAutoClose: { [weak self] in
                guard let self, !self.isTerminating else { return }
                self.windowController?.window?.close()
                NSApp.terminate(nil)
            }
        )
        self.windowController = wc
        return wc
    }

    func resolveUIRoot() -> String {
        if let resPath = Bundle.main.resourcePath {
            let bundled = (resPath as NSString).appendingPathComponent("ui")
            if FileManager.default.fileExists(atPath: (bundled as NSString).appendingPathComponent("index.html")) {
                return bundled
            }
        }
        return (FileManager.default.currentDirectoryPath as NSString).appendingPathComponent("ui")
    }

    func connectOrFallback(uiRoot: String) {
        guard !isTerminating else { return }
        let wc = ensureWindowController()

        // Immediately render the branded startup state over studio98-app:// so the window is NEVER blank.
        wc.loadBundledApp(queryItems: [URLQueryItem(name: "starting", value: "1")])

        if headlessLifecycleTest {
            return
        }

        supervisor?.startBroker { [weak self] result in
            Task { @MainActor [weak self] in
                guard let self, !self.isTerminating else { return }
                let activeWC = self.ensureWindowController()
                switch result {
                case .success(let launchURL):
                    activeWC.loadRemoteURL(launchURL)
                case .failure(let error):
                    // Truthful controller error state — NEVER fall back to simulated Preview Mode.
                    activeWC.loadBundledApp(queryItems: [
                        URLQueryItem(name: "connectionError", value: error.localizedDescription)
                    ])
                }
            }
        }
    }

    /// Captures real native WKWebView snapshots directly from the packaged macOS app
    /// connected to the live local controller (zero Preview Mode, zero mock data).
    private func runNativeSnapshotVerification(outputDir: String) {
        try? FileManager.default.createDirectory(atPath: outputDir, withIntermediateDirectories: true)
        let wc = ensureWindowController()

        supervisor?.startBroker { [weak self] result in
            Task { @MainActor [weak self] in
                guard let self else { return }
                guard case .success(let launchURL) = result else {
                    fputs("[Studio98 Verify FAIL] Could not start local controller for native snapshot verification.\n", stderr)
                    exit(1)
                }
                self.captureLiveControllerSnapshots(wc: wc, launchURL: launchURL, outputDir: outputDir)
            }
        }
    }

    private func captureLiveControllerSnapshots(wc: MainWindowController, launchURL: URL, outputDir: String) {
        var comps = URLComponents(url: launchURL, resolvingAgainstBaseURL: false)!
        comps.path = "/"
        comps.query = nil
        comps.fragment = nil
        let baseOrigin = comps.url!

        func liveURL(_ query: [URLQueryItem]) -> URL {
            var c = URLComponents(url: baseOrigin, resolvingAgainstBaseURL: false)!
            c.path = "/"
            c.queryItems = query.isEmpty ? nil : query
            return c.url!
        }

        struct Step {
            let filename: String
            let load: () -> Void
            let preSnapshotJS: String?
        }

        let steps: [Step] = [
            Step(
                filename: "native-01-live-startup.png",
                load: { wc.loadRemoteURL(launchURL) },
                preSnapshotJS: nil
            ),
            Step(
                filename: "native-02-manage-hosts.png",
                load: { wc.loadRemoteURL(liveURL([URLQueryItem(name: "ui_lang", value: "en")])) },
                preSnapshotJS: "document.getElementById('open-hosts-modal-btn')?.click();"
            ),
            Step(
                filename: "native-03-add-remote-mac.png",
                load: { wc.loadRemoteURL(liveURL([URLQueryItem(name: "ui_lang", value: "en")])) },
                preSnapshotJS: "document.getElementById('open-hosts-modal-btn')?.click(); document.getElementById('show-add-remote-btn')?.click();"
            ),
            Step(
                filename: "native-04-controller-starting.png",
                load: { wc.loadBundledApp(queryItems: [URLQueryItem(name: "starting", value: "1"), URLQueryItem(name: "ui_lang", value: "en")]) },
                preSnapshotJS: nil
            ),
            Step(
                filename: "native-05-controller-error.png",
                load: {
                    wc.loadBundledApp(queryItems: [
                        URLQueryItem(name: "ui_lang", value: "en"),
                        URLQueryItem(name: "connectionError", value: "Local controller process was interrupted. Click Retry Connection to restart.")
                    ])
                },
                preSnapshotJS: nil
            ),
            Step(
                filename: "native-06-themes-miami.png",
                load: {
                    wc.loadRemoteURL(liveURL([
                        URLQueryItem(name: "view", value: "themes"),
                        URLQueryItem(name: "theme", value: "miami-1989")
                    ]))
                },
                preSnapshotJS: nil
            ),
            Step(
                filename: "native-07-narrow-host-panel.png",
                load: {
                    wc.window?.setContentSize(NSSize(width: 820, height: 680))
                    wc.loadRemoteURL(liveURL([URLQueryItem(name: "ui_lang", value: "en")]))
                },
                preSnapshotJS: """
                (() => {
                  const card = document.querySelector('.host-panel-card');
                  const header = document.querySelector('.host-panel-title-group');
                  const refreshBtn = document.getElementById('refresh-interface-btn');
                  if (!card || !header || !refreshBtn) throw new Error('Missing RC16 host panel or Refresh Interface button');
                  if (header.getBoundingClientRect().width < 200) throw new Error('Host title group collapsed below 200px: ' + header.getBoundingClientRect().width);
                  if (card.scrollWidth > card.clientWidth + 4) throw new Error('Host panel horizontal overflow: ' + card.scrollWidth + ' > ' + card.clientWidth);
                  if (!window.__STUDIO98_APP_BUILD__?.buildId) throw new Error('Missing __STUDIO98_APP_BUILD__');
                  if (!window.__STUDIO98_CONTROLLER_BUILD__?.buildId) throw new Error('Missing __STUDIO98_CONTROLLER_BUILD__');
                  localStorage.setItem('as98_rc16_upgrade_probe', 'preserved');
                })();
                """
            ),
            Step(
                filename: "native-08-language-setup.png",
                load: {
                    wc.window?.setContentSize(NSSize(width: 1240, height: 840))
                    wc.loadRemoteURL(liveURL([URLQueryItem(name: "welcome_lang", value: "1")]))
                },
                preSnapshotJS: """
                (() => {
                  if (!document.getElementById('language-onboarding-screen')) throw new Error('Missing pre-setup language selection screen');
                })();
                """
            ),
            Step(
                filename: "native-09-studio-en.png",
                load: {
                    wc.window?.setContentSize(NSSize(width: 1240, height: 840))
                    wc.loadRemoteURL(liveURL([URLQueryItem(name: "ui_lang", value: "en")]))
                },
                preSnapshotJS: """
                (() => {
                  if (!document.getElementById('taskbar-locale-switcher')) throw new Error('Missing taskbar IT/EN switcher');
                })();
                """
            ),
            Step(
                filename: "native-10-studio-it.png",
                load: {
                    wc.window?.setContentSize(NSSize(width: 1240, height: 840))
                    wc.loadRemoteURL(liveURL([URLQueryItem(name: "ui_lang", value: "it")]))
                },
                preSnapshotJS: """
                (() => {
                  if (!(document.body.innerText || '').includes('Converti Libro')) throw new Error('Italian localization not active');
                })();
                """
            ),
            Step(
                filename: "native-11-voice-library.png",
                load: {
                    wc.window?.setContentSize(NSSize(width: 1240, height: 840))
                    wc.loadRemoteURL(liveURL([
                        URLQueryItem(name: "ui_lang", value: "en"),
                        URLQueryItem(name: "view", value: "voices")
                    ]))
                },
                preSnapshotJS: """
                (() => {
                  const cards = document.querySelectorAll('[data-voice-card]');
                  if (cards.length !== 8) throw new Error('Expected 8 Voice Library narrator cards, got ' + cards.length);
                  if (!document.getElementById('voice-lib-seek-slider')) throw new Error('Missing Voice Library seek slider');
                })();
                """
            ),
        ]

        var index = 0

        func runNext() {
            if index >= steps.count {
                fputs("[Studio98 Verify] All \(steps.count) native WKWebView snapshots passed.\n", stdout)
                self.supervisor?.stopBroker()
                NSApp.terminate(nil)
                exit(0)
            }
            let step = steps[index]
            index += 1
            wc.onNavigationDidFinish = { [weak wc] in
                guard let wc, let wv = wc.webView else { return }
                // Note: /launch#token redirects to / after exchanging session cookie; wait for / before snapshotting step 1.
                if step.filename == "native-01-live-startup.png", wv.url?.path == "/launch" {
                    return
                }
                wc.onNavigationDidFinish = nil
                let settleDelay = step.preSnapshotJS != nil ? 0.65 : 0.75
                DispatchQueue.main.asyncAfter(deadline: .now() + settleDelay) {
                    let prepareJS = step.preSnapshotJS ?? ""
                    let evalScript = """
                    (() => {
                      \(prepareJS)
                      return {
                        textLen: (document.body.innerText || '').trim().length,
                        bodyText: (document.body.innerText || ''),
                        errors: window.__studio98JsErrors || []
                      };
                    })()
                    """
                    wv.evaluateJavaScript(evalScript) { val, err in
                        if let err {
                            fputs("[Studio98 Verify FAIL] JS eval error on \(step.filename): \(err)\n", stderr)
                            exit(2)
                        }
                        if let dict = val as? [String: Any] {
                            let textLen = dict["textLen"] as? Int ?? 0
                            let bodyText = dict["bodyText"] as? String ?? ""
                            let jsErrors = dict["errors"] as? [String] ?? []
                            if textLen < 40 {
                                fputs("[Studio98 Verify FAIL] Blank/empty DOM on \(step.filename) (textLen=\(textLen))\n", stderr)
                                exit(3)
                            }
                            if bodyText.contains("Preview Mode") || bodyText.contains("PREVIEW") || bodyText.contains("Il Giardino delle Lanterne") {
                                fputs("[Studio98 Verify FAIL] Forbidden Preview Mode / mock book detected on \(step.filename)\n", stderr)
                                exit(8)
                            }
                            if !jsErrors.isEmpty {
                                fputs("[Studio98 Verify FAIL] Unhandled JS errors on \(step.filename): \(jsErrors)\n", stderr)
                                exit(4)
                            }
                        }
                        DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) {
                            let snapCfg = WKSnapshotConfiguration()
                            snapCfg.rect = wv.bounds
                            wv.takeSnapshot(with: snapCfg) { image, snapErr in
                                if let snapErr {
                                    fputs("[Studio98 Verify FAIL] Snapshot error on \(step.filename): \(snapErr)\n", stderr)
                                    exit(5)
                                }
                                guard let image,
                                      let tiff = image.tiffRepresentation,
                                      let rep = NSBitmapImageRep(data: tiff),
                                      let png = rep.representation(using: .png, properties: [:]) else {
                                    fputs("[Studio98 Verify FAIL] Could not encode PNG for \(step.filename)\n", stderr)
                                    exit(6)
                                }
                                let nonWhiteRatio = Self.measureNonWhitePixelRatio(rep: rep)
                                if nonWhiteRatio < 0.15 {
                                    fputs("[Studio98 Verify FAIL] White screen detected on \(step.filename) (nonWhiteRatio=\(nonWhiteRatio))\n", stderr)
                                    exit(7)
                                }
                                let dest = (outputDir as NSString).appendingPathComponent(step.filename)
                                try? png.write(to: URL(fileURLWithPath: dest))
                                fputs(String(format: "[Studio98 Verify PASS] %@ (nonWhite=%.1f%%)\n", step.filename, nonWhiteRatio * 100.0), stdout)
                                runNext()
                            }
                        }
                    }
                }
            }
            step.load()
        }

        runNext()
    }

    private static func measureNonWhitePixelRatio(rep: NSBitmapImageRep) -> Double {
        let w = rep.pixelsWide
        let h = rep.pixelsHigh
        guard w > 0, h > 0 else { return 0.0 }
        let stepX = max(1, w / 80)
        let stepY = max(1, h / 60)
        var total = 0
        var nonWhite = 0
        var y = 0
        while y < h {
            var x = 0
            while x < w {
                if let c = rep.colorAt(x: x, y: y)?.usingColorSpace(.sRGB) {
                    total += 1
                    if c.redComponent < 0.96 || c.greenComponent < 0.96 || c.blueComponent < 0.96 {
                        nonWhite += 1
                    }
                }
                x += stepX
            }
            y += stepY
        }
        return total > 0 ? Double(nonWhite) / Double(total) : 0.0
    }

    // MARK: - Menu Bar

    private func setupMenuBar() {
        let mainMenu = NSMenu()

        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About Audiobook Studio 98", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Manage Processing Hosts…", action: #selector(menuManageHosts), keyEquivalent: ",")
        let reconnectItem = NSMenuItem(title: "Reconnect Local Controller", action: #selector(menuReconnectBroker), keyEquivalent: "r")
        reconnectItem.keyEquivalentModifierMask = [.command, .shift]
        appMenu.addItem(reconnectItem)
        let refreshItem = NSMenuItem(title: "Refresh Interface", action: #selector(menuRefreshInterface), keyEquivalent: "r")
        refreshItem.keyEquivalentModifierMask = [.command]
        appMenu.addItem(refreshItem)
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide Audiobook Studio 98", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Quit Audiobook Studio 98", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appMenuItem.submenu = appMenu

        let fileMenuItem = NSMenuItem()
        mainMenu.addItem(fileMenuItem)
        let fileMenu = NSMenu(title: "File")
        fileMenu.addItem(withTitle: "New / Show Studio Window", action: #selector(menuShowMainWindow), keyEquivalent: "n")
        fileMenu.addItem(withTitle: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        fileMenuItem.submenu = fileMenu

        let editMenuItem = NSMenuItem()
        mainMenu.addItem(editMenuItem)
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu

        let windowMenuItem = NSMenuItem()
        mainMenu.addItem(windowMenuItem)
        let windowMenu = NSMenu(title: "Window")
        windowMenu.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windowMenu.addItem(withTitle: "Zoom", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        windowMenu.addItem(.separator())
        windowMenu.addItem(withTitle: "Audiobook Studio 98", action: #selector(menuShowMainWindow), keyEquivalent: "0")
        windowMenuItem.submenu = windowMenu
        NSApp.windowsMenu = windowMenu

        NSApp.mainMenu = mainMenu
    }

    @objc private func handleOpenSetupNotification() {
        menuManageHosts()
    }

    @objc private func menuManageHosts() {
        let wc = ensureWindowController()
        wc.presentWindow()
        if !(supervisor?.isRunning ?? false) {
            connectOrFallback(uiRoot: resolveUIRoot())
            return
        }
        wc.evaluateJavaScriptSafely("window.__studio98OpenHostsModal && window.__studio98OpenHostsModal();")
    }

    @objc private func menuShowMainWindow() {
        let wc = ensureWindowController()
        wc.presentWindow()
    }

    @objc private func menuReconnectBroker() {
        connectOrFallback(uiRoot: resolveUIRoot())
    }

    @objc private func menuRefreshInterface() {
        ensureWindowController().refreshInterface()
    }
}
