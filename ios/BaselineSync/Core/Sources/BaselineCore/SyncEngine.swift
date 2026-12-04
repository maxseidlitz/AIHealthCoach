import Foundation

/// What a HealthKit-backed source hands to the engine: a ready payload, state to commit after a
/// successful upload (anchors, ledgers; store key -> data) and whether more pages are waiting.
public struct SourceDelta {
    public var payload: Payload
    public var updates: [String: Data]
    public var hasMore: Bool

    public init(payload: Payload, updates: [String: Data] = [:], hasMore: Bool = false) {
        self.payload = payload
        self.updates = updates
        self.hasMore = hasMore
    }
}

public protocol HealthSource {
    /// Next delta for `stream`. May read its anchor/state from `store`, must not write to it.
    func fetchDelta(stream: String, store: AnchorStore) async throws -> SourceDelta
}

/// The sync loop: fetch delta -> upload (batched, poison-pill safe) -> commit state -> next page.
/// Rules: state is committed only after the whole delta was uploaded; backoff only for transient failures;
/// a rejected batch is bisected and single rejected entries are skipped (counted, never logged).
public final class SyncEngine {
    public static let maxSkipsPerRun = 20

    private let source: HealthSource
    private let uploader: Uploader
    private let anchors: AnchorStore
    private let status: StatusStore
    private let retryPolicy: RetryPolicy
    private let configProvider: () -> ServerConfig?
    private let scheduleRetry: (TimeInterval) -> Void
    private let now: () -> Date
    private let maxBatch: Int
    private let runner = SerialRunner()
    private var attempt = 0   // only touched inside `runner`

    public init(
        source: HealthSource, uploader: Uploader, anchors: AnchorStore, status: StatusStore,
        retryPolicy: RetryPolicy = RetryPolicy(), maxBatch: Int = SyncBatcher.defaultMaxEntries,
        now: @escaping () -> Date = Date.init, configProvider: @escaping () -> ServerConfig?,
        scheduleRetry: @escaping (TimeInterval) -> Void
    ) {
        self.source = source
        self.uploader = uploader
        self.anchors = anchors
        self.status = status
        self.retryPolicy = retryPolicy
        self.maxBatch = maxBatch
        self.now = now
        self.configProvider = configProvider
        self.scheduleRetry = scheduleRetry
    }

    /// Syncs one stream; calls are serialised. Returns true on success. Cancelling the caller aborts promptly.
    @discardableResult
    public func sync(stream: String) async -> Bool {
        var ok = false
        await runner.run { ok = await perform(stream) }
        return ok
    }

    /// All streams in order. Stops early when cancelled.
    @discardableResult
    public func syncAll(streams: [String]) async -> Bool {
        var ok = true
        for stream in streams {
            if Task.isCancelled { return false }
            if await sync(stream: stream) == false { ok = false }
        }
        return ok
    }

    private enum UploadOutcome {
        case done(skipped: Int)
        case failed(UploadResult)
        case cancelled
    }

    private func perform(_ stream: String) async -> Bool {
        guard let config = configProvider() else {
            status.recordFailure(stream: stream, at: now(), failure: .notConfigured)
            return false
        }
        var sent = 0
        var skipped = 0
        while true {
            if Task.isCancelled { return false }
            let delta: SourceDelta
            do {
                delta = try await source.fetchDelta(stream: stream, store: anchors)
            } catch {
                if Task.isCancelled { return false }
                status.recordFailure(stream: stream, at: now(), failure: .healthKit)
                return false
            }
            switch await upload(delta.payload, config: config, skippedSoFar: skipped) {
            case .cancelled:
                return false
            case .failed(let result):
                status.recordFailure(stream: stream, at: now(), failure: result.failure ?? .server)
                if case .retry = result {
                    scheduleRetry(retryPolicy.delay(forAttempt: attempt))
                    attempt += 1
                }
                return false   // nothing committed: the delta is fetched again (server upsert is idempotent)
            case .done(let s):
                skipped += s
            }
            do {
                for (key, data) in delta.updates { try anchors.save(data, key: key) }
            } catch {
                status.recordFailure(stream: stream, at: now(), failure: .internalError)
                return false
            }
            sent += delta.payload.entryCount
            if !delta.hasMore { break }
        }
        attempt = 0
        status.recordSuccess(stream: stream, at: now(), count: sent, skipped: skipped)
        return true
    }

    private func upload(_ payload: Payload, config: ServerConfig, skippedSoFar: Int) async -> UploadOutcome {
        var skipped = 0
        for batch in SyncBatcher.split(payload, maxEntries: maxBatch) {
            switch await send(batch, config: config, skipped: &skipped, budgetUsed: skippedSoFar) {
            case .done: continue
            case let other: return other
            }
        }
        return .done(skipped: skipped)
    }

    private static func isRejection(_ r: UploadResult) -> Bool {
        switch r {
        case .permanentFailure(let code): return code == 400 || code == 413 || code == 422
        case .localError: return true
        default: return false
        }
    }

    private func send(_ batch: Payload, config: ServerConfig, skipped: inout Int, budgetUsed: Int) async -> UploadOutcome {
        if Task.isCancelled { return .cancelled }
        let result = await uploader.upload(batch, config: config)
        if result == .success { return .done(skipped: 0) }
        guard Self.isRejection(result) else { return .failed(result) }
        if batch.entryCount <= 1 {
            // Poison pill: skip this single entry so the anchor can move on.
            skipped += 1
            return skipped + budgetUsed > Self.maxSkipsPerRun ? .failed(result) : .done(skipped: 0)
        }
        let halves = SyncBatcher.split(batch, maxEntries: (batch.entryCount + 1) / 2)
        for half in halves {
            switch await send(half, config: config, skipped: &skipped, budgetUsed: budgetUsed) {
            case .done: continue
            case let other: return other
            }
        }
        return .done(skipped: 0)
    }
}
