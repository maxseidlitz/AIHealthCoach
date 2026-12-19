import Foundation

/// Last successful summary plus the time it was fetched (offline fallback, "Stand HH:MM").
public struct WidgetSnapshot: Codable, Equatable {
    public var summary: WidgetSummary
    public var fetchedAt: Date

    public init(summary: WidgetSummary, fetchedAt: Date) {
        self.summary = summary
        self.fetchedAt = fetchedAt
    }

    enum CodingKeys: String, CodingKey {
        case summary
        case fetchedAt = "fetched_at"
    }
}

/// JSON file in a given directory (the App Group container in the app). Contains health values:
/// keep it inside the app's sandbox / group container, never log its content.
public final class SnapshotStore {
    public static let fileName = "widget-snapshot.json"

    public let fileURL: URL
    private let lock = NSLock()

    public init(directory: URL) {
        self.fileURL = directory.appendingPathComponent(Self.fileName)
    }

    public func save(_ snapshot: WidgetSnapshot) throws {
        let data = try PayloadCoding.makeEncoder().encode(snapshot)
        lock.lock()
        defer { lock.unlock() }
        try AtomicFile.write(data, to: fileURL)
    }

    /// `nil` if there is no snapshot or it cannot be read (e.g. written by another schema version).
    public func load() -> WidgetSnapshot? {
        lock.lock()
        defer { lock.unlock() }
        guard let data = try? Data(contentsOf: fileURL),
              let snap = try? PayloadCoding.makeDecoder().decode(WidgetSnapshot.self, from: data),
              snap.summary.schemaVersion == WidgetSummary.supportedSchemaVersion
        else { return nil }
        return snap
    }

    public func clear() throws {
        lock.lock()
        defer { lock.unlock() }
        if FileManager.default.fileExists(atPath: fileURL.path) {
            try FileManager.default.removeItem(at: fileURL)
        }
    }
}
