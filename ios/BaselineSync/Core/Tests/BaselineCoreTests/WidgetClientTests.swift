import XCTest
@testable import BaselineCore
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

final class FakeWidgetTransport: WidgetTransport {
    var requests: [URLRequest] = []
    var reply: (URLRequest) throws -> (Data, HTTPURLResponse)

    init(reply: @escaping (URLRequest) throws -> (Data, HTTPURLResponse)) {
        self.reply = reply
    }

    static func status(_ code: Int, _ body: Data = Data(), url: URL? = nil) -> FakeWidgetTransport {
        FakeWidgetTransport { req in
            (body, HTTPURLResponse(url: url ?? req.url!, statusCode: code, httpVersion: "HTTP/1.1", headerFields: nil)!)
        }
    }

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        requests.append(request)
        return try reply(request)
    }
}

final class WidgetConfigTests: XCTestCase {
    func testReusesServerConfigRules() throws {
        let c = try WidgetConfig.validate(urlString: " https://mac.tail1234.ts.net/ ", token: " w-tok ")
        XCTAssertEqual(c.token, "w-tok")
        XCTAssertEqual(c.summaryURL.absoluteString, "https://mac.tail1234.ts.net/widget/summary")
        XCTAssertEqual(try WidgetConfig.validate(urlString: "https://h.example:8443/base//", token: "t")
            .summaryURL.absoluteString, "https://h.example:8443/base/widget/summary")
        XCTAssertNoThrow(try WidgetConfig.validate(urlString: "http://localhost:8000", token: "t"))
        XCTAssertThrowsError(try WidgetConfig.validate(urlString: "http://example.com", token: "t")) {
            XCTAssertEqual($0 as? ServerConfigError, .insecureScheme)
        }
        XCTAssertThrowsError(try WidgetConfig.validate(urlString: "https://u:p@h.example", token: "t")) {
            XCTAssertEqual($0 as? ServerConfigError, .invalidURL)
        }
        XCTAssertThrowsError(try WidgetConfig.validate(urlString: "https://h.example", token: " ")) {
            XCTAssertEqual($0 as? ServerConfigError, .emptyToken)
        }
        XCTAssertThrowsError(try WidgetConfig.validate(urlString: "https://h.example", token: "a\r\nX: 1")) {
            XCTAssertEqual($0 as? ServerConfigError, .invalidToken)
        }
    }

    func testPwaURLAndDeepLinks() throws {
        let c = try WidgetConfig.validate(urlString: "https://h.example/app/", token: "t")
        XCTAssertEqual(c.pwaURL(.heute).absoluteString, "https://h.example/app/#heute")
        XCTAssertEqual(try WidgetConfig.validate(urlString: "https://h.example", token: "t")
            .pwaURL(.plaene).absoluteString, "https://h.example/#plaene")
        XCTAssertEqual(WidgetConfig.pwaURL(base: URL(string: "https://h.example/app//")!, view: .plaene)
            .absoluteString, "https://h.example/app/#plaene")
        XCTAssertEqual(WidgetConfig.pwaURL(base: URL(string: "https://h.example:8443")!, view: .heute)
            .absoluteString, "https://h.example:8443/#heute")
        let server = try ServerConfig.validate(urlString: "https://mac.tail1234.ts.net/", token: "ingest")
        XCTAssertEqual(WidgetConfig.pwaURL(base: server.baseURL, view: .heute).absoluteString,
                       "https://mac.tail1234.ts.net/#heute")
        XCTAssertEqual(WidgetConfig.deepLink(.plaene).absoluteString, "baseline://open?view=plaene")
        for v in WidgetView.allCases {
            XCTAssertEqual(WidgetConfig.view(fromDeepLink: WidgetConfig.deepLink(v)), v)
        }
        for s in ["baseline://open?view=daten", "https://open?view=heute", "baseline://other?view=heute", "baseline://open"] {
            XCTAssertNil(WidgetConfig.view(fromDeepLink: URL(string: s)!), s)
        }
    }
}

final class WidgetClientTests: XCTestCase {
    let config = try! WidgetConfig.validate(urlString: "https://h.example", token: "w-tok")

    func testRequestShape() {
        let r = WidgetClient.makeRequest(config: config)
        XCTAssertEqual(r.httpMethod, "GET")
        XCTAssertEqual(r.url?.absoluteString, "https://h.example/widget/summary")
        XCTAssertEqual(r.value(forHTTPHeaderField: "Authorization"), "Bearer w-tok")
        XCTAssertEqual(r.value(forHTTPHeaderField: "Accept"), "application/json")
        XCTAssertEqual(r.timeoutInterval, 10)
        XCTAssertEqual(r.cachePolicy, .reloadIgnoringLocalCacheData)
        XCTAssertNil(r.httpBody)
    }

    func testFetchDecodesFixture() async throws {
        let body = try Data(contentsOf: fixtureURL("widget_summary_v1.json"))
        let t = FakeWidgetTransport.status(200, body)
        let s = try await WidgetClient(transport: t).fetch(config: config)
        XCTAssertEqual(s.readiness, 26)
        XCTAssertEqual(t.requests.count, 1)
        XCTAssertEqual(t.requests.first?.value(forHTTPHeaderField: "Authorization"), "Bearer w-tok")
    }

    func testStatusMapping() async {
        let cases: [(Int, WidgetFetchError)] = [
            (401, .unauthorized), (403, .unauthorized), (503, .notConfigured), (500, .server(statusCode: 500)),
            (404, .server(statusCode: 404)), (302, .redirected(statusCode: 302)), (204, .server(statusCode: 204)),
        ]
        for (code, expected) in cases {
            await assertFetchError(FakeWidgetTransport.status(code), expected, "\(code)")
        }
    }

    func testNetworkErrorAndBadBodies() async throws {
        await assertFetchError(FakeWidgetTransport { _ in throw URLError(.timedOut) }, .network)
        await assertFetchError(FakeWidgetTransport.status(200, Data("<html>".utf8)), .invalidResponse)
        var obj = try XCTUnwrap(try JSONSerialization.jsonObject(
            with: Data(contentsOf: fixtureURL("widget_summary_v1.json"))) as? [String: Any])
        obj["schema_version"] = 2
        await assertFetchError(
            FakeWidgetTransport.status(200, try JSONSerialization.data(withJSONObject: obj)), .unsupportedSchema(2))
    }

    func testResponseFromOtherHostIsRejected() async throws {
        let body = try Data(contentsOf: fixtureURL("widget_summary_v1.json"))
        await assertFetchError(
            FakeWidgetTransport.status(200, body, url: URL(string: "https://evil.example/widget/summary")!),
            .redirected(statusCode: 200))
        await assertFetchError(
            FakeWidgetTransport.status(200, body, url: URL(string: "http://h.example/widget/summary")!),
            .redirected(statusCode: 200))
    }

    private func assertFetchError(
        _ transport: FakeWidgetTransport, _ expected: WidgetFetchError, _ msg: String = "",
        file: StaticString = #filePath, line: UInt = #line
    ) async {
        do {
            _ = try await WidgetClient(transport: transport).fetch(config: config)
            XCTFail("expected \(expected) \(msg)", file: file, line: line)
        } catch {
            XCTAssertEqual(error as? WidgetFetchError, expected, msg, file: file, line: line)
        }
    }
}
