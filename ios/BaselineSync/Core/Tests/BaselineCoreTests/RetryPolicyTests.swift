import XCTest
@testable import BaselineCore

final class RetryPolicyTests: XCTestCase {
    func testExponentialGrowthWithoutJitter() {
        let p = RetryPolicy(jitter: { 0 })
        XCTAssertEqual(p.delay(forAttempt: 0), 30)
        XCTAssertEqual(p.delay(forAttempt: 1), 60)
        XCTAssertEqual(p.delay(forAttempt: 2), 120)
        XCTAssertEqual(p.delay(forAttempt: 6), 1920)
    }

    func testCappedAtOneHour() {
        let p = RetryPolicy(jitter: { 0 })
        XCTAssertEqual(p.delay(forAttempt: 7), 3600)
        XCTAssertEqual(p.delay(forAttempt: 1000), 3600)
        XCTAssertEqual(p.delay(forAttempt: -5), 30)
    }

    func testJitterOnlyShortensAndStaysInRange() {
        let full = RetryPolicy(jitter: { 1 })
        XCTAssertEqual(full.delay(forAttempt: 0), 24, accuracy: 0.0001)
        XCTAssertEqual(full.delay(forAttempt: 20), 2880, accuracy: 0.0001)
        let wild = RetryPolicy(jitter: { 7 })  // clamped to 1
        XCTAssertEqual(wild.delay(forAttempt: 0), 24, accuracy: 0.0001)
        for attempt in 0..<30 {
            let d = RetryPolicy().delay(forAttempt: attempt)
            XCTAssertGreaterThan(d, 0)
            XCTAssertLessThanOrEqual(d, 3600)
        }
    }
}
