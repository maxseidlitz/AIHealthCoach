import SwiftUI
import WidgetKit

/// Entry point of the widget extension. Data: GET /widget/summary (ADR 0009, docs/setup-widgets.md).
/// https://developer.apple.com/documentation/swiftui/widgetbundle
@main
struct BaselineWidgetBundle: WidgetBundle {
    var body: some Widget {
        ReadinessWidget()
        NextWidget()
        DayPlanWidget()
        LockScreenWidget()
    }
}
