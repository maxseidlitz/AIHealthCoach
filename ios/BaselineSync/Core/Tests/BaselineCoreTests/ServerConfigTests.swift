import XCTest
@testable import BaselineCore

final class ServerConfigTests: XCTestCase {
    func testAcceptsHttpsAndTrims() throws {
        let c = try ServerConfig.validate(urlString: "  https://mac.tail1234.ts.net \n", token: " tok-123 ")
        XCTAssertEqual(c.token, "tok-123")
        XCTAssertEqual(c.ingestURL.absoluteString, "https://mac.tail1234.ts.net/ingest/ios")
    }

    func testIngestURLHandlesPathsAndPorts() throws {
        XCTAssertEqual(try ServerConfig.validate(urlString: "https://h.example:8443/", token: "t").ingestURL.absoluteString,
                       "https://h.example:8443/ingest/ios")
        XCTAssertEqual(try ServerConfig.validate(urlString: "https://h.example/base//", token: "t").ingestURL.absoluteString,
                       "https://h.example/base/ingest/ios")
    }

    func testHttpOnlyForLocalhost() throws {
        XCTAssertNoThrow(try ServerConfig.validate(urlString: "http://localhost:8000", token: "t"))
        XCTAssertNoThrow(try ServerConfig.validate(urlString: "http://127.0.0.1:8000", token: "t"))
        XCTAssertThrowsError(try ServerConfig.validate(urlString: "http://example.com", token: "t")) {
            XCTAssertEqual($0 as? ServerConfigError, .insecureScheme)
        }
        XCTAssertThrowsError(try ServerConfig.validate(urlString: "http://localhost.evil.com", token: "t"))
    }

    func testRejectsBadURLs() {
        for s in ["", "mac.local", "ftp://h.example", "https://", "https://u:p@h.example", "https://h.example?x=1", "javascript:alert(1)"] {
            XCTAssertThrowsError(try ServerConfig.validate(urlString: s, token: "t"), s) {
                XCTAssertEqual($0 as? ServerConfigError, .invalidURL, s)
            }
        }
    }

    func testRejectsBadTokens() {
        XCTAssertThrowsError(try ServerConfig.validate(urlString: "https://h.example", token: "  ")) {
            XCTAssertEqual($0 as? ServerConfigError, .emptyToken)
        }
        for t in ["a b", "a\r\nX-Evil: 1", "tökén"] {
            XCTAssertThrowsError(try ServerConfig.validate(urlString: "https://h.example", token: t)) {
                XCTAssertEqual($0 as? ServerConfigError, .invalidToken)
            }
        }
    }
}
