import Foundation

/// Coarse failure category shown in the status screen. Never carries health values, URLs or tokens.
public enum SyncFailure: String, Codable, Equatable {
    case network
    case server
    case unauthorized
    case rejected
    case healthKit
    case notConfigured
    case internalError
}

public struct StreamStatus: Codable, Equatable {
    public var lastSuccess: Date?
    public var lastAttempt: Date?
    public var lastFailure: SyncFailure?
    /// Number of entries sent in the last successful run (a count, not a health value).
    public var lastCount: Int?
    /// Entries the server rejected one by one and that were skipped (a count, never a value).
    public var skippedTotal: Int?

    public init(
        lastSuccess: Date? = nil, lastAttempt: Date? = nil, lastFailure: SyncFailure? = nil,
        lastCount: Int? = nil, skippedTotal: Int? = nil
    ) {
        self.skippedTotal = skippedTotal
        self.lastSuccess = lastSuccess
        self.lastAttempt = lastAttempt
        self.lastFailure = lastFailure
        self.lastCount = lastCount
    }
}

public struct SyncStatus: Codable, Equatable {
    public var streams: [String: StreamStatus]

    public init(streams: [String: StreamStatus] = [:]) {
        self.streams = streams
    }
}

/// File-backed sync status per stream (hrv, sleep, ...). Thread-safe.
public final class StatusStore {
    private let fileURL: URL
    private let lock = NSLock()
    private var status: SyncStatus

    public init(fileURL: URL) {
        self.fileURL = fileURL
        if let data = try? Data(contentsOf: fileURL),
           let decoded = try? PayloadCoding.makeDecoder().decode(SyncStatus.self, from: data) {
            self.status = decoded
        } else {
            self.status = SyncStatus()
        }
    }

    public func snapshot() -> SyncStatus {
        lock.lock()
        defer { lock.unlock() }
        return status
    }

    public func recordSuccess(stream: String, at date: Date, count: Int, skipped: Int = 0) {
        mutate(stream) {
            if skipped > 0 { $0.skippedTotal = ($0.skippedTotal ?? 0) + skipped }
            $0.lastSuccess = date
            $0.lastAttempt = date
            $0.lastFailure = nil
            $0.lastCount = count
        }
    }

    public func recordFailure(stream: String, at date: Date, failure: SyncFailure) {
        mutate(stream) {
            $0.lastAttempt = date
            $0.lastFailure = failure
        }
    }

    public func reset() {
        lock.lock()
        defer { lock.unlock() }
        status = SyncStatus()
        persistLocked()
    }

    private func mutate(_ stream: String, _ change: (inout StreamStatus) -> Void) {
        lock.lock()
        defer { lock.unlock() }
        var entry = status.streams[stream] ?? StreamStatus()
        change(&entry)
        status.streams[stream] = entry
        persistLocked()
    }

    private func persistLocked() {
        // Status is informational; a failed write must not break syncing.
        if let data = try? PayloadCoding.makeEncoder().encode(status) {
            try? AtomicFile.write(data, to: fileURL)
        }
    }
}
