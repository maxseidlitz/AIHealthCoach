import XCTest
@testable import BaselineCore
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

final class MockURLProtocol: URLProtocol {
    struct Captured { var request: URLRequest; var body: Data }
    static let lock = NSLock()
    static var handler: ((URLRequest) -> (Int, Data)?)?   // nil -> network error
    static var captured: [Captured] = []

    static func reset(_ h: @escaping (URLRequest) -> (Int, Data)?) {
        lock.lock(); defer { lock.unlock() }
        handler = h
        captured = []
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        var body = request.httpBody ?? Data()
        if body.isEmpty, let stream = request.httpBodyStream {
            stream.open()
            var buf = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable {
                let n = stream.read(&buf, maxLength: buf.count)
                if n <= 0 { break }
                body.append(buf, count: n)
            }
            stream.close()
        }
        Self.lock.lock()
        Self.captured.append(Captured(request: request, body: body))
        let h = Self.handler
        Self.lock.unlock()
        if let (code, data) = h?(request) {
            let resp = HTTPURLResponse(url: request.url!, statusCode: code, httpVersion: "HTTP/1.1", headerFields: nil)!
            client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        } else {
            client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
        }
    }

    override func stopLoading() {}
}

final class UploaderTests: XCTestCase {
    private func makeUploader() -> URLSessionUploader {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [MockURLProtocol.self]
        return URLSessionUploader(configuration: cfg, timeout: 5)
    }

    private let config = try! ServerConfig.validate(urlString: "https://baseline.example", token: "secret-token")

    func testSuccessSendsBearerJSONToIngestURL() async throws {
        MockURLProtocol.reset { _ in (202, Data(#"{"status":"accepted","id":1}"#.utf8)) }
        let payload = Payload(device: "iPhone15,2", samples: [sample(1)], deleted: ["gone"])
        let result = await makeUploader().upload(payload, config: config)
        XCTAssertEqual(result, .success)
        let cap = try XCTUnwrap(MockURLProtocol.captured.first)
        XCTAssertEqual(cap.request.httpMethod, "POST")
        XCTAssertEqual(cap.request.url?.absoluteString, "https://baseline.example/ingest/ios")
        XCTAssertEqual(cap.request.value(forHTTPHeaderField: "Authorization"), "Bearer secret-token")
        XCTAssertEqual(cap.request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        XCTAssertEqual(cap.body, try PayloadCoding.encode(payload))
        XCTAssertEqual(try PayloadCoding.makeDecoder().decode(Payload.self, from: cap.body), payload)
    }

    func testStatusCodeMapping() async {
        let uploader = makeUploader()
        let expectations: [(Int, UploadResult)] = [
            (200, .success), (202, .success),
            (400, .permanentFailure(statusCode: 400)), (401, .permanentFailure(statusCode: 401)),
            (403, .permanentFailure(statusCode: 403)), (413, .permanentFailure(statusCode: 413)),
            (422, .permanentFailure(statusCode: 422)), (302, .permanentFailure(statusCode: 302)),
            (429, .retry(statusCode: 429)), (500, .retry(statusCode: 500)),
            (503, .retry(statusCode: 503)), (404, .retry(statusCode: 404)),
        ]
        for (code, expected) in expectations {
            MockURLProtocol.reset { _ in (code, Data()) }
            let r = await uploader.upload(Payload(samples: [sample(1)]), config: config)
            XCTAssertEqual(r, expected, "status \(code)")
        }
    }

    func testNetworkErrorIsRetry() async {
        MockURLProtocol.reset { _ in nil }
        let r = await makeUploader().upload(Payload(samples: [sample(1)]), config: config)
        XCTAssertEqual(r, .retry(statusCode: nil))
        XCTAssertEqual(r.failure, .network)
    }

    func testNonEncodablePayloadIsLocalErrorWithoutRequest() async {
        MockURLProtocol.reset { _ in (202, Data()) }
        var bad = sample(1)
        bad.value = .nan
        let r = await makeUploader().upload(Payload(samples: [bad]), config: config)
        XCTAssertEqual(r, .localError)
        XCTAssertEqual(r.failure, .internalError)
        XCTAssertTrue(MockURLProtocol.captured.isEmpty)
    }

    func testRedirectIsNotFollowed() async {
        MockURLProtocol.reset { _ in (302, Data()) }
        let r = await makeUploader().upload(Payload(samples: [sample(1)]), config: config)
        XCTAssertEqual(r, .permanentFailure(statusCode: 302))
        XCTAssertEqual(MockURLProtocol.captured.count, 1)
    }

    func testFailureCategories() {
        XCTAssertNil(UploadResult.success.failure)
        XCTAssertEqual(UploadResult.permanentFailure(statusCode: 401).failure, .unauthorized)
        XCTAssertEqual(UploadResult.permanentFailure(statusCode: 403).failure, .unauthorized)
        XCTAssertEqual(UploadResult.permanentFailure(statusCode: 422).failure, .rejected)
        XCTAssertEqual(UploadResult.retry(statusCode: 503).failure, .server)
    }
}
