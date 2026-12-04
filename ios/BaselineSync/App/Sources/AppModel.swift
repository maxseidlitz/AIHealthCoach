import BaselineCore
import Foundation

/// View model for onboarding + status. No health values, URLs or tokens are kept after saving.
@MainActor
final class AppModel: ObservableObject {
    @Published private(set) var isConfigured: Bool
    @Published private(set) var status: SyncStatus
    @Published private(set) var isSyncing = false
    @Published var errorMessage: String?

    private let env = AppEnvironment.shared
    private var observer: NSObjectProtocol?

    init() {
        isConfigured = env.settings.load() != nil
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
        status = env.status.snapshot()
        isConfigured = false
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
