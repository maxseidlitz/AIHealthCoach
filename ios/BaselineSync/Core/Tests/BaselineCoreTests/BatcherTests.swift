import XCTest
@testable import BaselineCore

final class BatcherTests: XCTestCase {
    func testEmptyPayloadYieldsNoBatches() {
        XCTAssertTrue(SyncBatcher.split(Payload()).isEmpty)
    }

    func testSmallPayloadIsSingleBatch() {
        let p = Payload(device: "d", samples: (0..<3).map(sample), deleted: ["x"])
        XCTAssertEqual(SyncBatcher.split(p), [p])
    }

    func testSplitsAtMaxEntriesAndKeepsEverythingInOrder() {
        let samples = (0..<1203).map(sample)
        let p = Payload(device: "d", samples: samples, deleted: ["a", "b"])
        let parts = SyncBatcher.split(p)
        XCTAssertEqual(parts.map(\.entryCount), [500, 500, 205])
        XCTAssertTrue(parts.allSatisfy { $0.device == "d" && $0.schemaVersion == 1 })
        XCTAssertEqual(parts.flatMap(\.samples), samples)
        XCTAssertEqual(parts.flatMap(\.deleted), ["a", "b"])
    }

    func testBatchMayMixLists() {
        let w = Workout(uuid: "w", type: "Running", start: Date(), end: Date(), durationMin: 1)
        let parts = SyncBatcher.split(Payload(samples: (0..<3).map(sample), workouts: [w]), maxEntries: 3)
        XCTAssertEqual(parts.count, 2)
        XCTAssertEqual(parts[1].workouts, [w])
    }
}
