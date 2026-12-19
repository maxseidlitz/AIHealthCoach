import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Why a summary could not be fetched. Never carries health values, URLs or tokens.
public enum WidgetFetchError: Error, Equatable {
    /// No connection, timeout, or a non-HTTP response.
    case network
    /// 401 / 403: widget token wrong or missing.
    case unauthorized
    /// 503: `WIDGET_TOKEN` not set on the server.
    case notConfigured
    /// Redirects are never followed (the bearer token must not go elsewhere).
    case redirected(statusCode: Int)
    case server(statusCode: Int)
    case invalidResponse
    case unsupportedSchema(Int)
}

/// Sends one request. Injected so tests never touch the network.
public protocol WidgetTransport {
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse)
}

public struct WidgetTransportError: Error, Equatable {
    public init() {}
}

/// URLSession transport: ephemeral (no cookies, cache or credential storage), redirects refused.
public final class URLSessionWidgetTransport: WidgetTransport {
    private let session: URLSession

    public init(configuration: URLSessionConfiguration = .ephemeral) {
        configuration.httpCookieStorage = nil
        configuration.urlCache = nil
        configuration.urlCredentialStorage = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        self.session = URLSession(configuration: configuration, delegate: RedirectBlocker(), delegateQueue: nil)
    }

    public func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw WidgetTransportError() }
        return (data, http)
    }
}

public final class WidgetClient {
    public static let timeout: TimeInterval = 10

    private let transport: WidgetTransport

    public init(transport: WidgetTransport = URLSessionWidgetTransport()) {
        self.transport = transport
    }

    /// GET `<base>/widget/summary` with `Authorization: Bearer <token>`, 10 s timeout, no caching.
    public static func makeRequest(config: WidgetConfig) -> URLRequest {
        var request = URLRequest(
            url: config.summaryURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        request.httpMethod = "GET"
        request.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        return request
    }

    public static func error(forStatusCode code: Int) -> WidgetFetchError? {
        switch code {
        case 200: return nil
        case 300..<400: return .redirected(statusCode: code)
        case 401, 403: return .unauthorized
        case 503: return .notConfigured
        default: return .server(statusCode: code)
        }
    }

    public func fetch(config: WidgetConfig) async throws -> WidgetSummary {
        let request = Self.makeRequest(config: config)
        let data: Data
        let response: HTTPURLResponse
        do {
            (data, response) = try await transport.send(request)
        } catch {
            throw WidgetFetchError.network
        }
        if let err = Self.error(forStatusCode: response.statusCode) { throw err }
        // Defence in depth for transports that follow redirects: only accept the requested host.
        if let final = response.url, let requested = request.url,
           final.host?.lowercased() != requested.host?.lowercased()
            || final.scheme?.lowercased() != requested.scheme?.lowercased() || final.port != requested.port {
            throw WidgetFetchError.redirected(statusCode: response.statusCode)
        }
        do {
            return try WidgetCoding.decode(data)
        } catch WidgetDecodingError.unsupportedSchema(let v) {
            throw WidgetFetchError.unsupportedSchema(v)
        } catch {
            throw WidgetFetchError.invalidResponse
        }
    }
}
