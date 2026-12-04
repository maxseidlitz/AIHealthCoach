import Foundation

/// Exponential backoff: base * 2^attempt, capped at `maxDelay`, with downward jitter of up to `jitterFraction`.
public struct RetryPolicy {
    public var baseDelay: TimeInterval
    public var maxDelay: TimeInterval
    public var jitterFraction: Double
    /// Returns a value in 0...1; injectable for tests.
    public var jitter: () -> Double

    public init(
        baseDelay: TimeInterval = 30,
        maxDelay: TimeInterval = 3600,
        jitterFraction: Double = 0.2,
        jitter: @escaping () -> Double = { Double.random(in: 0...1) }
    ) {
        self.baseDelay = baseDelay
        self.maxDelay = maxDelay
        self.jitterFraction = jitterFraction
        self.jitter = jitter
    }

    /// Delay before retry number `attempt` (0-based). Always within (0, maxDelay].
    public func delay(forAttempt attempt: Int) -> TimeInterval {
        let exponent = Double(min(max(attempt, 0), 20))
        let capped = min(baseDelay * pow(2, exponent), maxDelay)
        let j = min(max(jitter(), 0), 1)
        return capped * (1 - jitterFraction * j)
    }
}
