import XCTest
@testable import BaselineCore

final class SleepPlannerTests: XCTestCase {
    /// Segment source backed by a mutable array; honours the requested window like HealthKit (overlap).
    final class FakeSource: SleepSegmentSource {
        var all: [SleepSegment] = []
        var windows: [(Date, Date)] = []
        func segments(from start: Date, to end: Date) async throws -> [SleepSegment] {
            windows.append((start, end))
            return all.filter { $0.end >= start && $0.start <= end }
        }
    }

    private func seg(_ id: String, _ a: String, _ b: String, _ stage: SleepStage = .core) -> SleepSegment {
        SleepSegment(uuid: id, start: date(a), end: date(b), stage: stage)
    }

    private let now = Date(timeIntervalSince1970: 1_796_400_000)  // 2026-12-04T15:20Z

    func testNewSegmentsProduceCompleteSessionAndLedger() async throws {
        let src = FakeSource()
        src.all = [seg("a", "2026-12-03T23:00:00Z", "2026-12-04T03:00:00Z"), seg("b", "2026-12-04T03:00:00Z", "2026-12-04T06:00:00Z")]
        // Only the last segment is "new", but the whole night must be sent.
        let plan = try await SleepPlanner.plan(
            changed: [DateInterval(start: date("2026-12-04T03:00:00Z"), end: date("2026-12-04T06:00:00Z"))],
            untimedDeletions: false, source: src, ledger: SleepLedger(), now: now)
        XCTAssertEqual(plan.sessions.count, 1)
        XCTAssertEqual(plan.sessions[0].asleepMin, 7 * 60)
        XCTAssertTrue(plan.deleted.isEmpty)
        XCTAssertEqual(plan.ledger.sessions.keys.sorted(), [plan.sessions[0].uuid])
    }

    func testLateEarlierSegmentChangesStartAndDeletesOldID() async throws {
        let src = FakeSource()
        src.all = [seg("a", "2026-12-04T00:00:00Z", "2026-12-04T06:00:00Z")]
        let first = try await SleepPlanner.plan(
            changed: [DateInterval(start: date("2026-12-04T00:00:00Z"), end: date("2026-12-04T06:00:00Z"))],
            untimedDeletions: false, source: src, ledger: SleepLedger(), now: now)
        let oldID = first.sessions[0].uuid
        src.all.append(seg("late", "2026-12-03T23:00:00Z", "2026-12-04T00:00:00Z"))   // synced later from the watch
        let second = try await SleepPlanner.plan(
            changed: [DateInterval(start: date("2026-12-03T23:00:00Z"), end: date("2026-12-04T00:00:00Z"))],
            untimedDeletions: false, source: src, ledger: first.ledger, now: now)
        XCTAssertEqual(second.sessions.count, 1)
        XCTAssertNotEqual(second.sessions[0].uuid, oldID)
        XCTAssertEqual(second.deleted, [oldID])
        XCTAssertEqual(second.ledger.sessions.keys.sorted(), [second.sessions[0].uuid])
    }

    func testWindowExtendsSoEdgeSessionsAreNotTruncated() async throws {
        let src = FakeSource()
        // A long night that reaches far beyond the +-12 h margin around the changed nap.
        src.all = [seg("n1", "2026-12-03T00:00:00Z", "2026-12-03T10:00:00Z"),
                   seg("n2", "2026-12-03T10:30:00Z", "2026-12-03T20:00:00Z"),
                   seg("n3", "2026-12-03T20:30:00Z", "2026-12-04T07:00:00Z"),
                   seg("nap", "2026-12-03T08:00:00Z", "2026-12-03T08:30:00Z")]
        let plan = try await SleepPlanner.plan(
            changed: [DateInterval(start: date("2026-12-03T08:00:00Z"), end: date("2026-12-03T08:30:00Z"))],
            untimedDeletions: false, source: src, ledger: SleepLedger(), now: now)
        XCTAssertGreaterThan(src.windows.count, 1)   // extended at least once
        XCTAssertEqual(plan.sessions.first?.start, date("2026-12-03T00:00:00Z"))
        XCTAssertEqual(plan.sessions.map(\.end).max(), date("2026-12-04T07:00:00Z"))
    }

    func testDeletionWithoutAddedRecomputesAndDeletesVanishedSession() async throws {
        let src = FakeSource()
        src.all = [seg("a", "2026-12-03T23:00:00Z", "2026-12-04T06:00:00Z"), seg("nap", "2026-12-04T13:00:00Z", "2026-12-04T13:40:00Z")]
        let first = try await SleepPlanner.plan(
            changed: [DateInterval(start: date("2026-12-03T23:00:00Z"), end: date("2026-12-04T13:40:00Z"))],
            untimedDeletions: false, source: src, ledger: SleepLedger(), now: now)
        XCTAssertEqual(first.sessions.count, 2)
        src.all.removeAll { $0.uuid == "nap" }   // user deleted the nap in Health
        let second = try await SleepPlanner.plan(
            changed: [], untimedDeletions: true, source: src, ledger: first.ledger, now: now)
        XCTAssertEqual(second.sessions.count, 1)
        XCTAssertEqual(second.deleted, [SleepAggregator.sessionID(start: date("2026-12-04T13:00:00Z"))])
        XCTAssertEqual(second.ledger.sessions.count, 1)
    }

    func testNothingChangedMeansEmptyPlan() async throws {
        let plan = try await SleepPlanner.plan(
            changed: [], untimedDeletions: false, source: FakeSource(), ledger: SleepLedger(), now: now)
        XCTAssertTrue(plan.sessions.isEmpty && plan.deleted.isEmpty)
    }

    func testLedgerRoundTripAndPruning() async throws {
        let store = InMemoryAnchorStore()
        XCTAssertEqual(SleepLedger.load(from: store), SleepLedger())
        let ledger = SleepLedger(sessions: ["sleep-1": .init(start: date("2026-12-03T23:00:00Z"), end: date("2026-12-04T06:00:00Z"))])
        try store.save(try ledger.encoded(), key: SleepLedger.storeKey)
        XCTAssertEqual(SleepLedger.load(from: store), ledger)
        let old = SleepLedger(sessions: ["sleep-old": .init(start: date("2025-01-01T00:00:00Z"), end: date("2025-01-01T08:00:00Z"))])
        let plan = try await SleepPlanner.plan(
            changed: [DateInterval(start: date("2026-12-04T00:00:00Z"), end: date("2026-12-04T01:00:00Z"))],
            untimedDeletions: false, source: FakeSource(), ledger: old, now: now)
        XCTAssertTrue(plan.ledger.sessions.isEmpty)
    }
}
