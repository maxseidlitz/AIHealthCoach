import Foundation

/// When the widget timeline asks for the next summary and when a stored snapshot counts as outdated.
public struct WidgetRefreshPolicy: Equatable {
    public var successInterval: TimeInterval
    public var failureInterval: TimeInterval
    public var staleAfter: TimeInterval

    public init(
        successInterval: TimeInterval = 30 * 60, failureInterval: TimeInterval = 15 * 60,
        staleAfter: TimeInterval = 3 * 60 * 60
    ) {
        self.successInterval = successInterval
        self.failureInterval = failureInterval
        self.staleAfter = staleAfter
    }

    public func nextRefresh(after now: Date, succeeded: Bool) -> Date {
        now.addingTimeInterval(succeeded ? successInterval : failureInterval)
    }

    /// Older than `staleAfter` (strictly). A fetch time in the future (clock change) is not stale.
    public func isStale(fetchedAt: Date, now: Date) -> Bool {
        now.timeIntervalSince(fetchedAt) > staleAfter
    }
}
