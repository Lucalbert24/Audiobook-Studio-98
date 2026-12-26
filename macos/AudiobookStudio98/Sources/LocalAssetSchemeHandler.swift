import Foundation
import WebKit

/// Serves the bundled local frontend (`Contents/Resources/ui/`) over a custom
/// same-origin scheme (`studio98-app://local/...`) inside WKWebView.
///
/// Why this is required:
/// Apple WebKit blocks ES modules (`<script type="module">`) loaded via `file://`
/// due to null-origin CORS restrictions, so `studio98-app://` renders the immediate
/// startup splash and truthful controller error diagnostics without any blank flash.
final class LocalAssetSchemeHandler: NSObject, WKURLSchemeHandler {
    static let scheme = "studio98-app"
    private let uiRootURL: URL

    init(uiRootPath: String) {
        self.uiRootURL = URL(fileURLWithPath: uiRootPath, isDirectory: true).standardizedFileURL
    }

    func webView(_ webView: WKWebView, start urlSchemeTask: WKURLSchemeTask) {
        guard let reqURL = urlSchemeTask.request.url else {
            urlSchemeTask.didFailWithError(NSError(domain: "Studio98Scheme", code: 400))
            return
        }

        var relPath = reqURL.path
        if relPath.isEmpty || relPath == "/" {
            relPath = "index.html"
        } else if relPath.hasPrefix("/") {
            relPath.removeFirst()
        }

        let candidate = uiRootURL.appendingPathComponent(relPath).standardizedFileURL
        guard candidate.resolvingSymlinksInPath().path.hasPrefix(uiRootURL.resolvingSymlinksInPath().path + "/"),
              FileManager.default.fileExists(atPath: candidate.path),
              let data = try? Data(contentsOf: candidate) else {
            let notFound = HTTPURLResponse(
                url: reqURL,
                statusCode: 404,
                httpVersion: "HTTP/1.1",
                headerFields: ["Content-Type": "text/plain; charset=utf-8"]
            )!
            urlSchemeTask.didReceive(notFound)
            urlSchemeTask.didReceive(Data("Not found: \(relPath)".utf8))
            urlSchemeTask.didFinish()
            return
        }

        let mime = mimeType(for: candidate.pathExtension.lowercased())
        let totalSize = data.count
        var statusCode = 200
        var payload = data
        var headers: [String: String] = [
            "Content-Type": mime,
            "Accept-Ranges": "bytes",
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
            "X-Studio98-Build": StudioConfig.buildIdentifier,
            "Access-Control-Allow-Origin": "\(Self.scheme)://local"
        ]

        if totalSize > 0,
           let rangeHeader = urlSchemeTask.request.value(forHTTPHeaderField: "Range"),
           rangeHeader.hasPrefix("bytes=") {
            let spec = String(rangeHeader.dropFirst("bytes=".count))
            let parts = spec.split(separator: "-", maxSplits: 1, omittingEmptySubsequences: false)
            if parts.count == 2 {
                let startStr = String(parts[0])
                let endStr = String(parts[1])
                var start = 0
                var end = totalSize - 1
                var validRange = false
                if !startStr.isEmpty, let s = Int(startStr) {
                    start = s
                    if !endStr.isEmpty, let e = Int(endStr) {
                        end = min(totalSize - 1, e)
                    }
                    validRange = start >= 0 && start <= end && start < totalSize
                } else if !endStr.isEmpty, let suffix = Int(endStr), suffix > 0 {
                    start = max(0, totalSize - suffix)
                    validRange = start <= end
                }
                if validRange {
                    statusCode = 206
                    payload = data.subdata(in: start..<(end + 1))
                    headers["Content-Range"] = "bytes \(start)-\(end)/\(totalSize)"
                }
            }
        }

        headers["Content-Length"] = "\(payload.count)"
        let response = HTTPURLResponse(
            url: reqURL,
            statusCode: statusCode,
            httpVersion: "HTTP/1.1",
            headerFields: headers
        )!
        urlSchemeTask.didReceive(response)
        urlSchemeTask.didReceive(payload)
        urlSchemeTask.didFinish()
    }

    func webView(_ webView: WKWebView, stop urlSchemeTask: WKURLSchemeTask) {
        // Synchronous in-memory reads complete immediately; nothing to cancel.
    }

    private func mimeType(for ext: String) -> String {
        switch ext {
        case "html": return "text/html; charset=utf-8"
        case "js", "mjs": return "application/javascript; charset=utf-8"
        case "css": return "text/css; charset=utf-8"
        case "svg": return "image/svg+xml"
        case "png": return "image/png"
        case "webp": return "image/webp"
        case "jpg", "jpeg": return "image/jpeg"
        case "json": return "application/json; charset=utf-8"
        case "m4a", "mp4": return "audio/mp4"
        case "wav": return "audio/wav"
        default: return "application/octet-stream"
        }
    }

    static func appURL(queryItems: [URLQueryItem] = []) -> URL {
        var comps = URLComponents()
        comps.scheme = scheme
        comps.host = "local"
        comps.path = "/index.html"
        var allItems = queryItems
        if !allItems.contains(where: { $0.name == "build" }) {
            allItems.append(URLQueryItem(name: "build", value: StudioConfig.buildIdentifier))
        }
        comps.queryItems = allItems
        return comps.url!
    }
}
