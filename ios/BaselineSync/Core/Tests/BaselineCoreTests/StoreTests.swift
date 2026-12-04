import XCTest
@testable import BaselineCore

final class AnchorStoreTests: XCTestCase {
    func testFileStoreRoundTripAcrossInstances() throws {
        let dir = makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = FileAnchorStore(directory: dir)
        XCTAssertNil(try store.load(key: "hrv"))
        try store.save(Data([1, 2, 3]), key: "hrv")
        try store.save(Data([9]), key: "sleep")
        XCTAssertEqual(try FileAnchorStore(directory: dir).load(key: "hrv"), Data([1, 2, 3]))
        XCTAssertEqual(try store.load(key: "sleep"), Data([9]))
        try store.save(Data([4]), key: "hrv")
        XCTAssertEqual(try store.load(key: "hrv"), Data([4]))
        try store.remove(key: "hrv")
        XCTAssertNil(try store.load(key: "hrv"))
        try store.remove(key: "hrv")  // idempotent
    }

    func testInvalidKeysAreRejected() {
        let store = FileAnchorStore(directory: makeTempDir())
        for key in ["", "../x", "a/b", ".hidden", "ü", String(repeating: "a", count: 65)] {
            XCTAssertThrowsError(try store.load(key: key), key) { XCTAssertEqual($0 as? StoreError, .invalidKey) }
            XCTAssertThrowsError(try store.save(Data(), key: key))
        }
    }

    func testInMemoryStore() throws {
        let store = InMemoryAnchorStore()
        try store.save(Data([7]), key: "steps")
        XCTAssertEqual(try store.load(key: "steps"), Data([7]))
        try store.remove(key: "steps")
        XCTAssertNil(try store.load(key: "steps"))
        XCTAssertThrowsError(try store.save(Data(), key: "../x"))
    }
}

final class StatusStoreTests: XCTestCase {
    func testRecordsSuccessAndFailurePerStream() {
        let dir = makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = StatusStore(fileURL: dir.appendingPathComponent("status.json"))
        XCTAssertEqual(store.snapshot(), SyncStatus())
        let t1 = Date(timeIntervalSince1970: 1_700_000_000)
        let t2 = Date(timeIntervalSince1970: 1_700_000_500)
        store.recordSuccess(stream: "hrv", at: t1, count: 3)
        store.recordFailure(stream: "hrv", at: t2, failure: .network)
        store.recordFailure(stream: "sleep", at: t2, failure: .unauthorized)
        let s = store.snapshot()
        XCTAssertEqual(s.streams["hrv"], StreamStatus(lastSuccess: t1, lastAttempt: t2, lastFailure: .network, lastCount: 3))
        XCTAssertEqual(s.streams["sleep"]?.lastFailure, .unauthorized)
        XCTAssertNil(s.streams["sleep"]?.lastSuccess)
        store.recordSuccess(stream: "hrv", at: t2, count: 0)
        XCTAssertNil(store.snapshot().streams["hrv"]?.lastFailure)
    }

    func testPersistsAndReloads() {
        let dir = makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let url = dir.appendingPathComponent("sub/status.json")
        let t = Date(timeIntervalSince1970: 1_700_000_000)
        StatusStore(fileURL: url).recordSuccess(stream: "steps", at: t, count: 12)
        let reloaded = StatusStore(fileURL: url)
        XCTAssertEqual(reloaded.snapshot().streams["steps"]?.lastSuccess, t)
        reloaded.reset()
        XCTAssertEqual(StatusStore(fileURL: url).snapshot(), SyncStatus())
    }

    func testCorruptFileFallsBackToEmpty() throws {
        let dir = makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let url = dir.appendingPathComponent("status.json")
        try Data("nope".utf8).write(to: url)
        XCTAssertEqual(StatusStore(fileURL: url).snapshot(), SyncStatus())
    }
}
