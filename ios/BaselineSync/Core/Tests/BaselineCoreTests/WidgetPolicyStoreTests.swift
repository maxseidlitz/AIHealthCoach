import XCTest
@testable import BaselineCore

final class WidgetRefreshPolicyTests: XCTestCase {
    let now = Date(timeIntervalSince1970: 1_800_000_000)

    func testNextRefresh() {
        let p = WidgetRefreshPolicy()
        XCTAssertEqual(p.nextRefresh(after: now, succeeded: true), now.addingTimeInterval(30 * 60))
        XCTAssertEqual(p.nextRefresh(after: now, succeeded: false), now.addingTimeInterval(15 * 60))
    }

    func testStaleAfterThreeHours() {
        let p = WidgetRefreshPolicy()
        XCTAssertFalse(p.isStale(fetchedAt: now.addingTimeInterval(-3 * 3600), now: now))
        XCTAssertTrue(p.isStale(fetchedAt: now.addingTimeInterval(-3 * 3600 - 1), now: now))
        XCTAssertFalse(p.isStale(fetchedAt: now.addingTimeInterval(60), now: now))
    }
}

final class SnapshotStoreTests: XCTestCase {
    func testLoadIsNilWithoutFile() {
        XCTAssertNil(SnapshotStore(directory: makeTempDir()).load())
    }

    func testSaveLoadRoundTripAndPersistsAcrossInstances() throws {
        let dir = makeTempDir().appendingPathComponent("nested")
        let snap = WidgetSnapshot(summary: widgetSample(), fetchedAt: date("2026-12-04T06:43:00Z"))
        try SnapshotStore(directory: dir).save(snap)
        XCTAssertEqual(SnapshotStore(directory: dir).load(), snap)
        XCTAssertEqual(SnapshotStore(directory: dir).fileURL.lastPathComponent, "widget-snapshot.json")
    }

    func testOverwriteKeepsLatest() throws {
        let store = SnapshotStore(directory: makeTempDir())
        try store.save(WidgetSnapshot(summary: widgetSample(), fetchedAt: date("2026-12-04T06:43:00Z")))
        let newer = WidgetSnapshot(summary: widgetSample(hrv: 50), fetchedAt: date("2026-12-04T07:13:00Z"))
        try store.save(newer)
        XCTAssertEqual(store.load(), newer)
    }

    func testCorruptFileAndClear() throws {
        let store = SnapshotStore(directory: makeTempDir())
        try Data("{broken".utf8).write(to: store.fileURL)
        XCTAssertNil(store.load())
        try store.save(WidgetSnapshot(summary: widgetSample(), fetchedAt: date("2026-12-04T06:43:00Z")))
        try store.clear()
        XCTAssertNil(store.load())
        XCTAssertNoThrow(try store.clear())
    }

    func testOtherSchemaVersionIsIgnored() throws {
        let store = SnapshotStore(directory: makeTempDir())
        var s = widgetSample()
        s.schemaVersion = 2
        try store.save(WidgetSnapshot(summary: s, fetchedAt: date("2026-12-04T06:43:00Z")))
        XCTAssertNil(store.load())
    }
}
