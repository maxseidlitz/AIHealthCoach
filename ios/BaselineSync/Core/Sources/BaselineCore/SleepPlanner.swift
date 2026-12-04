import Foundation

public protocol SleepSegmentSource {
    /// All sleep segments overlapping [start, end].
    func segments(from start: Date, to end: Date) async throws -> [SleepSegment]
}

/// Sessions already sent to the server (id -> time span). Needed to delete sessions that vanished
/// or got a new id (start changed). Persisted as JSON in the anchor store; contains no health values.
public struct SleepLedger: Codable, Equatable {
    public struct Span: Codable, Equatable {
        public var start: Date
        public var end: Date
        public init(start: Date, end: Date) {
            self.start = start
            self.end = end
        }
    }

    public var sessions: [String: Span]
    public init(sessions: [String: Span] = [:]) {
        self.sessions = sessions
    }

    public static let storeKey = "sleep-ledger"

    public static func load(from store: AnchorStore) -> SleepLedger {
        guard let data = try? store.load(key: storeKey),
              let ledger = try? PayloadCoding.makeDecoder().decode(SleepLedger.self, from: data) else { return SleepLedger() }
        return ledger
    }

    public func encoded() throws -> Data {
        try PayloadCoding.makeEncoder().encode(self)
    }
}

public struct SleepPlan: Equatable {
    public var sessions: [SleepSession]
    public var deleted: [String]
    public var ledger: SleepLedger
}

/// Turns "these time ranges changed" into complete, freshly aggregated sessions plus the ids to delete.
/// HealthKit deletions carry no time information, so they trigger a re-aggregation of the last
/// `deletionLookback`; vanished sessions are found through the ledger.
public enum SleepPlanner {
    public static let deletionLookback: TimeInterval = 7 * 24 * 3600
    public static let initialMargin: TimeInterval = 12 * 3600
    public static let extensionStep: TimeInterval = 24 * 3600
    public static let maxExtensions = 6
    public static let ledgerRetention: TimeInterval = 90 * 24 * 3600

    public static func plan(
        changed: [DateInterval], untimedDeletions: Bool, source: SleepSegmentSource,
        ledger: SleepLedger, now: Date
    ) async throws -> SleepPlan {
        var intervals = changed
        if untimedDeletions {
            intervals.append(DateInterval(start: now.addingTimeInterval(-deletionLookback), end: now))
        }
        guard let first = intervals.map(\.start).min(), let last = intervals.map(\.end).max() else {
            return SleepPlan(sessions: [], deleted: [], ledger: ledger)
        }
        var windowStart = first.addingTimeInterval(-initialMargin)
        var windowEnd = last.addingTimeInterval(initialMargin)
        var segments: [SleepSegment] = []
        for attempt in 0...maxExtensions {
            segments = try await source.segments(from: windowStart, to: windowEnd)
            // A segment near a window edge may belong to a session that continues beyond it: widen and re-read.
            let touchesStart = segments.contains { $0.start.timeIntervalSince(windowStart) < SleepAggregator.defaultMaxGap }
            let touchesEnd = segments.contains { windowEnd.timeIntervalSince($0.end) < SleepAggregator.defaultMaxGap }
            if attempt == maxExtensions || (!touchesStart && !touchesEnd) { break }
            if touchesStart { windowStart = windowStart.addingTimeInterval(-extensionStep) }
            if touchesEnd { windowEnd = windowEnd.addingTimeInterval(extensionStep) }
        }
        let sessions = SleepAggregator.aggregate(segments)
        let newIDs = Set(sessions.map(\.uuid))
        var updated = ledger
        var deleted: [String] = []
        for (id, span) in ledger.sessions where span.end >= windowStart && span.start <= windowEnd {
            updated.sessions[id] = nil
            if !newIDs.contains(id) { deleted.append(id) }
        }
        for s in sessions { updated.sessions[s.uuid] = .init(start: s.start, end: s.end) }
        let cutoff = now.addingTimeInterval(-ledgerRetention)
        updated.sessions = updated.sessions.filter { $0.value.end >= cutoff }
        return SleepPlan(sessions: sessions, deleted: deleted.sorted(), ledger: updated)
    }
}
