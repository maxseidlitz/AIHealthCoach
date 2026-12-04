import BaselineCore
import Foundation
import HealthKit

extension Notification.Name {
    static let syncStatusChanged = Notification.Name("baseline.syncStatusChanged")
}

/// Orchestrates delta fetch -> upload -> anchor commit. All syncs run strictly one after another.
/// Rules: the anchor is persisted only after every batch of a delta was uploaded; observer completion
/// handlers are called only after the sync finished (success or failure).
final class SyncCoordinator {
    static let pageSize = 1000
    static let lookbackDays = 60

    private let client: HealthKitClient
    private let uploader: Uploader
    private let anchors: AnchorStore
    private let status: StatusStore
    private let configProvider: () -> ServerConfig?
    private let scheduleRetry: (TimeInterval) -> Void
    private let retryPolicy: RetryPolicy
    private let runner = SerialRunner()
    private let deviceModel: String

    private var observers: [HKObserverQuery] = []   // touched on the main thread only
    private var attempt = 0                          // touched inside `runner` only

    init(
        client: HealthKitClient, uploader: Uploader, anchors: AnchorStore, status: StatusStore,
        retryPolicy: RetryPolicy = RetryPolicy(), configProvider: @escaping () -> ServerConfig?,
        scheduleRetry: @escaping (TimeInterval) -> Void
    ) {
        self.client = client
        self.uploader = uploader
        self.anchors = anchors
        self.status = status
        self.retryPolicy = retryPolicy
        self.configProvider = configProvider
        self.scheduleRetry = scheduleRetry
        self.deviceModel = Self.machineName()
    }

    // MARK: Observers (call on every launch, see HKObserverQuery docs)

    func startObserving() {
        stopObserving()
        for stream in SyncStream.allCases {
            Task { await self.client.enableBackgroundDelivery(for: stream) }
            let query = client.observe(stream) { [weak self] done in
                guard let self else { done(); return }
                Task {
                    await self.sync(stream)
                    done()   // only now: HealthKit may suspend the app afterwards
                }
            }
            observers.append(query)
        }
    }

    func stopObserving() {
        observers.forEach(client.stop)
        observers.removeAll()
    }

    // MARK: Sync

    /// Syncs all streams one after another. Returns true if every stream succeeded.
    @discardableResult
    func syncAll() async -> Bool {
        var ok = true
        for stream in SyncStream.allCases {
            if await sync(stream) == false { ok = false }
        }
        return ok
    }

    @discardableResult
    func sync(_ stream: SyncStream) async -> Bool {
        var result = false
        await runner.run { [self] in
            result = await perform(stream)
            NotificationCenter.default.post(name: .syncStatusChanged, object: nil)
        }
        return result
    }

    func resetAnchorsAndStatus() {
        for stream in SyncStream.allCases { try? anchors.remove(key: stream.rawValue) }
        status.reset()
    }

    private func perform(_ stream: SyncStream) async -> Bool {
        let key = stream.rawValue
        guard let config = configProvider() else {
            status.recordFailure(stream: key, at: Date(), failure: .notConfigured)
            return false
        }
        var sent = 0
        while true {
            let delta: HealthDelta
            let payload: Payload
            do {
                let since = Date().addingTimeInterval(-Double(Self.lookbackDays) * 86_400)
                delta = try await client.fetchDelta(
                    stream: stream, anchor: loadAnchor(key), since: since, limit: Self.pageSize)
                payload = try await buildPayload(stream, delta)
            } catch {
                status.recordFailure(stream: key, at: Date(), failure: .healthKit)
                return false
            }
            for batch in SyncBatcher.split(payload) {
                let result = await uploader.upload(batch, config: config)
                if let failure = result.failure {
                    status.recordFailure(stream: key, at: Date(), failure: failure)
                    if case .retry = result {
                        scheduleRetry(retryPolicy.delay(forAttempt: attempt))
                        attempt += 1
                    }
                    return false   // anchor untouched: the delta is fetched again next time (upsert is idempotent)
                }
            }
            if let anchor = delta.newAnchor { saveAnchor(anchor, key) }
            sent += payload.entryCount
            if delta.count < Self.pageSize { break }
        }
        attempt = 0
        status.recordSuccess(stream: key, at: Date(), count: sent)
        return true
    }

    private func buildPayload(_ stream: SyncStream, _ delta: HealthDelta) async throws -> Payload {
        var payload = Payload(device: deviceModel)
        payload.deleted = delta.deleted.map { $0.uuid.uuidString }
        switch stream {
        case .hrv, .restingHR, .steps:
            payload.samples = delta.added.compactMap(HealthMapper.sample)
        case .workouts:
            payload.workouts = delta.added.compactMap(HealthMapper.workout)
        case .sleep:
            // Re-read the whole nights around the new segments and send finished sessions.
            if let first = delta.added.map(\.startDate).min(), let last = delta.added.map(\.endDate).max() {
                let margin: TimeInterval = 12 * 3600
                let segments = try await client.sleepSegments(
                    from: first.addingTimeInterval(-margin), to: last.addingTimeInterval(margin))
                payload.sleep = SleepAggregator.aggregate(segments)
            }
        }
        return payload
    }

    // MARK: Anchors (NSKeyedArchiver, secure coding)

    private func loadAnchor(_ key: String) -> HKQueryAnchor? {
        guard let data = try? anchors.load(key: key) else { return nil }
        return try? NSKeyedUnarchiver.unarchivedObject(ofClass: HKQueryAnchor.self, from: data)
    }

    private func saveAnchor(_ anchor: HKQueryAnchor, _ key: String) {
        guard let data = try? NSKeyedArchiver.archivedData(withRootObject: anchor, requiringSecureCoding: true) else { return }
        try? anchors.save(data, key: key)
    }

    private static func machineName() -> String {
        var info = utsname()
        uname(&info)
        let name = withUnsafePointer(to: &info.machine) {
            $0.withMemoryRebound(to: CChar.self, capacity: Int(_SYS_NAMELEN)) { String(cString: $0) }
        }
        return String(name.prefix(64))
    }
}
