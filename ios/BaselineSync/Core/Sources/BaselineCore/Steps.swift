import Foundation

/// One statistics bucket (HKStatisticsCollectionQuery, hourly, cumulativeSum). HealthKit de-duplicates
/// overlapping sources (iPhone + Watch) inside such a bucket; raw step samples would be double counted by the server.
public struct StepBucket: Equatable {
    public var start: Date
    public var end: Date
    public var count: Double

    public init(start: Date, end: Date, count: Double) {
        self.start = start
        self.end = end
        self.count = count
    }
}

public protocol StepBucketProvider {
    func hourlySums(from start: Date, to end: Date) async throws -> [StepBucket]
}

public enum StepsPlanner {
    public static let storeKey = "steps-lastrun"
    public static let overlap: TimeInterval = 48 * 3600
    public static let initialLookback: TimeInterval = 60 * 24 * 3600

    public static func bucketID(start: Date) -> String {
        "steps-\(Int(start.timeIntervalSince1970.rounded(.down)))"
    }

    /// Recomputes at least the last 48 h (late iPhone/Watch merges), or everything since the last successful run.
    public static func windowStart(lastRun: Date?, now: Date) -> Date {
        let raw: Date
        if let lastRun {
            raw = min(lastRun, now.addingTimeInterval(-overlap))
        } else {
            raw = now.addingTimeInterval(-initialLookback)
        }
        let floored = (raw.timeIntervalSince1970 / 3600).rounded(.down) * 3600
        return max(Date(timeIntervalSince1970: floored), now.addingTimeInterval(-initialLookback))
    }

    /// Builds the upsert payload. Empty buckets are skipped. `updates` (new last-run time) is committed by
    /// the engine after a successful upload only.
    public static func delta(
        provider: StepBucketProvider, store: AnchorStore, now: Date, device: String?
    ) async throws -> SourceDelta {
        var lastRun: Date?
        if let data = try? store.load(key: storeKey), let text = String(data: data, encoding: .utf8), let t = Double(text) {
            lastRun = Date(timeIntervalSince1970: t)
        }
        let buckets = try await provider.hourlySums(from: windowStart(lastRun: lastRun, now: now), to: now)
        var payload = Payload(device: device)
        payload.samples = buckets
            .filter { $0.count > 0 && $0.end > $0.start }
            .map { Sample(type: .steps, uuid: bucketID(start: $0.start), start: $0.start, end: $0.end, value: $0.count, unit: "count") }
        let stamp = String(Int(now.timeIntervalSince1970))
        return SourceDelta(payload: payload, updates: [storeKey: Data(stamp.utf8)], hasMore: false)
    }
}
