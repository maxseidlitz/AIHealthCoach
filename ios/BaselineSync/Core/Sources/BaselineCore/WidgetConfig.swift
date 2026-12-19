import Foundation

/// PWA screens a widget can open (hash routes of the web app).
public enum WidgetView: String, Equatable, CaseIterable {
    case heute
    case plaene
}

/// Server URL + widget token (separate from the ingest token, ADR 0009). Never log or print this value.
/// URL and token rules are those of `ServerConfig` (https, http only for localhost, header-safe token).
public struct WidgetConfig: Equatable {
    public let baseURL: URL
    public let token: String

    public static let summaryPath = "widget/summary"
    public static let deepLinkScheme = "baseline"
    public static let deepLinkHost = "open"

    public static func validate(urlString: String, token: String) throws -> WidgetConfig {
        let server = try ServerConfig.validate(urlString: urlString, token: token)
        return WidgetConfig(baseURL: server.baseURL, token: server.token)
    }

    /// `<base>/widget/summary`, tolerant of a trailing slash on the base.
    public var summaryURL: URL {
        var comps = URLComponents(url: baseURL, resolvingAgainstBaseURL: false)!
        comps.path = Self.trimmedPath(comps.path) + "/" + Self.summaryPath
        return comps.url!
    }

    /// `<base>/#heute` bzw. `<base>/#plaene` (opened in Safari when a widget is tapped).
    public func pwaURL(_ view: WidgetView) -> URL {
        Self.pwaURL(base: baseURL, view: view)
    }

    /// Same as `pwaURL(_:)` for an already validated server base URL (no token needed: the app opens
    /// the PWA from the saved server URL, the token never leaves the app).
    public static func pwaURL(base: URL, view: WidgetView) -> URL {
        var comps = URLComponents(url: base, resolvingAgainstBaseURL: false)!
        comps.path = trimmedPath(comps.path) + "/"
        comps.query = nil
        comps.fragment = view.rawValue
        return comps.url!
    }

    /// Widget tap target `baseline://open?view=<view>`.
    public static func deepLink(_ view: WidgetView) -> URL {
        var comps = URLComponents()
        comps.scheme = deepLinkScheme
        comps.host = deepLinkHost
        comps.queryItems = [URLQueryItem(name: "view", value: view.rawValue)]
        return comps.url!
    }

    /// Parses `baseline://open?view=heute|plaene`; anything else -> `nil`.
    public static func view(fromDeepLink url: URL) -> WidgetView? {
        guard let comps = URLComponents(url: url, resolvingAgainstBaseURL: false),
              comps.scheme?.lowercased() == deepLinkScheme, comps.host?.lowercased() == deepLinkHost,
              let value = comps.queryItems?.first(where: { $0.name == "view" })?.value
        else { return nil }
        return WidgetView(rawValue: value)
    }

    private static func trimmedPath(_ path: String) -> String {
        var p = path
        while p.hasSuffix("/") { p.removeLast() }
        return p
    }
}
