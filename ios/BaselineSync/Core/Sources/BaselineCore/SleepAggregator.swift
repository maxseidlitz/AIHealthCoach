import Foundation

/// HealthKit sleep stages (HKCategoryValueSleepAnalysis), mapped by the app.
/// https://developer.apple.com/documentation/healthkit/hkcategoryvaluesleepanalysis
public enum SleepStage: Equatable {
    case inBed
    case awake
    case asleepUnspecified
    case core
    case deep
    case rem
}

public struct SleepSegment: Equatable {
    public var uuid: String
    public var start: Date
    public var end: Date
    public var stage: SleepStage

    public init(uuid: String, start: Date, end: Date, stage: SleepStage) {
        self.uuid = uuid
        self.start = start
        self.end = end
        self.stage = stage
    }
}

/// Groups HealthKit sleep segments into sessions (the server expects finished sessions).
/// - A gap of more than `maxGap` between segments starts a new session.
/// - `inBed` segments are ignored (they overlap the real stages and would double count).
/// - Per stage, overlapping segments (e.g. several sources) are merged before counting.
/// - asleep = core + deep + rem + asleepUnspecified; sessions without any sleep are dropped.
/// - The session uuid is the uuid of its first segment.
public enum SleepAggregator {
    public static let defaultMaxGap: TimeInterval = 60 * 60

    public static func aggregate(_ segments: [SleepSegment], maxGap: TimeInterval = defaultMaxGap) -> [SleepSession] {
        let usable = segments
            .filter { $0.stage != .inBed && $0.end > $0.start }
            .sorted { ($0.start, $0.uuid) < ($1.start, $1.uuid) }
        var groups: [[SleepSegment]] = []
        var groupEnd = Date.distantPast
        for seg in usable {
            if groups.isEmpty || seg.start.timeIntervalSince(groupEnd) > maxGap {
                groups.append([seg])
                groupEnd = seg.end
            } else {
                groups[groups.count - 1].append(seg)
                groupEnd = max(groupEnd, seg.end)
            }
        }
        return groups.compactMap(session(from:))
    }

    private static func session(from group: [SleepSegment]) -> SleepSession? {
        func minutes(_ stage: SleepStage) -> Int {
            let seconds = unionSeconds(group.filter { $0.stage == stage }.map { ($0.start, $0.end) })
            return Int((seconds / 60).rounded())
        }
        let core = minutes(.core), deep = minutes(.deep), rem = minutes(.rem)
        let unspecified = minutes(.asleepUnspecified), awake = minutes(.awake)
        let asleep = core + deep + rem + unspecified
        guard asleep > 0, let first = group.first else { return nil }
        return SleepSession(
            uuid: first.uuid,
            start: group.map(\.start).min() ?? first.start,
            end: group.map(\.end).max() ?? first.end,
            asleepMin: asleep, deepMin: deep, remMin: rem, coreMin: core, awakeMin: awake)
    }

    private static func unionSeconds(_ intervals: [(Date, Date)]) -> TimeInterval {
        var total: TimeInterval = 0
        var current: (Date, Date)?
        for iv in intervals.sorted(by: { $0.0 < $1.0 }) {
            if let c = current, iv.0 <= c.1 {
                current = (c.0, max(c.1, iv.1))
            } else {
                if let c = current { total += c.1.timeIntervalSince(c.0) }
                current = iv
            }
        }
        if let c = current { total += c.1.timeIntervalSince(c.0) }
        return total
    }
}
