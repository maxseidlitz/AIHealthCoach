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
