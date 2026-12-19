import BaselineCore
import SwiftUI
import WidgetKit

/// "Groß: Tagesplan mit Coach-Satz" (docs/design/2026-12-redesign/Widgets.png).
struct DayPlanWidget: Widget {
    static let kind = "app.baseline.widget.dayplan"

    var body: some WidgetConfiguration {
        StaticConfiguration(kind: Self.kind, provider: SummaryProvider()) { entry in
            SystemWidgetContainer(entry: entry, title: "Heute", target: .heute) { summary, asOf in
                DayPlanLargeView(summary: summary, asOf: asOf)
            }
        }
        .configurationDisplayName("Tagesplan")
        .description("Satz aus dem Briefing und die nächsten Einträge von heute.")
        .supportedFamilies([.systemLarge])
    }
}

struct DayPlanLargeView: View {
    let summary: WidgetSummary
    let asOf: String?

    var body: some View {
        let tier = WidgetFormatter.tier(of: summary)
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline) {
                CaptionText("Heute")
                Spacer(minLength: 0)
                HStack(spacing: 6) {
                    Text(summary.readiness.map(String.init) ?? "–")
                        .font(.system(size: 12, weight: .bold))
                        .monospacedDigit()
                        .foregroundStyle(Theme.color(for: tier))
                    Text("Readiness")
                        .font(.system(size: 12))
                        .foregroundStyle(Theme.mut)
                }
            }
            if let line = summary.briefLine {
                Text(line)
                    .font(.system(size: 14))
                    .foregroundStyle(Theme.ink2)
                    .lineLimit(3)
            }
            VStack(alignment: .leading, spacing: 0) {
                if summary.next.isEmpty {
                    row(time: nil, text: "Heute steht nichts mehr an.", muted: true)
                } else {
                    ForEach(Array(summary.next.enumerated()), id: \.offset) { _, item in
                        row(time: item.time, text: NextItemText.line(item), muted: false)
                    }
                }
            }
            Spacer(minLength: 0)
            HStack {
                if let progress = WidgetFormatter.planProgress(summary.plan) {
                    ProgressLine(text: progress)
                }
                Spacer(minLength: 0)
                if let asOf {
                    Text(asOf)
                        .font(.system(size: 11))
                        .monospacedDigit()
                        .foregroundStyle(Theme.mut)
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    /// Time column (44 pt) + title, divider line on top (as `.li` in the design).
    private func row(time: String?, text: String, muted: Bool) -> some View {
        VStack(spacing: 0) {
            Rectangle()
                .fill(Theme.line)
                .frame(height: 1)
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(time ?? "")
                    .font(.system(size: 13))
                    .monospacedDigit()
                    .foregroundStyle(Theme.mut)
                    .frame(width: 44, alignment: .leading)
                Text(text)
                    .font(.system(size: 14))
                    .foregroundStyle(muted ? Theme.mut : Theme.ink)
                    .lineLimit(1)
                Spacer(minLength: 0)
            }
            .padding(.vertical, 9)
        }
    }
}
