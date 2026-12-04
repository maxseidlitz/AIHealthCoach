import BaselineCore
import Foundation
import HealthKit

extension Notification.Name {
    static let syncStatusChanged = Notification.Name("baseline.syncStatusChanged")
}

/// Thin app-side glue: HealthKit observers -> SyncEngine (all rules live in BaselineCore).
/// Observer completion handlers are called only after the sync finished (success or failure).
final class SyncCoordinator {
    private let client: HealthKitClient
    private let engine: SyncEngine
    private let anchors: AnchorStore
    private let status: StatusStore
    private var observers: [HKObserverQuery] = []   // touched on the main thread only

    init(
        client: HealthKitClient, uploader: Uploader, anchors: AnchorStore, status: StatusStore,
        configProvider: @escaping () -> ServerConfig?, scheduleRetry: @escaping (TimeInterval) -> Void
    ) {
        self.client = client
        self.anchors = anchors
        self.status = status
        self.engine = SyncEngine(
            source: HealthKitSource(client: client, deviceModel: Self.machineName()),
            uploader: uploader, anchors: anchors, status: status,
            configProvider: configProvider, scheduleRetry: scheduleRetry)
    }

    // MARK: Observers (call on every launch, see HKObserverQuery docs)

    func startObserving() {
        stopObserving()
        for stream in SyncStream.allCases {
            Task { await self.client.enableBackgroundDelivery(for: stream) }
            let query = client.observe(stream) { [weak self] done in
                guard let self else { done(); return }
                Task {
                    await self.sync(stream)
                    done()   // only now: HealthKit may suspend the app afterwards
                }
            }
            observers.append(query)
        }
    }

    func stopObserving() {
        observers.forEach(client.stop)
        observers.removeAll()
    }

    // MARK: Sync

    /// Returns true if every stream succeeded. Cancelling the calling task aborts the sync.
    @discardableResult
    func syncAll() async -> Bool {
        let ok = await engine.syncAll(streams: SyncStream.allCases.map(\.rawValue))
        NotificationCenter.default.post(name: .syncStatusChanged, object: nil)
        return ok
    }

    @discardableResult
    func sync(_ stream: SyncStream) async -> Bool {
        let ok = await engine.sync(stream: stream.rawValue)
        NotificationCenter.default.post(name: .syncStatusChanged, object: nil)
        return ok
    }

    func resetAnchorsAndStatus() {
        let keys = SyncStream.allCases.map(\.rawValue) + [SleepLedger.storeKey, StepsPlanner.storeKey]
        for key in keys { try? anchors.remove(key: key) }
        status.reset()
    }

    private static func machineName() -> String {
        var info = utsname()
        uname(&info)
        let name = withUnsafePointer(to: &info.machine) {
            $0.withMemoryRebound(to: CChar.self, capacity: Int(_SYS_NAMELEN)) { String(cString: $0) }
        }
        return String(name.prefix(64))
    }
}
