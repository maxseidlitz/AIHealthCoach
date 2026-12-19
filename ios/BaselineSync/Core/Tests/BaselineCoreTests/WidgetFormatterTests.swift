import XCTest
@testable import BaselineCore

final class WidgetFormatterTests: XCTestCase {
    func testTierFromLabel() {
        XCTAssertEqual(WidgetFormatter.tier(for: "good"), .good)
        XCTAssertEqual(WidgetFormatter.tier(for: "limited"), .limited)
        XCTAssertEqual(WidgetFormatter.tier(for: "low"), .low)
        XCTAssertEqual(WidgetFormatter.tier(for: nil), .none)
        XCTAssertEqual(WidgetFormatter.tier(for: "great"), .none)
        XCTAssertEqual(WidgetFormatter.tier(of: widgetSample()), .low)
        XCTAssertEqual(ReadinessTier.low.title, "Wenig erholt")
    }

    func testHrvLowerIsWorse() {
        XCTAssertEqual(WidgetFormatter.hrvDelta(widgetSample()), WidgetDelta(text: "↓ 8", isWorse: true))
        XCTAssertEqual(WidgetFormatter.hrvDelta(widgetSample(hrv: 52)), WidgetDelta(text: "↑ 3", isWorse: false))
        XCTAssertNil(WidgetFormatter.hrvDelta(widgetSample(hrv: nil)))
    }

    func testRhrHigherIsWorse() {
        XCTAssertEqual(WidgetFormatter.rhrDelta(widgetSample()), WidgetDelta(text: "↑ 3", isWorse: true))
        XCTAssertEqual(WidgetFormatter.delta(value: 50, baseline: 55, higherIsWorse: true),
                       WidgetDelta(text: "↓ 5", isWorse: false))
    }

    func testDeltaRoundingAndEdgeCases() {
        XCTAssertEqual(WidgetFormatter.delta(value: 49.4, baseline: 49, higherIsWorse: false),
                       WidgetDelta(text: "± 0", isWorse: false))
        XCTAssertEqual(WidgetFormatter.delta(value: 41.4, baseline: 49.2, higherIsWorse: false)?.text, "↓ 8")
        XCTAssertNil(WidgetFormatter.delta(value: 41, baseline: nil, higherIsWorse: false))
        XCTAssertNil(WidgetFormatter.delta(value: .nan, baseline: 49, higherIsWorse: false))
    }

    func testHoursMinutes() {
        XCTAssertEqual(WidgetFormatter.hoursMinutes(6.2), "6:12")
        XCTAssertEqual(WidgetFormatter.hoursMinutes(7.25), "7:15")
        XCTAssertEqual(WidgetFormatter.hoursMinutes(8), "8:00")
        XCTAssertEqual(WidgetFormatter.hoursMinutes(0.05), "0:03")
        XCTAssertEqual(WidgetFormatter.hoursMinutes(6.999), "7:00")
        XCTAssertNil(WidgetFormatter.hoursMinutes(nil))
        XCTAssertNil(WidgetFormatter.hoursMinutes(-1))
        XCTAssertNil(WidgetFormatter.hoursMinutes(.infinity))
    }

    func testAsOfUsesBerlinTimeIncludingDST() {
        XCTAssertEqual(WidgetFormatter.asOf(date("2026-12-04T06:42:00Z")), "Stand 07:42")
        XCTAssertEqual(WidgetFormatter.asOf(date("2026-07-01T06:05:00Z")), "Stand 08:05")
        XCTAssertEqual(WidgetFormatter.asOf(date("2026-12-04T23:30:00Z")), "Stand 00:30")
    }

    func testLockScreenLine() {
        XCTAssertEqual(WidgetFormatter.lockScreenLine(widgetSample()), "HRV 41 · Schlaf 6:12")
        XCTAssertEqual(WidgetFormatter.lockScreenLine(widgetSample(hrv: 40.6, sleep: nil)), "HRV 41")
        XCTAssertEqual(WidgetFormatter.lockScreenLine(widgetSample(hrv: nil)), "Schlaf 6:12")
        XCTAssertNil(WidgetFormatter.lockScreenLine(widgetSample(hrv: nil, sleep: nil)))
    }

    func testIntegerAndPlanProgress() {
        XCTAssertEqual(WidgetFormatter.integer(57.5), "58")
        XCTAssertNil(WidgetFormatter.integer(nil))
        XCTAssertEqual(WidgetFormatter.planProgress(WidgetPlanProgress(done: 1, total: 2)), "1 von 2 erledigt")
        XCTAssertNil(WidgetFormatter.planProgress(WidgetPlanProgress(done: 0, total: 0)))
    }
}
