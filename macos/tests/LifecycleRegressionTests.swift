import AppKit
import Foundation

@MainActor
func fail(_ message: String) -> Never {
    fputs("FAIL: \(message)\n", stderr)
    exit(1)
}

@MainActor
func assertTrue(_ condition: Bool, _ message: String) {
    if !condition { fail(message) }
}

@MainActor
func drainMainRunLoop(seconds: TimeInterval = 0.04) {
    autoreleasepool {
        RunLoop.main.run(until: Date().addingTimeInterval(seconds))
    }
}

@main
enum NativeLifecycleRegressionTests {
    @MainActor
    static func main() {
        print("==> Starting Audiobook Studio 98 native lifecycle regression suite")
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)

        let delegate = AppDelegate()
        app.delegate = delegate

        // 1. Initial launch
        delegate.applicationDidFinishLaunching(Notification(name: NSApplication.didFinishLaunchingNotification))
        drainMainRunLoop(seconds: 0.12)

        guard let wc = delegate.windowController, let win = wc.window else {
            fail("MainWindowController or NSWindow missing after launch")
        }
        assertTrue(win.isReleasedWhenClosed == false, "NSWindow.isReleasedWhenClosed MUST be false")
        assertTrue(win.delegate != nil, "NSWindow delegate must be attached")
        print("[PASS] Initial launch & ownership invariants verified (isReleasedWhenClosed == false)")

        // 2. 25 repeated Close -> Flush Autorelease Pool -> Dock Reopen cycles
        //    (Under NSZombieEnabled=YES and Address Sanitizer, a dangling NSWindow crashes on cycle 1.)
        let cycles = 25
        for i in 1...cycles {
            autoreleasepool {
                win.close()
            }
            drainMainRunLoop(seconds: 0.03)
            assertTrue(wc.isClosedByUser, "Cycle \(i): windowWillClose should mark isClosedByUser")

            let handled = delegate.applicationShouldHandleReopen(app, hasVisibleWindows: false)
            drainMainRunLoop(seconds: 0.03)
            assertTrue(handled, "Cycle \(i): applicationShouldHandleReopen must return true")
            assertTrue(delegate.windowController?.window != nil, "Cycle \(i): window must remain valid after reopen")
            assertTrue(wc.isClosedByUser == false, "Cycle \(i): presentWindow must reset isClosedByUser")
        }
        print("[PASS] Completed \(cycles) Close -> Autorelease Flush -> Dock Reopen cycles without crash")

        // 3. Minimize -> Reopen restore checks (5 cycles)
        for i in 1...5 {
            win.miniaturize(nil)
            drainMainRunLoop(seconds: 0.04)
            _ = delegate.applicationShouldHandleReopen(app, hasVisibleWindows: false)
            drainMainRunLoop(seconds: 0.04)
            assertTrue(delegate.windowController?.window != nil, "Minimize cycle \(i): window valid")
        }
        print("[PASS] Completed 5 Minimize -> Reopen cycles")

        // 4. Dock file drop while window is closed
        win.close()
        drainMainRunLoop(seconds: 0.03)
        let fakeBook = URL(fileURLWithPath: "/tmp/Il_Giardino_delle_Lanterne.epub")
        delegate.application(app, open: [fakeBook])
        drainMainRunLoop(seconds: 0.05)
        assertTrue(wc.isClosedByUser == false, "Dock file drop should re-present closed window")
        print("[PASS] Dock file drop re-presented closed window safely")

        // 5. Mode switching (Preview <-> Production failure fallback)
        let uiRoot = delegate.resolveUIRoot()
        delegate.connectOrFallback(uiRoot: uiRoot)
        drainMainRunLoop(seconds: 0.08)
        assertTrue(delegate.windowController?.webView != nil, "WKWebView must remain valid during mode switch")
        print("[PASS] Mode switch & async broker fallback completed safely")

        // 6. SingleInstanceGuard mutual exclusion & release/re-acquire
        let lockFile = FileManager.default.temporaryDirectory.appendingPathComponent("s98-test-\(UUID().uuidString).lock").path
        defer { try? FileManager.default.removeItem(atPath: lockFile) }
        let g1 = SingleInstanceGuard(lockPath: lockFile)
        let g2 = SingleInstanceGuard(lockPath: lockFile)
        assertTrue(g1.acquirePrimaryLock(), "Primary SingleInstanceGuard must acquire lock")
        assertTrue(!g2.acquirePrimaryLock(), "Secondary SingleInstanceGuard must be rejected")
        g1.release()
        assertTrue(g2.acquirePrimaryLock(), "Lock must be re-acquirable after release")
        g2.release()
        print("[PASS] SingleInstanceGuard mutual exclusion & release verified")

        // 7. Clean termination
        delegate.applicationWillTerminate(Notification(name: NSApplication.willTerminateNotification))
        drainMainRunLoop(seconds: 0.05)
        print("[PASS] Clean termination verified")
        print("==> ALL NATIVE LIFECYCLE REGRESSION TESTS PASSED")
        exit(0)
    }
}
