import Foundation

public enum StoreError: Error, Equatable {
    case invalidKey
}

/// Persists opaque anchor data (an archived HKQueryAnchor) per stream key. Keys: letters, digits, `.`, `_`, `-`.
public protocol AnchorStore: AnyObject {
    func load(key: String) throws -> Data?
    func save(_ data: Data, key: String) throws
    func remove(key: String) throws
}

func isValidStoreKey(_ key: String) -> Bool {
    guard !key.isEmpty, key.count <= 64, !key.hasPrefix(".") else { return false }
    return key.unicodeScalars.allSatisfy { s in
        (s.value < 128) && (CharacterSet.alphanumerics.contains(s) || s == "." || s == "_" || s == "-")
    }
}

enum AtomicFile {
    static func write(_ data: Data, to url: URL) throws {
        try FileManager.default.createDirectory(
            at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        #if os(iOS)
        // Readable after the first unlock so background delivery works while the device is locked.
        try data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        #else
        try data.write(to: url, options: .atomic)
        #endif
    }
}

public final class FileAnchorStore: AnchorStore {
    private let directory: URL
    private let lock = NSLock()

    public init(directory: URL) {
        self.directory = directory
    }

    private func url(for key: String) throws -> URL {
        guard isValidStoreKey(key) else { throw StoreError.invalidKey }
        return directory.appendingPathComponent("anchor-\(key).bin")
    }

    public func load(key: String) throws -> Data? {
        let u = try url(for: key)
        lock.lock()
        defer { lock.unlock() }
        guard FileManager.default.fileExists(atPath: u.path) else { return nil }
        return try Data(contentsOf: u)
    }

    public func save(_ data: Data, key: String) throws {
        let u = try url(for: key)
        lock.lock()
        defer { lock.unlock() }
        try AtomicFile.write(data, to: u)
    }

    public func remove(key: String) throws {
        let u = try url(for: key)
        lock.lock()
        defer { lock.unlock() }
        if FileManager.default.fileExists(atPath: u.path) {
            try FileManager.default.removeItem(at: u)
        }
    }
}

public final class InMemoryAnchorStore: AnchorStore {
    private var storage: [String: Data] = [:]
    private let lock = NSLock()

    public init() {}

    public func load(key: String) throws -> Data? {
        guard isValidStoreKey(key) else { throw StoreError.invalidKey }
        lock.lock()
        defer { lock.unlock() }
        return storage[key]
    }

    public func save(_ data: Data, key: String) throws {
        guard isValidStoreKey(key) else { throw StoreError.invalidKey }
        lock.lock()
        defer { lock.unlock() }
        storage[key] = data
    }

    public func remove(key: String) throws {
        guard isValidStoreKey(key) else { throw StoreError.invalidKey }
        lock.lock()
        defer { lock.unlock() }
        storage[key] = nil
    }
}
