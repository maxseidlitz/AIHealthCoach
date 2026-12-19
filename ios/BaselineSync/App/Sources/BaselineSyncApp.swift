import SwiftUI
import UIKit

/// HKObserverQuery registration and the BGTask handler must be set up during launch, hence the app delegate.
final class AppDelegate: NSObject, UIApplicationDelegate {
    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil
    ) -> Bool {
        let env = AppEnvironment.shared
        env.registerBackgroundTask()
        if HealthKitClient.isAvailable, env.settings.load() != nil {
            env.coordinator.startObserving()
        }
        return true
    }
}

@main
struct BaselineSyncApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @StateObject private var model = AppModel()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            Group {
                if model.isConfigured {
                    StatusView(model: model)
                } else {
                    OnboardingView(model: model)
                }
            }
            // Widget taps (baseline://open?view=…, scheme registered in Info.plist CFBundleURLTypes).
            .onOpenURL { url in model.openDeepLink(url) }
        }
        .onChange(of: scenePhase) { _, phase in
            guard model.isConfigured else { return }
            if phase == .background {
                AppEnvironment.scheduleRefresh(after: 3600)
            } else if phase == .active {
                Task { await model.syncNow() }
            }
        }
    }
}
