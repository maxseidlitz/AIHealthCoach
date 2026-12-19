import Foundation

/// Colour role of the readiness ring (tokens in web/src/styles.css, see docs/design/2026-12-redesign/Widgets.html).
public enum ReadinessTier: String, Equatable, CaseIterable {
    case good
    case limited
    case low
    case none

    /// German label, same texts as `READY` in web/src/screens/Heute.tsx.
    public var title: String {
        switch self {
        case .good: return "Gut erholt"
        case .limited: return "Eingeschränkt erholt"
        case .low: return "Wenig erholt"
        case .none: return "Keine Daten"
        }
    }
}

/// A difference to the personal baseline, e.g. "↓ 8". `isWorse` drives the warning colour.
public struct WidgetDelta: Equatable {
    public let text: String
    public let isWorse: Bool

    public init(text: String, isWorse: Bool) {
        self.text = text
        self.isWorse = isWorse
    }
}

public enum WidgetFormatter {
    // Must stay identical to the server's `readiness_label` (server/app/api/overview.py).
    public static func tier(for label: String?) -> ReadinessTier {
        switch label {
        case "good": return .good
        case "limited": return .limited
        case "low": return .low
        default: return .none
        }
    }

    public static func tier(of summary: WidgetSummary) -> ReadinessTier {
        tier(for: summary.readinessLabel)
    }

    /// Rounded difference value − baseline: "↓ 8", "↑ 3", "± 0". `nil` if either side is missing.
    public static func delta(value: Double?, baseline: Double?, higherIsWorse: Bool) -> WidgetDelta? {
        guard let v = value, let b = baseline, v.isFinite, b.isFinite else { return nil }
        let diff = Int((v - b).rounded())
        if diff == 0 { return WidgetDelta(text: "± 0", isWorse: false) }
        let arrow = diff < 0 ? "↓" : "↑"
        return WidgetDelta(text: "\(arrow) \(abs(diff))", isWorse: higherIsWorse ? diff > 0 : diff < 0)
    }

    /// HRV below the baseline is worse.
    public static func hrvDelta(_ s: WidgetSummary) -> WidgetDelta? {
        delta(value: s.hrvMs, baseline: s.hrvBaseline, higherIsWorse: false)
    }

    /// Resting heart rate above the baseline is worse.
    public static func rhrDelta(_ s: WidgetSummary) -> WidgetDelta? {
        delta(value: s.rhr, baseline: s.rhrBaseline, higherIsWorse: true)
    }

    /// Whole number, e.g. 41.4 -> "41". `nil` for missing / non-finite values.
    public static func integer(_ value: Double?) -> String? {
        guard let v = value, v.isFinite else { return nil }
        return String(Int(v.rounded()))
    }

    /// Hours as H:MM, e.g. 6.2 -> "6:12", 7.25 -> "7:15".
    public static func hoursMinutes(_ hours: Double?) -> String? {
        guard let h = hours, h.isFinite, h >= 0, h < 1_000 else { return nil }
        let total = Int((h * 60).rounded())
        let minutes = total % 60
        return "\(total / 60):" + (minutes < 10 ? "0\(minutes)" : "\(minutes)")
    }

    public static let berlin: TimeZone = TimeZone(identifier: "Europe/Berlin") ?? TimeZone(secondsFromGMT: 3600)!

    /// Local clock time HH:MM in Europe/Berlin.
    public static func clock(_ date: Date, timeZone: TimeZone = berlin) -> String {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = timeZone
        let c = cal.dateComponents([.hour, .minute], from: date)
        let h = c.hour ?? 0, m = c.minute ?? 0
        return (h < 10 ? "0\(h)" : "\(h)") + ":" + (m < 10 ? "0\(m)" : "\(m)")
    }

    /// "Stand 07:42" for the time the snapshot was fetched.
    public static func asOf(_ fetchedAt: Date, timeZone: TimeZone = berlin) -> String {
        "Stand \(clock(fetchedAt, timeZone: timeZone))"
    }

