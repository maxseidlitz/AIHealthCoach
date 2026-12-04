import BackgroundTasks
import BaselineCore
import Foundation

/// Wires the pieces together. Created once at launch (observers must be registered on every launch).
final class AppEnvironment {
    static let shared = AppEnvironment()

    /// Must be listed in Info.plist under BGTaskSchedulerPermittedIdentifiers.
    static let refreshTaskIdentifier = "app.baseline.sync.refresh"

    let settings: SettingsStore
    let status: StatusStore
    let coordinator: SyncCoordinator

    private init() {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Baseline", isDirectory: true)
        try? FileManager.default.createDirectory(at: support, withIntermediateDirectories: true)
        var excluded = URLResourceValues()
        excluded.isExcludedFromBackup = true   // sync state belongs to this device only
        var supportURL = support
        try? supportURL.setResourceValues(excluded)
        let settings = SettingsStore()
        self.settings = settings
        let status = StatusStore(fileURL: support.appendingPathComponent("status.json"))
        self.status = status
        coordinator = SyncCoordinator(
            client: HealthKitClient(),
            uploader: URLSessionUploader(),
            anchors: FileAnchorStore(directory: support),
            status: status,
            configProvider: { settings.load() },
            scheduleRetry: { delay in AppEnvironment.scheduleRefresh(after: delay) })
    }

    // MARK: Background refresh
    // https://developer.apple.com/documentation/backgroundtasks/bgtaskscheduler
    // https://developer.apple.com/documentation/backgroundtasks/bgapprefreshtaskrequest

    /// Call from application(_:didFinishLaunchingWithOptions:) before it returns.
    func registerBackgroundTask() {
        BGTaskScheduler.shared.register(forTaskWithIdentifier: Self.refreshTaskIdentifier, using: nil) { task in
            guard let task = task as? BGAppRefreshTask else { return }
            Self.scheduleRefresh(after: 3600)   // keep the chain going
            // Only this task calls setTaskCompleted, exactly once. Expiration cancels the structured sync
            // (SyncEngine checks cancellation between batches; URLSession cancels the running request).
            let work = Task {
                let ok = await AppEnvironment.shared.coordinator.syncAll()
                task.setTaskCompleted(success: ok && !Task.isCancelled)
            }
            task.expirationHandler = { work.cancel() }
        }
    }

    /// iOS decides the actual time; `delay` is only the earliest begin date.
    static func scheduleRefresh(after delay: TimeInterval) {
        let request = BGAppRefreshTaskRequest(identifier: refreshTaskIdentifier)
        request.earliestBeginDate = Date(timeIntervalSinceNow: max(delay, 15 * 60))
        try? BGTaskScheduler.shared.submit(request)
    }
}
