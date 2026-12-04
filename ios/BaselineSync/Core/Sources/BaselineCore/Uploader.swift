import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

public enum UploadResult: Equatable {
    case success
    /// Transient: network error (nil) or status 429 / 5xx / unexpected.
    case retry(statusCode: Int?)
    /// Retrying will not help: 400, 401, 403, 413, 422 and redirects (never followed).
    case permanentFailure(statusCode: Int)
    /// The payload could not be encoded locally (e.g. a non-finite number). No request was made.
    case localError

    public var failure: SyncFailure? {
        switch self {
        case .success: return nil
        case .retry(let code): return code == nil ? .network : .server
        case .permanentFailure(let code): return (code == 401 || code == 403) ? .unauthorized : .rejected
        case .localError: return .internalError
        }
    }
}

public protocol Uploader {
    func upload(_ payload: Payload, config: ServerConfig) async -> UploadResult
}

/// Refuses every redirect: the 3xx response is returned as is (and mapped to permanentFailure), so the
/// bearer token is never sent to another location.
final class RedirectBlocker: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }
}

public final class URLSessionUploader: Uploader {
    private let session: URLSession
    private let timeout: TimeInterval

    /// Ephemeral configuration (no cookies, no cache, no credential storage) unless a test configuration is given.
    public init(configuration: URLSessionConfiguration = .ephemeral, timeout: TimeInterval = 30) {
        configuration.httpCookieStorage = nil
        configuration.urlCache = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        self.session = URLSession(configuration: configuration, delegate: RedirectBlocker(), delegateQueue: nil)
        self.timeout = timeout
    }

    public static func result(forStatusCode code: Int) -> UploadResult {
        switch code {
        case 200..<300: return .success
        case 300..<400, 400, 401, 403, 413, 422: return .permanentFailure(statusCode: code)
        default: return .retry(statusCode: code)
        }
    }

    public func upload(_ payload: Payload, config: ServerConfig) async -> UploadResult {
        let body: Data
        do {
            body = try PayloadCoding.encode(payload)
        } catch {
            return .localError
        }
        var request = URLRequest(url: config.ingestURL, timeoutInterval: timeout)
        request.httpMethod = "POST"
        request.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = body
        do {
            let (_, response) = try await session.data(for: request)
            guard let http = response as? HTTPURLResponse else { return .retry(statusCode: nil) }
            return Self.result(forStatusCode: http.statusCode)
        } catch {
            return .retry(statusCode: nil)
        }
    }
}
