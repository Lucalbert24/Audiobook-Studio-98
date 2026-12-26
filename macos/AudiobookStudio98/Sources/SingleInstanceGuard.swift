import AppKit
import Darwin
import Foundation

extension Notification.Name {
    static let studio98ReopenExisting = Notification.Name("app.studio98.public.reopen")
}

/// Race-safe single-instance guard using an atomic POSIX `flock` lockfile
/// paired with DistributedNotificationCenter activation of the running primary instance.
final class SingleInstanceGuard {
    private var lockFD: Int32 = -1
    private let lockPath: String
    private let checkBundleRunning: Bool

    init(lockPath: String? = nil) {
        if let lockPath {
            self.lockPath = lockPath
            self.checkBundleRunning = false
        } else {
            let dir = StudioConfig.configDirectory
            try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            self.lockPath = dir.appendingPathComponent("instance.lock").path
            let customHome = ProcessInfo.processInfo.environment["STUDIO98_HOME"]
            self.checkBundleRunning = (customHome == nil || customHome?.isEmpty == true)
        }
    }

    deinit {
        release()
    }

    /// Attempts to acquire the exclusive instance lock without blocking.
    /// Returns `true` if this process is the sole primary instance.
    /// POSIX `flock` is kernel-owned and automatically released if the primary crashes.
    func acquirePrimaryLock() -> Bool {
        if checkBundleRunning {
            let myPid = ProcessInfo.processInfo.processIdentifier
            let bundleID = Bundle.main.bundleIdentifier ?? "app.studio98.public"
            let others = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
                .filter { $0.processIdentifier != myPid && !$0.isTerminated }
            if !others.isEmpty {
                return false
            }
        }
        let fd = open(lockPath, O_CREAT | O_RDWR, 0o600)
        guard fd >= 0 else { return true } // Fail open only if filesystem denies lock dir
        if flock(fd, LOCK_EX | LOCK_NB) == 0 {
            lockFD = fd
            let pidString = "\(ProcessInfo.processInfo.processIdentifier)\n"
            ftruncate(fd, 0)
            lseek(fd, 0, SEEK_SET)
            _ = pidString.withCString { ptr in
                write(fd, ptr, strlen(ptr))
            }
            return true
        }
        close(fd)
        return false
    }

    /// Signals the already-running primary instance to restore & foreground its window,
    /// forwarding any book file paths passed on the command line.
    func signalExistingInstance(arguments: [String] = CommandLine.arguments) {
        let allowed = Set(["epub", "pdf", "txt", "md"])
        let files = arguments.dropFirst().filter { arg in
            !arg.hasPrefix("-") && allowed.contains(URL(fileURLWithPath: arg).pathExtension.lowercased())
        }
        let userInfo: [AnyHashable: Any]? = files.isEmpty ? nil : ["files": files]
        DistributedNotificationCenter.default().postNotificationName(
            .studio98ReopenExisting,
            object: nil,
            userInfo: userInfo,
            deliverImmediately: true
        )
        let myPid = ProcessInfo.processInfo.processIdentifier
        let bundleID = Bundle.main.bundleIdentifier ?? "app.studio98.public"
        for app in NSRunningApplication.runningApplications(withBundleIdentifier: bundleID) where app.processIdentifier != myPid {
            app.activate(options: [.activateAllWindows])
        }
        // Allow XPC/distnoted delivery to flush before exit(0).
        RunLoop.current.run(until: Date().addingTimeInterval(0.15))
    }

    func release() {
        if lockFD >= 0 {
            flock(lockFD, LOCK_UN)
            close(lockFD)
            lockFD = -1
        }
    }
}
