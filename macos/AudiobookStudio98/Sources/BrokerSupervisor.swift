import Foundation

struct DiagnosticReport: Codable {
    let timestamp: String
    let appVersion: String
    let buildId: String
    let studioHomeConfigured: Bool
    let hostsRegistryExists: Bool
    let controllerPythonAvailable: Bool
    let controllerPythonSource: String
    let localRuntimeReady: Bool
    let brokerRunning: Bool
    let launchURLReady: Bool
    let lastError: String?
    let notes: [String]
}

final class BrokerSupervisor: @unchecked Sendable {
    private let config: StudioConfig
    private let uiRootPath: String
    private let stateLock = NSLock()

    private var process: Process?
    private var generation: UInt64 = 0
    private var _launchURL: URL?
    private var _apiBaseURL: URL?
    private var _lastError: String?

    var launchURL: URL? {
        stateLock.lock()
        defer { stateLock.unlock() }
        return _launchURL
    }

    var apiBaseURL: URL? {
        stateLock.lock()
        defer { stateLock.unlock() }
        return _apiBaseURL
    }

    var lastError: String? {
        stateLock.lock()
        defer { stateLock.unlock() }
        return _lastError
    }

    init(config: StudioConfig, uiRootPath: String) {
        self.config = config
        self.uiRootPath = uiRootPath
    }

    deinit {
        stopBroker()
    }

    /// Starts the lightweight local loopback controller (`installer/studio serve`)
    /// immediately without requiring local ML models, FFmpeg, or SSH hosts.
    func startBroker(completion: @escaping @Sendable (Result<URL, Error>) -> Void) {
        let currentGen = resetAndIncrementGeneration()

        let proc = Process()
        proc.executableURL = StudioConfig.resources.appendingPathComponent("installer/studio")
        proc.arguments = [
            "serve",
            "--desktop", config.expandedPath(config.desktopPath),
            "--ui-root", uiRootPath
        ]
        var env = ProcessInfo.processInfo.environment
        env["STUDIO98_HOME"] = StudioConfig.configDirectory.path
        env["STUDIO98_BUILD_ID"] = StudioConfig.buildIdentifier
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc.environment = env

        let outPipe = Pipe()
        let errPipe = Pipe()
        proc.standardOutput = outPipe
        proc.standardError = errPipe

        let callbackLock = NSLock()
        var resolved = false
        var stderrBuffer = ""

        func finishOnce(_ result: Result<URL, Error>) {
            callbackLock.lock()
            let shouldFire = !resolved
            if shouldFire { resolved = true }
            callbackLock.unlock()
            guard shouldFire, self.isCurrentGeneration(currentGen) else { return }
            DispatchQueue.main.async {
                completion(result)
            }
        }

        outPipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard !data.isEmpty, let chunk = String(data: data, encoding: .utf8) else { return }
            for line in chunk.components(separatedBy: .newlines) {
                if let range = line.range(of: #"http://127\.0\.0\.1:\d+/launch#[A-Za-z0-9_\-]+"#, options: .regularExpression) {
                    let urlStr = String(line[range])
                    if let url = URL(string: urlStr) {
                        self?.recordLaunchURL(url, ifGeneration: currentGen)
                        finishOnce(.success(url))
                    }
                }
            }
        }

