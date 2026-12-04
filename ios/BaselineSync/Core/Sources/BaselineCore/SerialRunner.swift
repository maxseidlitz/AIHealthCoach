import Foundation

/// Runs async operations strictly one after another (FIFO), even when enqueued concurrently.
public final class SerialRunner {
    private let lock = NSLock()
    private var tail: Task<Void, Never>?

    public init() {}

    private func enqueue(_ operation: @escaping () async -> Void) -> Task<Void, Never> {
        lock.lock()
        defer { lock.unlock() }
        let previous = tail
        let task = Task {
            await previous?.value
            await operation()
        }
        tail = task
        return task
    }

    public func run(_ operation: @escaping () async -> Void) async {
        await enqueue(operation).value
    }
}