    /// "Stand 07:42" when fetched on the local day of `now`, "Stand gestern 07:42" for the day before,
    /// "Stand 3.12. 07:42" for anything older (or a fetch time after `now`'s day, e.g. clock changes).
    public static func asOf(fetchedAt: Date, now: Date, timeZone: TimeZone = berlin) -> String {
        let cal = calendar(timeZone)
        let time = clock(fetchedAt, timeZone: timeZone)
        let fetchedDay = cal.startOfDay(for: fetchedAt)
        let today = cal.startOfDay(for: now)
        if fetchedDay == today { return "Stand \(time)" }
        if let yesterday = cal.date(byAdding: .day, value: -1, to: today), fetchedDay == yesterday {
            return "Stand gestern \(time)"
        }
        let c = cal.dateComponents([.day, .month], from: fetchedAt)
        return "Stand \(c.day ?? 0).\(c.month ?? 0). \(time)"
    }

    /// Local calendar day `YYYY-MM-DD` (same format as `WidgetSummary.date`).
    public static func localDay(_ date: Date, timeZone: TimeZone = berlin) -> String {
        let c = calendar(timeZone).dateComponents([.year, .month, .day], from: date)
        let y = c.year ?? 0, m = c.month ?? 0, d = c.day ?? 0
        return "\(y)-" + (m < 10 ? "0\(m)" : "\(m)") + "-" + (d < 10 ? "0\(d)" : "\(d)")
    }

    /// The `next` items still ahead at `now`, mirroring the server rule ("ab jetzt", inclusive, minute
    /// precision, server/app/api/routes_widget.py `_next_items`):
    /// - summary of an earlier day: nothing is ahead any more -> `[]`;
    /// - summary of today: items with `time >= now` (HH:MM, local); an unparseable time is kept;
    /// - summary of a later day (device clock behind the server): all items.
    public static func upcoming(
        _ items: [WidgetNextItem], summaryDate: String, now: Date, timeZone: TimeZone = berlin
    ) -> [WidgetNextItem] {
        let today = localDay(now, timeZone: timeZone)
        // `YYYY-MM-DD` compares chronologically as a string.
        if summaryDate < today { return [] }
        if summaryDate > today { return items }
        let c = calendar(timeZone).dateComponents([.hour, .minute], from: now)
        let nowMinutes = (c.hour ?? 0) * 60 + (c.minute ?? 0)
        return items.filter { item in
            guard let minutes = minutesOfDay(item.time) else { return true }
            return minutes >= nowMinutes
        }
    }

    /// "17:30" -> 1050; `nil` unless strictly `HH:MM` within a day.
    static func minutesOfDay(_ hhmm: String) -> Int? {
        let parts = hhmm.split(separator: ":", omittingEmptySubsequences: false)
        guard parts.count == 2, parts[0].count == 2, parts[1].count == 2,
              parts.allSatisfy({ $0.allSatisfy(\.isASCII) && $0.allSatisfy(\.isNumber) }),
              let h = Int(parts[0]), let m = Int(parts[1]), (0..<24).contains(h), (0..<60).contains(m)
        else { return nil }
        return h * 60 + m
    }

    private static func calendar(_ timeZone: TimeZone) -> Calendar {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = timeZone
        return cal
    }

    /// Lock-screen line "HRV 41 · Schlaf 6:12"; missing parts are left out, `nil` if both are missing.
    public static func lockScreenLine(_ s: WidgetSummary) -> String? {
        var parts: [String] = []
        if let hrv = integer(s.hrvMs) { parts.append("HRV \(hrv)") }
        if let sleep = hoursMinutes(s.sleepH) { parts.append("Schlaf \(sleep)") }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    /// "1 von 2 erledigt"; `nil` when there is no plan for today.
    public static func planProgress(_ p: WidgetPlanProgress) -> String? {
        p.total > 0 ? "\(p.done) von \(p.total) erledigt" : nil
    }
}
