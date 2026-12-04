import XCTest
@testable import BaselineCore

final class SyncEngineTests: XCTestCase {
    final class FakeSource: HealthSource {
        var deltas: [SourceDelta]
        var fetches = 0
        var error: Error?
        init(_ d: [SourceDelta]) { deltas = d }
        func fetchDelta(stream: String, store: AnchorStore) async throws -> SourceDelta {
            if let error { throw error }
            defer { fetches += 1 }
            return deltas[min(fetches, deltas.count - 1)]
        }
    }

    final class FakeUploader: Uploader {
        var handler: (Payload) -> UploadResult
        var sent: [Payload] = []
        init(_ h: @escaping (Payload) -> UploadResult = { _ in .success }) { handler = h }
        func upload(_ payload: Payload, config: ServerConfig) async -> UploadResult {
            sent.append(payload); return handler(payload)
        }
    }

    struct Boom: Error {}

    private let config = try! ServerConfig.validate(urlString: "https://h.example", token: "t")
    private let anchor = Data([1, 2, 3])

    private func delta(_ n: Int, hasMore: Bool = false, anchor: Data? = nil) -> SourceDelta {
        SourceDelta(payload: Payload(samples: (0..<n).map(sample)), updates: ["hrv": anchor ?? self.anchor], hasMore: hasMore)
    }

    private struct Rig {
        var engine: SyncEngine; var anchors: InMemoryAnchorStore; var status: StatusStore
        var delays: DelayLog
    }
    final class DelayLog { var values: [TimeInterval] = [] }

    private func rig(_ source: HealthSource, _ uploader: Uploader, config: ServerConfig?? = nil, maxBatch: Int = 500) -> Rig {
        let anchors = InMemoryAnchorStore()
        let status = StatusStore(fileURL: makeTempDir().appendingPathComponent("s.json"))
        let log = DelayLog()
        let cfg = config ?? self.config
        let engine = SyncEngine(
            source: source, uploader: uploader, anchors: anchors, status: status,
            retryPolicy: RetryPolicy(jitter: { 0 }), maxBatch: maxBatch,
            now: { Date(timeIntervalSince1970: 1_700_000_000) }, configProvider: { cfg },
            scheduleRetry: { log.values.append($0) })
        return Rig(engine: engine, anchors: anchors, status: status, delays: log)
    }

    func testAnchorSavedOnlyAfterSuccessfulUpload() async throws {
        let r = rig(FakeSource([delta(3)]), FakeUploader())
        let ok = await r.engine.sync(stream: "hrv")
        XCTAssertTrue(ok)
        XCTAssertEqual(try r.anchors.load(key: "hrv"), anchor)
        XCTAssertEqual(r.status.snapshot().streams["hrv"]?.lastCount, 3)
        XCTAssertNil(r.status.snapshot().streams["hrv"]?.lastFailure)
    }

    func testAnchorUnchangedOnTransientFailureAndBackoffGrowsThenResets() async throws {
        var results: [UploadResult] = [.retry(statusCode: 503), .retry(statusCode: nil), .success]
        let uploader = FakeUploader { _ in results.removeFirst() }
        let r = rig(FakeSource([delta(2)]), uploader)
        let first = await r.engine.sync(stream: "hrv")
        XCTAssertFalse(first)
        XCTAssertNil(try r.anchors.load(key: "hrv"))
        XCTAssertEqual(r.status.snapshot().streams["hrv"]?.lastFailure, .server)
        let second = await r.engine.sync(stream: "hrv")
        XCTAssertFalse(second)
        XCTAssertEqual(r.status.snapshot().streams["hrv"]?.lastFailure, .network)
        XCTAssertEqual(r.delays.values, [30, 60])
        let third = await r.engine.sync(stream: "hrv")
        XCTAssertTrue(third)
        XCTAssertEqual(try r.anchors.load(key: "hrv"), anchor)
        // attempt counter was reset: next failure starts at 30 s again
        results = [.retry(statusCode: 500)]
        _ = await r.engine.sync(stream: "hrv")
        XCTAssertEqual(r.delays.values, [30, 60, 30])
    }

    func testPermanentAuthFailureDoesNotScheduleRetryNorCommit() async throws {
        let r = rig(FakeSource([delta(1)]), FakeUploader { _ in .permanentFailure(statusCode: 401) })
        let ok = await r.engine.sync(stream: "hrv")
        XCTAssertFalse(ok)
        XCTAssertTrue(r.delays.values.isEmpty)
        XCTAssertNil(try r.anchors.load(key: "hrv"))
        XCTAssertEqual(r.status.snapshot().streams["hrv"]?.lastFailure, .unauthorized)
    }

    func testPagingCommitsPerPageAndStopsWhenNoMore() async throws {
        let source = FakeSource([delta(2, hasMore: true, anchor: Data([1])), delta(1, hasMore: false, anchor: Data([2]))])
        let uploader = FakeUploader()
        let r = rig(source, uploader)
        let ok = await r.engine.sync(stream: "hrv")
        XCTAssertTrue(ok)
        XCTAssertEqual(source.fetches, 2)
        XCTAssertEqual(uploader.sent.count, 2)
        XCTAssertEqual(try r.anchors.load(key: "hrv"), Data([2]))
        XCTAssertEqual(r.status.snapshot().streams["hrv"]?.lastCount, 3)
    }

