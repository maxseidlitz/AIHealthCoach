import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

public enum UploadResult: Equatable {
    case success
    /// Transient: network error (nil) or status 429 / 5xx / unexpected.
    case retry(statusCode: Int?)
    /// Retrying will not help: 400, 401, 403, 413, 422.
    case permanentFailure(statusCode: Int)

    public var failure: SyncFailure? {
        switch self {
        case .success: return nil
        case .retry(let code): return code == nil ? .network : .server
        case .permanentFailure(let code): return (code == 401 || code == 403) ? .unauthorized : .rejected
        }
    }
}

public protocol Uploader {
    func upload(_ payload: Payload, config: ServerConfig) async -> UploadResult
}

public final class URLSessionUploader: Uploader {
    private let session: URLSession
    private let timeout: TimeInterval

    public init(session: URLSession = .shared, timeout: TimeInterval = 30) {
        self.session = session
        self.timeout = timeout
    }

    public static func result(forStatusCode code: Int) -> UploadResult {
        switch code {
        case 200..<300: return .success
        case 400, 401, 403, 413, 422: return .permanentFailure(statusCode: code)
        default: return .retry(statusCode: code)
        }
    }

    public func upload(_ payload: Payload, config: ServerConfig) async -> UploadResult {
        let body: Data
        do {
            body = try PayloadCoding.encode(payload)
        } catch {
            return .permanentFailure(statusCode: 0)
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