        errPipe.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            guard !data.isEmpty, let text = String(data: data, encoding: .utf8) else { return }
            callbackLock.lock()
            stderrBuffer += text
            callbackLock.unlock()
        }

        proc.terminationHandler = { [weak self] terminated in
            outPipe.fileHandleForReading.readabilityHandler = nil
            errPipe.fileHandleForReading.readabilityHandler = nil
            callbackLock.lock()
            let detail = stderrBuffer.trimmingCharacters(in: .whitespacesAndNewlines)
            callbackLock.unlock()
            let msg = detail.isEmpty
                ? "Local controller exited unexpectedly (status \(terminated.terminationStatus))."
                : "Local controller exited (\(terminated.terminationStatus)): \(detail.prefix(240))"
            self?.setLastError(msg, ifGeneration: currentGen)
            finishOnce(.failure(NSError(
                domain: "Studio98Broker",
                code: Int(terminated.terminationStatus),
                userInfo: [NSLocalizedDescriptionKey: msg]
            )))
        }

        do {
            try proc.run()
            storeProcess(proc, ifGeneration: currentGen)
        } catch {
            outPipe.fileHandleForReading.readabilityHandler = nil
            errPipe.fileHandleForReading.readabilityHandler = nil
            let msg = "Unable to start Studio 98 local controller: \(error.localizedDescription)"
            setLastError(msg, ifGeneration: currentGen)
            finishOnce(.failure(NSError(
                domain: "Studio98Broker",
                code: -1,
                userInfo: [NSLocalizedDescriptionKey: msg]
            )))
            return
        }

        DispatchQueue.global(qos: .userInitiated).asyncAfter(deadline: .now() + 12.0) { [weak self] in
            guard let self, self.isCurrentGeneration(currentGen) else { return }
            callbackLock.lock()
            let pending = !resolved
            let detail = stderrBuffer.trimmingCharacters(in: .whitespacesAndNewlines)
            callbackLock.unlock()
            guard pending else { return }
            let msg = detail.isEmpty
                ? "Timed out waiting for local Studio 98 controller startup."
                : "Local Studio 98 controller timed out: \(detail.prefix(240))"
            self.setLastError(msg, ifGeneration: currentGen)
            self.stopBroker()
            finishOnce(.failure(NSError(
                domain: "Studio98Broker",
                code: -2,
                userInfo: [NSLocalizedDescriptionKey: msg]
            )))
        }
    }

    func stopBroker() {
        stateLock.lock()
        generation &+= 1
        let active = process
        process = nil
        _launchURL = nil
        _apiBaseURL = nil
        stateLock.unlock()

        guard let proc = active, proc.isRunning else { return }
        proc.terminate()
    }

    var isRunning: Bool {
        stateLock.lock()
        defer { stateLock.unlock() }
        return process?.isRunning ?? false
    }

    private static func redactDiagnosticText(_ raw: String, maxLength: Int = 240) -> String {
        var text = raw.replacingOccurrences(of: #"#[^\s"'<>]+"#, with: "#[redacted]", options: .regularExpression)
        text = text.replacingOccurrences(
            of: #"(?i)(token|authorization|bearer|password|secret)\s*[:=]\s*[^\s,;]+"#,
            with: "$1=[redacted]",
            options: .regularExpression
        )
        let homeDir = FileManager.default.homeDirectoryForCurrentUser.path
        if !homeDir.isEmpty {
            text = text.replacingOccurrences(of: homeDir, with: "~")
        }
        text = text.replacingOccurrences(of: #"/Users/[^/\s]+"#, with: "~", options: .regularExpression)
        text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.count > maxLength {
            let end = text.index(text.startIndex, offsetBy: maxLength)
            text = String(text[..<end]) + "…"
        }
        return text
    }

    func runDiagnostics() -> DiagnosticReport {
        let fm = FileManager.default
        let home = StudioConfig.configDirectory
        let homeExists = fm.fileExists(atPath: home.path)
        let hostsExists = fm.fileExists(atPath: StudioConfig.hostsFileURL.path)
        let localReady = fm.fileExists(atPath: home.appendingPathComponent("runtime/local.ready").path)

        let candidatePythons: [(String, String)] = [
            ("bundled", StudioConfig.resources.appendingPathComponent("controller-python/bin/python3.12").path),
            ("bundled", StudioConfig.resources.appendingPathComponent("controller-python/bin/python3").path),
            ("runtime", home.appendingPathComponent("runtime/native/bin/python").path),
            ("venv", StudioConfig.resources.appendingPathComponent(".venv/bin/python").path),
            ("homebrew", "/opt/homebrew/bin/python3"),
            ("clt", "/Library/Developer/CommandLineTools/usr/bin/python3")
        ]
        let foundPython = candidatePythons.first(where: { fm.isExecutableFile(atPath: $0.1) })
        let pythonSource = foundPython?.0 ?? "missing"
        let safeError = lastError.map { Self.redactDiagnosticText($0) }

        var notes: [String] = []
        if foundPython == nil {
            notes.append("Bundled controller Python runtime was not found inside application resources.")
        }
        if !isRunning {
            notes.append("Local loopback controller is not running. Click Retry Connection to restart it.")
        }
        if let err = safeError, !err.isEmpty {
            notes.append("Last controller error: \(err)")
        }
        if notes.isEmpty {
            notes.append("Local Studio 98 controller is healthy and listening on 127.0.0.1.")
        }

        return DiagnosticReport(
            timestamp: ISO8601DateFormatter().string(from: Date()),
            appVersion: StudioConfig.releaseVersion,
            buildId: StudioConfig.buildIdentifier,
            studioHomeConfigured: homeExists,
            hostsRegistryExists: hostsExists,
            controllerPythonAvailable: foundPython != nil,
            controllerPythonSource: pythonSource,
            localRuntimeReady: localReady,
            brokerRunning: isRunning,
            launchURLReady: launchURL != nil,
            lastError: safeError,
            notes: notes
        )
    }

    private func resetAndIncrementGeneration() -> UInt64 {
        stopBroker()
        stateLock.lock()
        defer { stateLock.unlock() }
        generation &+= 1
        _lastError = nil
        return generation
    }

    private func isCurrentGeneration(_ gen: UInt64) -> Bool {
        stateLock.lock()
        defer { stateLock.unlock() }
        return generation == gen
    }

    private func storeProcess(_ proc: Process, ifGeneration gen: UInt64) {
        stateLock.lock()
        let valid = (generation == gen)
        if valid { process = proc }
        stateLock.unlock()
        if !valid && proc.isRunning {
            proc.terminate()
        }
    }

    private func recordLaunchURL(_ url: URL, ifGeneration gen: UInt64) {
        stateLock.lock()
        defer { stateLock.unlock() }
        guard generation == gen else { return }
        _launchURL = url
        if var comps = URLComponents(url: url, resolvingAgainstBaseURL: false) {
            comps.path = ""
            comps.query = nil
            comps.fragment = nil
            _apiBaseURL = comps.url
        }
    }

    private func setLastError(_ msg: String, ifGeneration gen: UInt64) {
        stateLock.lock()
        defer { stateLock.unlock() }
        guard generation == gen else { return }
        _lastError = msg
    }
}
