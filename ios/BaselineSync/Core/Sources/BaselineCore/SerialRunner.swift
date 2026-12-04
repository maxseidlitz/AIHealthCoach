import Foundation

/// Runs async operations strictly one after another (FIFO), even when enqueued concurrently.
/// Waiting callers are kept in a queue that shrinks as operations finish (no ever-growing task chain);
/// an operation runs in the caller's task, so cancelling the caller cancels the operation.
public final class SerialRunner {
    private let lock = NSLock()
    private var busy = false
    private var waiters: [CheckedContinuation<Void, Never>] = []

    public init() {}

    private func acquire() async {
        await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
            lock.lock()
            if busy {
                waiters.append(continuation)
                lock.unlock()
            } else {
                busy = true
                lock.unlock()
                continuation.resume()
            }
        }
    }

    private func release() {
        lock.lock()
        if waiters.isEmpty {
            busy = false
            lock.unlock()
        } else {
            let next = waiters.removeFirst()
            lock.unlock()
            next.resume()
        }
    }

    public func run(_ operation: () async -> Void) async {
        await acquire()
        await operation()
        release()
    }
}
