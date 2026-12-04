import Foundation

/// Splits a payload into requests with at most `maxEntries` entries (samples + sleep + workouts + deleted).
public enum SyncBatcher {
    public static let defaultMaxEntries = 500

    private enum Entry {
        case sample(Sample)
        case sleep(SleepSession)
        case workout(Workout)
        case deleted(String)
    }

    public static func split(_ payload: Payload, maxEntries: Int = defaultMaxEntries) -> [Payload] {
        precondition(maxEntries > 0, "maxEntries must be positive")
        var entries: [Entry] = []
        entries.reserveCapacity(payload.entryCount)
        entries += payload.samples.map(Entry.sample)
        entries += payload.sleep.map(Entry.sleep)
        entries += payload.workouts.map(Entry.workout)
        entries += payload.deleted.map(Entry.deleted)

        var result: [Payload] = []
        var index = 0
        while index < entries.count {
            let chunk = entries[index..<min(index + maxEntries, entries.count)]
            var part = Payload(device: payload.device)
            for entry in chunk {
                switch entry {
                case .sample(let s): part.samples.append(s)
                case .sleep(let s): part.sleep.append(s)
                case .workout(let w): part.workouts.append(w)
                case .deleted(let d): part.deleted.append(d)
                }
            }
            result.append(part)
            index += maxEntries
        }
        return result
    }
}
