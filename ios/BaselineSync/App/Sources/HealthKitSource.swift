import BaselineCore
import Foundation
import HealthKit

/// HealthSource backed by HealthKit. Reads anchors/state from the store but never writes
/// (SyncEngine commits `updates` after a successful upload).
final class HealthKitSource: HealthSource {
    static let pageSize = 1000
    static let lookbackDays = 60

    private let client: HealthKitClient
    private let deviceModel: String

    init(client: HealthKitClient, deviceModel: String) {
        self.client = client
        self.deviceModel = deviceModel
    }

    func fetchDelta(stream: String, store: AnchorStore) async throws -> SourceDelta {
        guard let kind = SyncStream(rawValue: stream) else { return SourceDelta(payload: Payload()) }
        switch kind {
        case .steps:
            return try await StepsPlanner.delta(provider: client, store: store, now: Date(), device: deviceModel)
        case .hrv, .restingHR, .workouts, .sleep:
            let since = Date().addingTimeInterval(-Double(Self.lookbackDays) * 86_400)
            let delta = try await client.fetchDelta(
                stream: kind, anchor: Self.loadAnchor(store, stream), since: since, limit: Self.pageSize)
            var payload = Payload(device: deviceModel)
            var updates: [String: Data] = [:]
            if let anchor = delta.newAnchor, let data = Self.archive(anchor) { updates[stream] = data }
            switch kind {
            case .hrv, .restingHR:
                payload.samples = delta.added.compactMap(HealthMapper.sample)
                payload.deleted = delta.deleted.map { $0.uuid.uuidString }
            case .workouts:
                payload.workouts = delta.added.compactMap(HealthMapper.workout)
                payload.deleted = delta.deleted.map { $0.uuid.uuidString }
            case .sleep:
                // Segment deletions carry no time and session ids differ from segment ids: re-aggregate instead.
                let changed = delta.added.map { DateInterval(start: $0.startDate, end: max($0.startDate, $0.endDate)) }
                let plan = try await SleepPlanner.plan(
                    changed: changed, untimedDeletions: !delta.deleted.isEmpty, source: client,
                    ledger: SleepLedger.load(from: store), now: Date())
                payload.sleep = plan.sessions
                payload.deleted = plan.deleted
                if let data = try? plan.ledger.encoded() { updates[SleepLedger.storeKey] = data }
            case .steps:
                break
            }
            return SourceDelta(payload: payload, updates: updates, hasMore: delta.count >= Self.pageSize)
        }
    }

    // MARK: Anchors (NSKeyedArchiver, secure coding)
    // https://developer.apple.com/documentation/foundation/nskeyedarchiver

    private static func loadAnchor(_ store: AnchorStore, _ key: String) -> HKQueryAnchor? {
        guard let data = try? store.load(key: key) else { return nil }
        return try? NSKeyedUnarchiver.unarchivedObject(ofClass: HKQueryAnchor.self, from: data)
    }

    private static func archive(_ anchor: HKQueryAnchor) -> Data? {
        try? NSKeyedArchiver.archivedData(withRootObject: anchor, requiringSecureCoding: true)
    }
}
