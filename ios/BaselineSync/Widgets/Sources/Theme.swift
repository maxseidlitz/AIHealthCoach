import BaselineCore
import SwiftUI
import WidgetKit

/// Design tokens from web/src/styles.css, as used in docs/design/2026-12-redesign/Widgets.html.
enum Theme {
    static let card = Color(hex: 0x151C26)
    static let line = Color(hex: 0x232C39)
    static let track = Color(hex: 0x252F3D)
    static let ink = Color(hex: 0xE8ECF1)
    static let ink2 = Color(hex: 0xC9D1DB)
    static let mut = Color(hex: 0x9AA4B2)
    static let teal = Color(hex: 0x5EEAD4)
    static let amber = Color(hex: 0xFBBF24)

    /// Same mapping as `READY` in web/src/screens/Heute.tsx.
    static func color(for tier: ReadinessTier) -> Color {
        switch tier {
        case .good: return teal
        case .limited, .low: return amber
        case .none: return mut
        }
    }

    static func deltaColor(_ delta: WidgetDelta?) -> Color {
        delta?.isWorse == true ? amber : mut
    }
}

extension Color {
    /// `0xRRGGBB` in sRGB.
    init(hex: UInt32) {
        self.init(
            .sRGB,
            red: Double((hex >> 16) & 0xFF) / 255,
            green: Double((hex >> 8) & 0xFF) / 255,
            blue: Double(hex & 0xFF) / 255,
            opacity: 1)
    }
}

/// Small uppercase caption (`.lbl` in the design).
struct CaptionText: View {
    let text: String

    init(_ text: String) {
        self.text = text
    }

    var body: some View {
        Text(text.uppercased())
            .font(.system(size: 10, weight: .semibold))
            .tracking(0.8)
            .foregroundStyle(Theme.mut)
            .lineLimit(1)
    }
}

/// Caption on the left, "Stand HH:MM" on the right when the data is not fresh.
struct HeaderRow: View {
    let title: String
    let asOf: String?

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            CaptionText(title)
            Spacer(minLength: 0)
            if let asOf {
                Text(asOf)
                    .font(.system(size: 10))
                    .monospacedDigit()
                    .foregroundStyle(Theme.mut)
                    .lineLimit(1)
            }
        }
    }
}

/// Readiness ring: track + coloured arc (0–100), number in the middle.
struct ReadinessRing: View {
    let value: Int?
    let tier: ReadinessTier
    let diameter: CGFloat
    let lineWidth: CGFloat
    let fontSize: CGFloat

    private var fraction: CGFloat {
        guard let value else { return 0 }
        return CGFloat(min(max(value, 0), 100)) / 100
    }

    var body: some View {
        ZStack {
            Circle()
                .stroke(Theme.track, lineWidth: lineWidth)
            if value != nil {
                Circle()
                    .trim(from: 0, to: fraction)
                    .stroke(Theme.color(for: tier), style: StrokeStyle(lineWidth: lineWidth, lineCap: .round))
                    .rotationEffect(.degrees(-90))
            }
            Text(value.map(String.init) ?? "–")
                .font(.system(size: fontSize, weight: .bold))
                .monospacedDigit()
                .foregroundStyle(Theme.ink)
        }
        // The stroke is centred on the path: inset by half the line width to stay inside `diameter`.
        .padding(lineWidth / 2)
        .frame(width: diameter, height: diameter)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(value.map { "Readiness \($0) von 100" } ?? "Readiness: keine Daten")
    }
}

/// Empty and error states (no data to show).
struct MessageView: View {
    let title: String
    let text: String

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            CaptionText(title)
            Spacer(minLength: 0)
            Text(text)
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(Theme.ink)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
    }

    static let unconfiguredText = "Widget-Token in der App eintragen"

    static func text(for error: WidgetFetchError) -> String {
        switch error {
        case .unauthorized: return "Widget-Token abgelehnt – in der App neu eintragen"
        case .notConfigured: return "Widget auf dem Server nicht eingerichtet"
        case .network: return "Server nicht erreichbar – Tailscale an?"
        case .redirected, .server, .invalidResponse: return "Serverfehler – neuer Versuch folgt"
        case .unsupportedSchema: return "App aktualisieren"
        }
    }
}

/// Common frame for the home-screen widgets: states, tap target, redaction and dark card background.
struct SystemWidgetContainer<Content: View>: View {
    let entry: SummaryEntry
    let title: String
    let target: WidgetView
    let content: (WidgetSummary, String?) -> Content

    init(
        entry: SummaryEntry, title: String, target: WidgetView,
        @ViewBuilder content: @escaping (WidgetSummary, String?) -> Content
    ) {
        self.entry = entry
        self.title = title
        self.target = target
        self.content = content
    }

    var body: some View {
        Group {
            switch entry.content {
            case .unconfigured:
                MessageView(title: title, text: MessageView.unconfiguredText)
            case .unavailable(let error):
                MessageView(title: title, text: MessageView.text(for: error))
            case .summary(let summary, let asOf):
                content(summary, asOf)
                    // https://developer.apple.com/documentation/swiftui/view/widgeturl(_:)
                    .widgetURL(WidgetConfig.deepLink(target))
            }
        }
        .redacted(reason: entry.isPlaceholder ? .placeholder : [])
        // https://developer.apple.com/documentation/swiftui/view/containerbackground(_:for:)
        .containerBackground(Theme.card, for: .widget)
    }
}
