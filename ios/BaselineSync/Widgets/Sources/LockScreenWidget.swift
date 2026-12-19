import BaselineCore
import SwiftUI
import WidgetKit

/// "Sperrbildschirm rund" and "Sperrbildschirm rechteckig" (docs/design/2026-12-redesign/Widgets.png).
/// The system tints lock-screen widgets; only hierarchy (primary/secondary) is set here.
/// https://developer.apple.com/documentation/widgetkit/creating-accessory-widgets-and-watch-complications
struct LockScreenWidget: Widget {
    static let kind = "app.baseline.widget.lockscreen"

    var body: some WidgetConfiguration {
        StaticConfiguration(kind: Self.kind, provider: SummaryProvider()) { entry in
            LockScreenWidgetView(entry: entry)
        }
        .configurationDisplayName("Readiness (Sperrbildschirm)")
        .description("Readiness, HRV, Schlaf und der nächste Eintrag auf dem Sperrbildschirm.")
        .supportedFamilies([.accessoryCircular, .accessoryRectangular])
    }
}

struct LockScreenWidgetView: View {
    @Environment(\.widgetFamily) private var family
    let entry: SummaryEntry

    var body: some View {
        Group {
            if family == .accessoryCircular {
                circular
            } else {
                rectangular
            }
        }
        // Health values are hidden while the iPhone is locked (redacted by the system).
        // https://developer.apple.com/documentation/swiftui/view/privacysensitive(_:)
        .privacySensitive()
        .widgetURL(WidgetConfig.deepLink(.heute))
        .redacted(reason: entry.isPlaceholder ? .placeholder : [])
        // https://developer.apple.com/documentation/widgetkit/accessorywidgetbackground
        .containerBackground(for: .widget) {
            AccessoryWidgetBackground()
        }
    }

    private var summary: WidgetSummary? {
        if case .summary(let summary, _) = entry.content { return summary }
        return nil
    }

    private var asOf: String? {
        if case .summary(_, let asOf) = entry.content { return asOf }
        return nil
    }

    // https://developer.apple.com/documentation/swiftui/gauge
    private var circular: some View {
        let value = summary?.readiness
        return Gauge(value: Double(min(max(value ?? 0, 0), 100)), in: 0...100) {
            Text("Readiness")
        } currentValueLabel: {
            Text(value.map(String.init) ?? "–")
                .monospacedDigit()
        }
        .gaugeStyle(.accessoryCircularCapacity)
        .accessibilityLabel(value.map { "Readiness \($0) von 100" } ?? "Readiness: keine Daten")
    }

    private var rectangular: some View {
        VStack(alignment: .leading, spacing: 1) {
            if let summary {
                Text("Readiness \(summary.readiness.map(String.init) ?? "–")")
                    .font(.system(size: 13, weight: .bold))
                    .monospacedDigit()
                if let line = WidgetFormatter.lockScreenLine(summary) {
                    Text(line)
                        .font(.system(size: 12))
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                }
                if let asOf {
                    Text(asOf)
                        .font(.system(size: 12))
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                } else if let item = summary.next.first {
                    Text("\(item.time) \(NextItemText.title(item))")
                        .font(.system(size: 12))
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                }
            } else {
                Text("Baseline")
                    .font(.system(size: 13, weight: .bold))
                Text(message)
                    .font(.system(size: 12))
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
            }
        }
        .lineLimit(1)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var message: String {
        switch entry.content {
        case .unconfigured: return MessageView.unconfiguredText
        case .unavailable(let error): return MessageView.text(for: error)
        case .summary: return ""
        }
    }
}
