import BaselineCore
import SwiftUI
import WidgetKit

/// "Klein: nächster Plan" (docs/design/2026-12-redesign/Widgets.png).
struct NextWidget: Widget {
    static let kind = "app.baseline.widget.next"

    var body: some WidgetConfiguration {
        StaticConfiguration(kind: Self.kind, provider: SummaryProvider()) { entry in
            SystemWidgetContainer(entry: entry, title: "Als Nächstes", target: .plaene) { summary, asOf in
                NextSmallView(summary: summary, asOf: asOf)
            }
        }
        .configurationDisplayName("Als Nächstes")
        .description("Der nächste offene Eintrag aus deinem Plan oder Health-Check.")
        .supportedFamilies([.systemSmall])
    }
}

enum NextItemText {
    /// Health checks show "Health-Check" as title and the check name below (as in the design).
    static func title(_ item: WidgetNextItem) -> String {
        item.kind == .healthCheck ? "Health-Check" : item.title
    }

    static func subtitle(_ item: WidgetNextItem) -> String? {
        item.kind == .healthCheck ? item.title : nil
    }

    /// One-line form for lists: "Health-Check, 1 Min Atmung".
    static func line(_ item: WidgetNextItem) -> String {
        item.kind == .healthCheck ? "Health-Check, \(item.title)" : item.title
    }
}

struct NextSmallView: View {
    let summary: WidgetSummary
    let asOf: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HeaderRow(title: "Als Nächstes", asOf: asOf)
            Spacer(minLength: 6)
            if let item = summary.next.first {
                VStack(alignment: .leading, spacing: 1) {
                    Text(item.time)
                        .font(.system(size: 13))
                        .monospacedDigit()
                        .foregroundStyle(Theme.mut)
                    Text(NextItemText.title(item))
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(Theme.ink)
                        .lineLimit(2)
                    if let sub = NextItemText.subtitle(item) {
                        Text(sub)
                            .font(.system(size: 12))
                            .foregroundStyle(Theme.mut)
                            .lineLimit(1)
                    }
                }
            } else {
                Text("Heute steht nichts mehr an.")
                    .font(.system(size: 15, weight: .semibold))
                    .foregroundStyle(Theme.ink)
                    .lineLimit(2)
            }
            Spacer(minLength: 6)
            if let progress = WidgetFormatter.planProgress(summary.plan) {
                ProgressLine(text: progress)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
    }
}

/// Teal dot + "1 von 2 erledigt".
struct ProgressLine: View {
    let text: String

    var body: some View {
        HStack(spacing: 6) {
            Circle()
                .fill(Theme.teal)
                .frame(width: 7, height: 7)
            Text(text)
                .font(.system(size: 12))
                .foregroundStyle(Theme.teal)
                .lineLimit(1)
        }
    }
}
