import Foundation

struct StudioConfig: Codable {
    var desktopPath = "~/Desktop"

    static let defaultConfig = StudioConfig()

    static var releaseVersion: String {
        (Bundle.main.infoDictionary?["StudioReleaseVersion"] as? String) ?? "1.0.0-beta.1"
    }

    static var buildIdentifier: String {
        (Bundle.main.infoDictionary?["CFBundleVersion"] as? String) ?? "98.19.dev"
    }

    static var configDirectory: URL {
        if let directory = ProcessInfo.processInfo.environment["STUDIO98_HOME"], !directory.isEmpty {
            return URL(fileURLWithPath: directory, isDirectory: true)
        }
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
        return base.appendingPathComponent("Studio98 Public", isDirectory: true)
    }

    static var resources: URL {
        Bundle.main.resourceURL ?? URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
    }

    static var configFileURL: URL { configDirectory.appendingPathComponent("config.json") }
    static var hostsFileURL: URL { configDirectory.appendingPathComponent("hosts.json") }

    static func loadOrCreate() -> StudioConfig {
        guard let data = try? Data(contentsOf: configFileURL),
              let raw = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return defaultConfig
        }
        var cfg = defaultConfig
        if let desktop = raw["desktopPath"] as? String, !desktop.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            cfg.desktopPath = desktop
        }
        return cfg
    }

    func save() throws {
        try FileManager.default.createDirectory(
            at: Self.configDirectory,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
        try JSONEncoder().encode(self).write(to: Self.configFileURL, options: .atomic)
    }

    func expandedPath(_ path: String) -> String {
        (path as NSString).expandingTildeInPath
    }
}
