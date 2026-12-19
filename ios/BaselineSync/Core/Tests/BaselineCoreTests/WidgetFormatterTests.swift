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

    func testAsOfRelativeToNow() {
        let now = date("2026-12-04T14:00:00Z")  // 15:00 Berlin
        XCTAssertEqual(WidgetFormatter.asOf(fetchedAt: date("2026-12-04T06:42:00Z"), now: now), "Stand 07:42")
        XCTAssertEqual(WidgetFormatter.asOf(fetchedAt: date("2026-12-03T21:10:00Z"), now: now), "Stand gestern 22:10")
        XCTAssertEqual(WidgetFormatter.asOf(fetchedAt: date("2026-12-02T21:10:00Z"), now: now), "Stand 2.12. 22:10")
        // Berlin midnight, not UTC: 23:30Z on Dec 3 is already Dec 4 00:30 local.
        XCTAssertEqual(WidgetFormatter.asOf(fetchedAt: date("2026-12-03T23:30:00Z"), now: now), "Stand 00:30")
        // Just after local midnight, the evening before is "gestern".
        XCTAssertEqual(WidgetFormatter.asOf(fetchedAt: date("2026-12-03T22:50:00Z"),
                                            now: date("2026-12-03T23:05:00Z")), "Stand gestern 23:50")
        // Year boundary and DST (summer time, UTC+2).
        XCTAssertEqual(WidgetFormatter.asOf(fetchedAt: date("2026-12-31T20:00:00Z"),
                                            now: date("2027-01-01T08:00:00Z")), "Stand gestern 21:00")
        XCTAssertEqual(WidgetFormatter.asOf(fetchedAt: date("2026-06-28T06:05:00Z"),
                                            now: date("2026-07-01T10:00:00Z")), "Stand 28.6. 08:05")
    }

    func testLocalDay() {
        XCTAssertEqual(WidgetFormatter.localDay(date("2026-12-04T22:59:00Z")), "2026-12-04")
        XCTAssertEqual(WidgetFormatter.localDay(date("2026-12-04T23:00:00Z")), "2026-12-05")
        XCTAssertEqual(WidgetFormatter.localDay(date("2026-07-01T21:59:00Z")), "2026-07-01")
        XCTAssertEqual(WidgetFormatter.localDay(date("2026-07-01T22:00:00Z")), "2026-07-02")
    }

    func testUpcomingDropsPassedItems() {
        let items = [
            WidgetNextItem(time: "17:30", title: "Lauf", kind: .plan, type: "training"),
            WidgetNextItem(time: "18:15", title: "1 Min Atmung", kind: .healthCheck, type: "wellness"),
            WidgetNextItem(time: "22:30", title: "Bildschirm aus", kind: .plan, type: "wellness"),
        ]
        let titles = { (now: String, day: String) in
            WidgetFormatter.upcoming(items, summaryDate: day, now: date(now)).map(\.title)
        }
        // 16:00 Berlin: all ahead.
        XCTAssertEqual(titles("2026-12-04T15:00:00Z", "2026-12-04"), ["Lauf", "1 Min Atmung", "Bildschirm aus"])
        // 18:15:40 Berlin: an item at exactly the current minute is still ahead (inclusive, like the server).
        XCTAssertEqual(titles("2026-12-04T17:15:40Z", "2026-12-04"), ["1 Min Atmung", "Bildschirm aus"])
        // 18:16 Berlin.
        XCTAssertEqual(titles("2026-12-04T17:16:00Z", "2026-12-04"), ["Bildschirm aus"])
        // Next morning: yesterday's summary has nothing ahead.
        XCTAssertEqual(titles("2026-12-05T06:00:00Z", "2026-12-04"), [])
        // Device clock behind the server's day: keep everything.
        XCTAssertEqual(titles("2026-12-04T22:30:00Z", "2026-12-05"), ["Lauf", "1 Min Atmung", "Bildschirm aus"])
        // Summer time (UTC+2): 17:29 local keeps the 17:30 item.
        XCTAssertEqual(titles("2026-07-01T15:29:00Z", "2026-07-01"), ["Lauf", "1 Min Atmung", "Bildschirm aus"])
    }

    func testUpcomingKeepsUnparseableTimes() {
        let odd = WidgetNextItem(time: "abends", title: "X", kind: .plan, type: "wellness")
        XCTAssertEqual(WidgetFormatter.upcoming([odd], summaryDate: "2026-12-04",
                                                now: date("2026-12-04T22:00:00Z")), [odd])
        XCTAssertEqual(WidgetFormatter.minutesOfDay("00:00"), 0)
        XCTAssertEqual(WidgetFormatter.minutesOfDay("23:59"), 1439)
        for bad in ["24:00", "7:30", "07:60", "0730", "", "+1:30", "07:3a"] {
            XCTAssertNil(WidgetFormatter.minutesOfDay(bad), bad)
        }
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
