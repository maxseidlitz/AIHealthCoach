import XCTest
@testable import BaselineCore

final class SleepAggregatorTests: XCTestCase {
    private func seg(_ id: String, _ a: String, _ b: String, _ stage: SleepStage) -> SleepSegment {
        SleepSegment(uuid: id, start: date(a), end: date(b), stage: stage)
    }

    func testAggregatesOneNight() {
        let segs = [
            seg("c1", "2026-12-03T23:00:00Z", "2026-12-04T01:00:00Z", .core),     // 120
            seg("d1", "2026-12-04T01:00:00Z", "2026-12-04T02:00:00Z", .deep),     // 60
            seg("a1", "2026-12-04T02:00:00Z", "2026-12-04T02:10:00Z", .awake),    // 10
            seg("r1", "2026-12-04T02:10:00Z", "2026-12-04T03:10:00Z", .rem),      // 60
            seg("u1", "2026-12-04T03:10:00Z", "2026-12-04T03:40:00Z", .asleepUnspecified), // 30
        ]
        let out = SleepAggregator.aggregate(segs.shuffled())
        XCTAssertEqual(out.count, 1)
        let s = out[0]
        XCTAssertEqual(s.uuid, "sleep-\(Int(date("2026-12-03T23:00:00Z").timeIntervalSince1970))")
        XCTAssertEqual(s.start, date("2026-12-03T23:00:00Z"))
        XCTAssertEqual(s.end, date("2026-12-04T03:40:00Z"))
        XCTAssertEqual([s.coreMin, s.deepMin, s.remMin, s.awakeMin], [120, 60, 60, 10])
        XCTAssertEqual(s.asleepMin, 270)
    }

    func testGapLargerThanSixtyMinutesSplitsSessions() {
        let segs = [
            seg("n1", "2026-12-03T23:00:00Z", "2026-12-04T05:00:00Z", .core),
            seg("n2", "2026-12-04T06:00:00Z", "2026-12-04T06:30:00Z", .core),   // gap exactly 60 min -> same
            seg("nap", "2026-12-04T13:00:00Z", "2026-12-04T13:40:00Z", .core),  // gap 6.5 h -> new
        ]
        let out = SleepAggregator.aggregate(segs)
        XCTAssertEqual(out.count, 2)
        XCTAssertEqual(out[0].asleepMin, 360 + 30)
        XCTAssertEqual(out[1].asleepMin, 40)
        let split = SleepAggregator.aggregate(segs, maxGap: 30 * 60)
        XCTAssertEqual(split.count, 3)
    }

    func testInBedIgnoredAndOverlapsNotDoubleCounted() {
        let segs = [
            seg("b", "2026-12-03T22:00:00Z", "2026-12-04T07:00:00Z", .inBed),
            seg("x", "2026-12-03T23:00:00Z", "2026-12-04T00:00:00Z", .core),
            seg("y", "2026-12-03T23:30:00Z", "2026-12-04T00:30:00Z", .core),   // overlaps x by 30 min
        ]
        let out = SleepAggregator.aggregate(segs)
        XCTAssertEqual(out.count, 1)
        XCTAssertEqual(out[0].coreMin, 90)
        XCTAssertEqual(out[0].asleepMin, 90)
        XCTAssertEqual(out[0].start, date("2026-12-03T23:00:00Z"))
    }

    func testSessionsWithoutSleepAreDroppedAndInputMayBeEmpty() {
        XCTAssertTrue(SleepAggregator.aggregate([]).isEmpty)
        let onlyAwake = [seg("a", "2026-12-04T01:00:00Z", "2026-12-04T01:10:00Z", .awake),
                         seg("i", "2026-12-04T00:00:00Z", "2026-12-04T09:00:00Z", .inBed)]
        XCTAssertTrue(SleepAggregator.aggregate(onlyAwake).isEmpty)
    }

    func testIdIsStableWhenLaterSegmentsAreAdded() {
        let base = [seg("a", "2026-12-03T23:00:00Z", "2026-12-04T01:00:00Z", .core)]
        let more = base + [seg("b", "2026-12-04T01:00:00Z", "2026-12-04T05:00:00Z", .deep)]
        XCTAssertEqual(SleepAggregator.aggregate(base).first?.uuid, SleepAggregator.aggregate(more).first?.uuid)
        XCTAssertEqual(SleepAggregator.sessionID(start: date("2026-12-03T23:00:00Z")), "sleep-1796338800")
    }

    func testSessionsNeverExceed24Hours() {
        // 30 hours of back-to-back 1 h segments -> split, each session <= 24 h.
        var segs: [SleepSegment] = []
        let start = date("2026-12-01T00:00:00Z")
        for i in 0..<30 {
            let a = start.addingTimeInterval(Double(i) * 3600), b = a.addingTimeInterval(3600)
            segs.append(SleepSegment(uuid: "s\(i)", start: a, end: b, stage: .core))
        }
        let out = SleepAggregator.aggregate(segs)
        XCTAssertEqual(out.count, 2)
        XCTAssertTrue(out.allSatisfy { $0.end.timeIntervalSince($0.start) <= 24 * 3600 })
        XCTAssertEqual(out.map(\.asleepMin).reduce(0, +), 30 * 60)
        // A single segment longer than 24 h is dropped.
        XCTAssertTrue(SleepAggregator.aggregate([seg("x", "2026-12-01T00:00:00Z", "2026-12-02T01:00:00Z", .core)]).isEmpty)
    }
}
