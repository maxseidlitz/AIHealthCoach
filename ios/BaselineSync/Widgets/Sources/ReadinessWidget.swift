import BaselineCore
import SwiftUI
import WidgetKit

/// "Klein: Readiness" and "Mittel: Readiness und Kernwerte" (docs/design/2026-12-redesign/Widgets.png).
/// https://developer.apple.com/documentation/widgetkit/staticconfiguration
struct ReadinessWidget: Widget {
    static let kind = "app.baseline.widget.readiness"

    var body: some WidgetConfiguration {
        StaticConfiguration(kind: Self.kind, provider: SummaryProvider()) { entry in
            ReadinessWidgetView(entry: entry)
        }
        .configurationDisplayName("Readiness")
        .description("Readiness von heute, im mittleren Format mit HRV, Ruhepuls und Schlaf.")
        .supportedFamilies([.systemSmall, .systemMedium])
    }
}

struct ReadinessWidgetView: View {
    @Environment(\.widgetFamily) private var family
    let entry: SummaryEntry

    var body: some View {
        SystemWidgetContainer(entry: entry, title: "Readiness", target: .heute) { summary, asOf in
            if family == .systemMedium {
                ReadinessMediumView(summary: summary, asOf: asOf)
            } else {
                ReadinessSmallView(summary: summary, asOf: asOf)
            }
        }
    }
}

struct ReadinessSmallView: View {
    let summary: WidgetSummary
    let asOf: String?

    var body: some View {
        let tier = WidgetFormatter.tier(of: summary)
        VStack(alignment: .leading, spacing: 0) {
            HeaderRow(title: "Readiness", asOf: asOf)
            Spacer(minLength: 6)
            ReadinessRing(value: summary.readiness, tier: tier, diameter: 72, lineWidth: 7, fontSize: 22)
            Spacer(minLength: 6)
            Text(tier.title)
                .font(.system(size: 15, weight: .semibold))
                .foregroundStyle(Theme.ink)
                .lineLimit(1)
                .minimumScaleFactor(0.8)
            if let line = summary.briefLine {
                Text(line)
                    .font(.system(size: 12))
                    .foregroundStyle(Theme.mut)
                    .lineLimit(1)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
    }
}

struct ReadinessMediumView: View {
    let summary: WidgetSummary
    let asOf: String?

    var body: some View {
        let tier = WidgetFormatter.tier(of: summary)
        let hrv = WidgetFormatter.hrvDelta(summary)
        let rhr = WidgetFormatter.rhrDelta(summary)
        HStack(spacing: 16) {
            VStack(spacing: 6) {
                ReadinessRing(value: summary.readiness, tier: tier, diameter: 84, lineWidth: 8, fontSize: 24)
                Text(tier.title)
                    .font(.system(size: 12))
                    .foregroundStyle(Theme.mut)
                    .multilineTextAlignment(.center)
                    .lineLimit(2)
                    .minimumScaleFactor(0.8)
                if let asOf {
                    Text(asOf)
                        .font(.system(size: 10))
                        .monospacedDigit()
                        .foregroundStyle(Theme.mut)
                        .lineLimit(1)
                }
            }
            .frame(width: 100)
            Rectangle()
                .fill(Theme.line)
                .frame(width: 1)
            HStack(alignment: .top, spacing: 8) {
                MetricColumn(
                    label: "HRV", value: WidgetFormatter.integer(summary.hrvMs),
                    sub: hrv?.text, subColor: Theme.deltaColor(hrv))
                MetricColumn(
                    label: "Puls", value: WidgetFormatter.integer(summary.rhr),
                    sub: rhr?.text, subColor: Theme.deltaColor(rhr))
                MetricColumn(
                    label: "Schlaf", value: WidgetFormatter.hoursMinutes(summary.sleepH),
                    sub: WidgetFormatter.hoursMinutes(summary.sleepBaselineH).map { "Ø \($0)" },
                    subColor: Theme.mut)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

struct MetricColumn: View {
    let label: String
    let value: String?
    let sub: String?
    let subColor: Color

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            CaptionText(label)
            Text(value ?? "–")
                .font(.system(size: 20, weight: .bold))
                .monospacedDigit()
                .foregroundStyle(Theme.ink)
                .lineLimit(1)
                .minimumScaleFactor(0.7)
            Text(sub ?? " ")
                .font(.system(size: 11))
                .foregroundStyle(subColor)
                .lineLimit(1)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
