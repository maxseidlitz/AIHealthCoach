import BaselineCore
import Foundation
import WidgetKit

/// One timeline entry for all Baseline widgets. Never log its content (health values).
struct SummaryEntry: TimelineEntry {
    enum Content {
        /// No server URL or widget token in the app yet.
        case unconfigured
        /// Fetch failed and there is no snapshot to fall back to.
        case unavailable(WidgetFetchError)
        /// `asOf` ("Stand HH:MM", "Stand gestern HH:MM") is set for fallback, stale or previous-day data.
        case summary(WidgetSummary, asOf: String?)
    }

    let date: Date
    let content: Content
    var isPlaceholder = false

    /// Example data from the design (docs/design/2026-12-redesign/Widgets.html), shown redacted
    /// while WidgetKit has no real entry and in the widget gallery.
    static func sample(date: Date, placeholder: Bool) -> SummaryEntry {
        let summary = WidgetSummary(
            generatedAt: date, date: "2026-12-04", dataState: .ok, readiness: 26, readinessLabel: "low",
            hrvMs: 41, hrvBaseline: 49, rhr: 58, rhrBaseline: 55, sleepH: 6.2, sleepBaselineH: 7.25,
            briefLine: "Heute locker bleiben: Zone-2-Lauf statt Intervallen.",
            plan: WidgetPlanProgress(done: 1, total: 2),
            next: [
                WidgetNextItem(time: "17:30", title: "Lockerer Lauf, Zone 2", kind: .plan, type: "training"),
                WidgetNextItem(time: "18:15", title: "1 Min Atmung", kind: .healthCheck, type: "wellness"),
                WidgetNextItem(time: "22:30", title: "Bildschirm aus", kind: .plan, type: "wellness"),
            ])
        return SummaryEntry(date: date, content: .summary(summary, asOf: nil), isPlaceholder: placeholder)
    }
}

/// Shared by all widget kinds.
/// https://developer.apple.com/documentation/widgetkit/timelineprovider
struct SummaryProvider: TimelineProvider {
    func placeholder(in context: Context) -> SummaryEntry {
        SummaryEntry.sample(date: Date(), placeholder: true)
    }

    /// Quick answer from the stored snapshot (no network), example data in the widget gallery.
    func getSnapshot(in context: Context, completion: @escaping (SummaryEntry) -> Void) {
        let now = Date()
        if context.isPreview {
            completion(SummaryEntry.sample(date: now, placeholder: false))
            return
        }
        completion(SummaryDataSource.cachedEntry(now: now))
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<SummaryEntry>) -> Void) {
        Task {
            let timeline = await SummaryDataSource.timeline(now: Date())
            completion(timeline)
        }
    }
}

/// Loads config, fetches `GET /widget/summary`, keeps the snapshot and builds the timeline.
enum SummaryDataSource {
    static let policy = WidgetRefreshPolicy()
    /// All widget kinds ask at about the same time; a snapshot this young is reused instead of fetching again.
    static let reuseWindow: TimeInterval = 120

    static func cachedEntry(now: Date) -> SummaryEntry {
        guard SharedSettings.widgetConfig() != nil else {
            return SummaryEntry(date: now, content: .unconfigured)
        }
        guard let snapshot = SharedSettings.snapshotStore()?.load() else {
            return SummaryEntry.sample(date: now, placeholder: true)
        }
        return entry(for: snapshot, at: now, fromFallback: false)
    }

    static func timeline(now: Date) async -> Timeline<SummaryEntry> {
        guard let config = SharedSettings.widgetConfig() else {
            // The app reloads all timelines when the token is saved; the timer is only a safety net.
            return Timeline(
                entries: [SummaryEntry(date: now, content: .unconfigured)],
                policy: .after(policy.nextRefresh(after: now, succeeded: false)))
        }
        let store = SharedSettings.snapshotStore()
        let cached = store?.load()
        if let cached {
            let age = now.timeIntervalSince(cached.fetchedAt)
            if age >= 0, age < reuseWindow {
                return makeTimeline(snapshot: cached, now: now, fromFallback: false, succeeded: true)
            }
        }
        do {
            let summary = try await WidgetClient().fetch(config: config)
            let snapshot = WidgetSnapshot(summary: summary, fetchedAt: now)
            try? store?.save(snapshot)
            return makeTimeline(snapshot: snapshot, now: now, fromFallback: false, succeeded: true)
        } catch {
            if let cached {
                return makeTimeline(snapshot: cached, now: now, fromFallback: true, succeeded: false)
            }
            let reason = error as? WidgetFetchError ?? .network
            return Timeline(
                entries: [SummaryEntry(date: now, content: .unavailable(reason))],
                policy: .after(policy.nextRefresh(after: now, succeeded: false)))
        }
    }

    /// Entry now, plus an entry at the moment the data turns stale (in case iOS delays the next refresh).
    static func makeTimeline(
        snapshot: WidgetSnapshot, now: Date, fromFallback: Bool, succeeded: Bool
    ) -> Timeline<SummaryEntry> {
        var entries = [entry(for: snapshot, at: now, fromFallback: fromFallback)]
        let staleAt = snapshot.fetchedAt.addingTimeInterval(policy.staleAfter + 1)
        if staleAt > now {
            entries.append(entry(for: snapshot, at: staleAt, fromFallback: fromFallback))
        }
        return Timeline(entries: entries, policy: .after(policy.nextRefresh(after: now, succeeded: succeeded)))
    }

    /// "Stand …" when the data comes from the fallback, is stale or belongs to an earlier day ("Stand gestern
    /// HH:MM"); `next` only keeps the items still ahead at `date` (also for fresh data).
    static func entry(for snapshot: WidgetSnapshot, at date: Date, fromFallback: Bool) -> SummaryEntry {
        let stale = policy.isStale(fetchedAt: snapshot.fetchedAt, now: date)
        let otherDay = snapshot.summary.date != WidgetFormatter.localDay(date)
        let asOf = (fromFallback || stale || otherDay)
            ? WidgetFormatter.asOf(fetchedAt: snapshot.fetchedAt, now: date) : nil
        var summary = snapshot.summary
        summary.next = WidgetFormatter.upcoming(summary.next, summaryDate: summary.date, now: date)
        return SummaryEntry(date: date, content: .summary(summary, asOf: asOf))
    }
}
