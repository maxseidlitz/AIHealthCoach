import Foundation

public enum ServerConfigError: Error, Equatable {
    case invalidURL
    case insecureScheme
    case emptyToken
    case invalidToken
}

/// Validated server endpoint + bearer token. Never log or print this value.
public struct ServerConfig: Equatable {
    public let baseURL: URL
    public let token: String

    public static let ingestPath = "ingest/ios"

    private static let localHosts: Set<String> = ["localhost", "127.0.0.1"]

    /// https is required; plain http only for localhost / 127.0.0.1 (development).
    public static func validate(urlString: String, token: String) throws -> ServerConfig {
        let trimmed = urlString.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let comps = URLComponents(string: trimmed),
              let scheme = comps.scheme?.lowercased(),
              let host = comps.host?.lowercased(), !host.isEmpty,
              comps.user == nil, comps.password == nil,
              comps.query == nil, comps.fragment == nil,
              let url = comps.url
        else { throw ServerConfigError.invalidURL }
        switch scheme {
        case "https": break
        case "http": guard localHosts.contains(host) else { throw ServerConfigError.insecureScheme }
        default: throw ServerConfigError.invalidURL
        }
        let tok = token.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !tok.isEmpty else { throw ServerConfigError.emptyToken }
        // Reject anything that could break out of the Authorization header.
        guard tok.unicodeScalars.allSatisfy({ $0.value > 32 && $0.value < 127 }) else {
            throw ServerConfigError.invalidToken
        }
        return ServerConfig(baseURL: url, token: tok)
    }

    /// `<base>/ingest/ios`, tolerant of a trailing slash on the base.
    public var ingestURL: URL {
        var comps = URLComponents(url: baseURL, resolvingAgainstBaseURL: false)!
        var path = comps.path
        while path.hasSuffix("/") { path.removeLast() }
        comps.path = path + "/" + Self.ingestPath
        return comps.url!
    }
}
