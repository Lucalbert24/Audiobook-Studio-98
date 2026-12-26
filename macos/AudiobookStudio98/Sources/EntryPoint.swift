import AppKit
import Foundation

@main
enum AudiobookStudio98App {
    @MainActor static var retainedDelegate: AppDelegate?
    @MainActor static var retainedInstanceGuard: SingleInstanceGuard?

    @MainActor
    static func main() {
        let args = CommandLine.arguments
        let snapshot = args.contains("--verify-snapshots") || args.contains("--verify-setup-snapshots")
        let bypassSingleInstance = args.contains("--allow-multiple-for-test") || snapshot
        if !bypassSingleInstance {
            let guardObj = SingleInstanceGuard()
            if !guardObj.acquirePrimaryLock() {
                fputs("[Studio98] Existing instance detected — activating primary window and exiting.\n", stderr)
                guardObj.signalExistingInstance()
                exit(0)
            }
            retainedInstanceGuard = guardObj
        }

        let app = NSApplication.shared
        let delegate = AppDelegate(instanceGuard: retainedInstanceGuard)
        retainedDelegate = delegate
        app.delegate = delegate
        if snapshot {
            app.setActivationPolicy(.accessory)
            delegate.applicationDidFinishLaunching(Notification(name: NSApplication.didFinishLaunchingNotification))
            let deadline = Date().addingTimeInterval(35)
            while Date() < deadline {
                RunLoop.main.run(until: Date().addingTimeInterval(0.1))
            }
            fputs("Timed out waiting for the native snapshots.\n", stderr)
            exit(1)
        }
        app.setActivationPolicy(.regular)
        app.run()
    }
}
