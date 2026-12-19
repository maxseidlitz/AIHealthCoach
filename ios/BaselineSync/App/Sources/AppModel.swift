import BaselineCore
import Foundation
import UIKit
import WidgetKit

/// View model for onboarding + status. No health values, URLs or tokens are kept after saving.
@MainActor
final class AppModel: ObservableObject {
    @Published private(set) var isConfigured: Bool
    @Published private(set) var status: SyncStatus
    @Published private(set) var isSyncing = false
    @Published var errorMessage: String?
    @Published private(set) var hasWidgetToken: Bool
    @Published private(set) var widgetMessage: String?

    private let env = AppEnvironment.shared
    private var observer: NSObjectProtocol?

    init() {
        isConfigured = env.settings.load() != nil
        hasWidgetToken = WidgetTokenStore.read() != nil
        status = env.status.snapshot()
        // The model lives as long as the app (@StateObject of the App), so the observer is never removed.
        observer = NotificationCenter.default.addObserver(
            forName: .syncStatusChanged, object: nil, queue: .main
        ) { [weak self] _ in
            Task { @MainActor in self?.status = AppEnvironment.shared.status.snapshot() }
        }
    }

    func connect(urlString: String, token: String) async {
        errorMessage = nil
        let config: ServerConfig
        do {
            config = try ServerConfig.validate(urlString: urlString, token: token)
        } catch let error as ServerConfigError {
            errorMessage = Self.message(for: error)
            return
        } catch {
            errorMessage = "Eingabe ungültig."
            return
        }
        guard HealthKitClient.isAvailable else {
            errorMessage = "Health-Daten sind auf diesem Gerät nicht verfügbar."
            return
        }
        do {
            try env.settings.save(config)
        } catch {
            errorMessage = "Das Token konnte nicht im Schlüsselbund gespeichert werden."
            return
        }
        do {
            try await HealthKitClient().requestAuthorization()
        } catch {
            // Not configured yet: keep the user on the onboarding screen with a visible message.
            env.settings.clear()
            errorMessage = "Die Health-Berechtigung konnte nicht angefragt werden. Bitte erneut versuchen."
            return
        }
        isConfigured = true
        reloadWidgets()
        env.coordinator.startObserving()
        AppEnvironment.scheduleRefresh(after: 3600)
        await syncNow()
    }

    func syncNow() async {
        guard !isSyncing else { return }
        isSyncing = true
        await env.coordinator.syncAll()
        status = env.status.snapshot()
        isSyncing = false
    }

    /// Removes server settings, anchors and status (next setup starts with a fresh 60-day backfill).
    func reset() {
        env.coordinator.stopObserving()
        env.settings.clear()
        env.coordinator.resetAnchorsAndStatus()
        // Widgets: token and the last summary (health values) go too.
        WidgetTokenStore.delete()
        try? SharedSettings.snapshotStore()?.clear()
        hasWidgetToken = false
        widgetMessage = nil
        reloadWidgets()
        status = env.status.snapshot()
        isConfigured = false
    }

    // MARK: Widgets (M10, ADR 0009)

    /// Validates against the saved server URL and stores the token in the shared Keychain group.
    /// Returns `true` only when the token was stored (the caller clears its input field then).
    @discardableResult
    func saveWidgetToken(_ token: String) -> Bool {
        guard let server = env.settings.load() else {
            widgetMessage = "Erst die Verbindung zum Server einrichten."
            return false
        }
        let config: WidgetConfig
        do {
            config = try WidgetConfig.validate(urlString: server.baseURL.absoluteString, token: token)
        } catch let error as ServerConfigError {
            widgetMessage = Self.message(for: error)
            return false
        } catch {
            widgetMessage = "Eingabe ungültig."
            return false
        }
        do {
            try WidgetTokenStore.write(config.token)
        } catch {
            widgetMessage = "Das Widget-Token konnte nicht im Schlüsselbund gespeichert werden."
            return false
        }
        hasWidgetToken = true
        widgetMessage = "Widget-Token gespeichert."
        reloadWidgets()
        return true
    }

    func removeWidgetToken() {
        WidgetTokenStore.delete()
        try? SharedSettings.snapshotStore()?.clear()
        hasWidgetToken = false
        widgetMessage = "Widget-Token entfernt."
        reloadWidgets()
    }

    /// Asks WidgetKit to rebuild all timelines (the providers fetch again).
    /// https://developer.apple.com/documentation/widgetkit/widgetcenter/reloadalltimelines()
    func reloadWidgets() {
        WidgetCenter.shared.reloadAllTimelines()
    }

    /// Widget tap: `baseline://open?view=heute|plaene` -> `<server>/#<view>` in Safari.
    /// https://developer.apple.com/documentation/swiftui/view/onopenurl(perform:)
    func openDeepLink(_ url: URL) {
        guard let view = WidgetConfig.view(fromDeepLink: url), let server = env.settings.load() else { return }
        // Only the (already validated) base URL is used here; no token is involved.
        UIApplication.shared.open(WidgetConfig.pwaURL(base: server.baseURL, view: view))
    }

    private static func message(for error: ServerConfigError) -> String {
        switch error {
        case .invalidURL: return "Die Server-URL ist ungültig."
        case .insecureScheme: return "Bitte https:// verwenden (http nur für localhost)."
        case .emptyToken: return "Bitte das Token eintragen."
        case .invalidToken: return "Das Token enthält ungültige Zeichen."
        }
    }
}
