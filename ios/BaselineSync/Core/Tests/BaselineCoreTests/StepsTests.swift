import XCTest
@testable import BaselineCore

final class StepsTests: XCTestCase {
    final class FakeProvider: StepBucketProvider {
        var buckets: [StepBucket] = []
        var requested: [(Date, Date)] = []
        func hourlySums(from start: Date, to end: Date) async throws -> [StepBucket] {
            requested.append((start, end)); return buckets
        }
    }
    private let now = Date(timeIntervalSince1970: 1_796_400_000)

    func testBucketIDIsEpochOfHourStart() {
        XCTAssertEqual(StepsPlanner.bucketID(start: Date(timeIntervalSince1970: 1_796_396_400)), "steps-1796396400")
    }

    func testWindowStart() {
        let h = 3600.0
        // first run: 60 days back, floored to the hour
        let first = StepsPlanner.windowStart(lastRun: nil, now: now)
        XCTAssertEqual(first.timeIntervalSince1970.truncatingRemainder(dividingBy: h), 0)
        XCTAssertEqual(now.timeIntervalSince(first), 60 * 24 * h, accuracy: h)
        // recent run: still at least 48 h
        let recent = StepsPlanner.windowStart(lastRun: now.addingTimeInterval(-600), now: now)
        XCTAssertEqual(now.timeIntervalSince(recent), 48 * h, accuracy: h)
        // old run: since last run
        let old = StepsPlanner.windowStart(lastRun: now.addingTimeInterval(-5 * 24 * h), now: now)
        XCTAssertEqual(now.timeIntervalSince(old), 5 * 24 * h, accuracy: h)
        // very old run: capped at 60 days
        let ancient = StepsPlanner.windowStart(lastRun: now.addingTimeInterval(-400 * 24 * h), now: now)
        XCTAssertLessThanOrEqual(now.timeIntervalSince(ancient), 60 * 24 * h + h)
    }

    func testDeltaUsesStableIDsSkipsEmptyBucketsAndStampsLastRun() async throws {
        let p = FakeProvider()
        let s = Date(timeIntervalSince1970: 1_796_392_800)
        p.buckets = [StepBucket(start: s, end: s.addingTimeInterval(3600), count: 1200),
                     StepBucket(start: s.addingTimeInterval(3600), end: s.addingTimeInterval(7200), count: 0)]
        let delta = try await StepsPlanner.delta(provider: p, store: InMemoryAnchorStore(), now: now, device: "d")
        XCTAssertEqual(delta.payload.samples.count, 1)
        XCTAssertEqual(delta.payload.samples[0].uuid, "steps-1796392800")
        XCTAssertEqual(delta.payload.samples[0].value, 1200)
        XCTAssertEqual(delta.payload.samples[0].unit, "count")
        XCTAssertFalse(delta.hasMore)
        XCTAssertEqual(String(data: delta.updates[StepsPlanner.storeKey]!, encoding: .utf8), "1796400000")
        // the next run starts from the stored time (but never later than 48 h back)
        let store = InMemoryAnchorStore()
        try store.save(Data("1796000000".utf8), key: StepsPlanner.storeKey)
        _ = try await StepsPlanner.delta(provider: p, store: store, now: now, device: nil)
        XCTAssertLessThanOrEqual(p.requested[1].0.timeIntervalSince1970, 1_796_000_000)
    }
}