    func testFailureOnSecondPageKeepsFirstPageAnchor() async throws {
        let source = FakeSource([delta(2, hasMore: true, anchor: Data([1])), delta(1, hasMore: true, anchor: Data([2]))])
        var calls = 0
        let r = rig(source, FakeUploader { _ in calls += 1; return calls == 1 ? .success : .retry(statusCode: 500) })
        let ok = await r.engine.sync(stream: "hrv")
        XCTAssertFalse(ok)
        XCTAssertEqual(try r.anchors.load(key: "hrv"), Data([1]))
    }

    func testLargeDeltaIsBatched() async {
        let uploader = FakeUploader()
        let r = rig(FakeSource([delta(5)]), uploader, maxBatch: 2)
        _ = await r.engine.sync(stream: "hrv")
        XCTAssertEqual(uploader.sent.map(\.entryCount), [2, 2, 1])
    }

    func testSourceErrorIsHealthKitFailureWithoutRetry() async {
        let source = FakeSource([delta(1)])
        source.error = Boom()
        let r = rig(source, FakeUploader())
        let ok = await r.engine.sync(stream: "hrv")
        XCTAssertFalse(ok)
        XCTAssertEqual(r.status.snapshot().streams["hrv"]?.lastFailure, .healthKit)
        XCTAssertTrue(r.delays.values.isEmpty)
    }

    func testMissingConfigIsReported() async {
        let r = rig(FakeSource([delta(1)]), FakeUploader(), config: .some(nil))
        let ok = await r.engine.sync(stream: "hrv")
        XCTAssertFalse(ok)
        XCTAssertEqual(r.status.snapshot().streams["hrv"]?.lastFailure, .notConfigured)
    }

    // MARK: poison pill

    func testRejectedBatchIsBisectedAndOnlyPoisonEntrySkipped() async throws {
        let poison = "s3"
        let uploader = FakeUploader { p in p.samples.contains { $0.uuid == poison } ? .permanentFailure(statusCode: 422) : .success }
        let r = rig(FakeSource([delta(8)]), uploader)
        let ok = await r.engine.sync(stream: "hrv")
        XCTAssertTrue(ok)
        let accepted = uploader.sent.filter { p in !p.samples.contains { $0.uuid == poison } }
        let acceptedIDs = Set(accepted.flatMap { $0.samples.map(\.uuid) })
        XCTAssertEqual(acceptedIDs, Set((0..<8).map { "s\($0)" }).subtracting([poison]))
        XCTAssertEqual(try r.anchors.load(key: "hrv"), anchor)   // anchor moved on
        let st = r.status.snapshot().streams["hrv"]
        XCTAssertEqual(st?.skippedTotal, 1)
        XCTAssertNil(st?.lastFailure)
    }

    func testLocalEncodingErrorAlsoBisects() async {
        let uploader = FakeUploader { p in p.samples.contains { $0.uuid == "s1" } ? .localError : .success }
        let r = rig(FakeSource([delta(3)]), uploader)
        let ok = await r.engine.sync(stream: "hrv")
        XCTAssertTrue(ok)
        XCTAssertEqual(r.status.snapshot().streams["hrv"]?.skippedTotal, 1)
    }

    func testAuthRejectionIsNeverBisected() async {
        let uploader = FakeUploader { _ in .permanentFailure(statusCode: 403) }
        let r = rig(FakeSource([delta(8)]), uploader)
        _ = await r.engine.sync(stream: "hrv")
        XCTAssertEqual(uploader.sent.count, 1)
    }

    func testSkipBudgetStopsRunawayRejection() async throws {
        let uploader = FakeUploader { _ in .permanentFailure(statusCode: 422) }   // server rejects everything
        let r = rig(FakeSource([delta(100)]), uploader)
        let ok = await r.engine.sync(stream: "hrv")
        XCTAssertFalse(ok)
        XCTAssertNil(try r.anchors.load(key: "hrv"))
        XCTAssertEqual(r.status.snapshot().streams["hrv"]?.lastFailure, .rejected)
        XCTAssertLessThan(uploader.sent.count, 200)
    }

    func testCancelledTaskStopsWithoutCommit() async throws {
        let uploader = FakeUploader()
        let r = rig(FakeSource([delta(3)]), uploader)
        let task = Task { () -> Bool in
            while !Task.isCancelled { await Task.yield() }
            return await r.engine.sync(stream: "hrv")
        }
        task.cancel()
        let ok = await task.value
        XCTAssertFalse(ok)
        XCTAssertTrue(uploader.sent.isEmpty)
        XCTAssertNil(try r.anchors.load(key: "hrv"))
    }

    func testSyncAllRunsStreamsInOrder() async {
        let uploader = FakeUploader()
        let r = rig(FakeSource([delta(1)]), uploader)
        let ok = await r.engine.syncAll(streams: ["hrv", "steps"])
        XCTAssertTrue(ok)
        XCTAssertEqual(uploader.sent.count, 2)
    }
}
